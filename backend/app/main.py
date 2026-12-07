from datetime import date, timedelta
from pathlib import Path
import io
import json
import os
from contextlib import asynccontextmanager
from typing import Literal

import qrcode
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.master_data import ProductCreate, router as master_data_router
from app.api.v1.storage import router as storage_router
from app.core.auth_middleware import ApiAuthMiddleware
from app.core.demo_accounts import configured_demo_password, demo_mode_enabled
from app.core.security import hash_password
from app.database.legacy_schema import apply_additive_legacy_schema
from app.database.session import Base, SessionLocal, engine, get_db
from app.models import (
    Batch, Customer, DispatchRecord, Document, GrnCarton, GrnCartonItem, GrnLineItem, LedgerMovement,
    InventoryLocationBalance, LocationMovement, Product, PutawayTask, RfidTag, Role,
    SalesOrder, SalesOrderLine, StockReservation, Supplier, User, Warehouse,
    WarehouseLocation,
)
from app.models.entities import utcnow
from app.services.ocr_service import KNOWN_PRODUCTS, extract_invoice, extract_text
from app.services.rfid_service import make_epc, make_payload
from app.services.storage_service import (
    location_dict, product_storage_letter, section_for_location, suggested_locations,
)

apply_additive_legacy_schema(engine)
Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with SessionLocal() as db:
        seed_demo(db)
    yield


app = FastAPI(title="Care Formulation Pharma WMS", version="0.1.0", lifespan=lifespan)
app.add_middleware(ApiAuthMiddleware)
production_environment = any(
    os.getenv(key, "").strip().lower() in {"prod", "production"}
    for key in ("WMS_ENV", "APP_ENV", "ENVIRONMENT")
)
configured_cors_origins = os.getenv("CORS_ORIGINS", "").strip()
if production_environment and not configured_cors_origins:
    raise RuntimeError("Set CORS_ORIGINS to the exact trusted frontend origins in production.")
cors_origins = [
    origin.strip()
    for origin in (
        configured_cors_origins
        or "http://127.0.0.1:5173,http://localhost:5173,wms://app"
    ).split(",")
    if origin.strip()
]
if "*" in cors_origins:
    raise RuntimeError("CORS_ORIGINS must list explicit origins; wildcard origins are not allowed.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router, prefix="/api/v1/auth", tags=["authentication"])
app.include_router(admin_router, prefix="/api/v1", tags=["users and roles"])
app.include_router(master_data_router, prefix="/api/v1", tags=["warehouse and master data"])
app.include_router(storage_router, prefix="/api/v1", tags=["alphabetical storage and putaway"])


class GrnLine(BaseModel):
    product_name: str = Field(min_length=1)
    hsn: str = ""
    batch: str = ""
    pack: str = ""
    manufacturer: str = ""
    manufacturing_date: date | None = None
    expiry_date: date
    quantity: int = Field(gt=0)
    mrp_paise: int = Field(default=0, ge=0)


class PostGrn(BaseModel):
    document_id: int | None = None
    invoice_number: str
    invoice_date: str = ""
    party_name: str = ""
    total_paise: int = Field(default=0, ge=0)
    expected_cartons: int | None = Field(default=None, ge=1)
    lines: list[GrnLine]


class CartonVerificationInput(BaseModel):
    carton_code: str = Field(min_length=1, max_length=80)


class GrnLineVerificationInput(BaseModel):
    verified_quantity: int = Field(ge=0)


class GrnCartonCountUpdate(BaseModel):
    expected_cartons: int = Field(ge=1)


class SalesOrderLineInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0)


class SalesOrderCreate(BaseModel):
    order_number: str = Field(min_length=1, max_length=60)
    customer_name: str = Field(min_length=1, max_length=180)
    allocation_strategy: Literal["FEFO", "FIFO"] = "FEFO"
    lines: list[SalesOrderLineInput] = Field(min_length=1)


def seed_demo(db: Session):
    if not db.scalar(select(func.count(Product.id))):
        warehouse = Warehouse(code="WH01", name="Sonipat Central Warehouse", address="Dhatri Industrial Estate, Sonipat")
        db.add(warehouse)
        db.flush()
        for index, (name, hsn, batch, qty, pack, mrp_paise) in enumerate(KNOWN_PRODUCTS):
            product = Product(code=f"CF-{index+1:04d}", name=name, hsn=hsn, pack=pack, manufacturer="Care Formulation Labs", mrp_paise=mrp_paise)
            db.add(product)
            db.flush()
            db.add(Batch(product_id=product.id, batch_number=batch, expiry_date=date(2028, 6, 30), quantity=qty, location="WH01-GF-Z01-R01-B01"))

    warehouse = db.scalar(select(Warehouse).where(Warehouse.code == "WH01"))
    if warehouse is None:
        warehouse = Warehouse(code="WH01", name="Sonipat Central Warehouse", address="Demo warehouse")
        db.add(warehouse)
        db.flush()

    location_parent = None
    for code, name, level in (
        ("WH01-GF", "Ground Floor", "FLOOR"),
        ("WH01-GF-Z01", "Medicines Zone", "ZONE"),
        ("WH01-GF-Z01-R01", "Rack 01", "RACK"),
        ("WH01-GF-Z01-R01-S01", "Shelf 01", "SHELF"),
        ("WH01-GF-Z01-R01-B01", "Bin 01", "BIN"),
        ("WH01-GF-Z01-R01-B01-L01", "Location 01", "LOCATION"),
    ):
        location = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == warehouse.id,
            WarehouseLocation.code == code,
        ))
        if location is None:
            location = WarehouseLocation(
                warehouse_id=warehouse.id,
                parent_id=location_parent,
                code=code,
                name=name,
                level=level,
            )
            db.add(location)
            db.flush()
        location_parent = location.id

    ground_floor = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
        WarehouseLocation.code == "WH01-GF",
    ))
    if ground_floor is not None:
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            section = db.scalar(select(WarehouseLocation).where(
                WarehouseLocation.warehouse_id == warehouse.id,
                WarehouseLocation.parent_id == ground_floor.id,
                WarehouseLocation.level == "SECTION",
                WarehouseLocation.storage_letter == letter,
            ))
            if section is None:
                db.add(WarehouseLocation(
                    warehouse_id=warehouse.id,
                    parent_id=ground_floor.id,
                    code=f"WH01-GF-{letter}",
                    name=f"{letter} Section",
                    level="SECTION",
                    storage_letter=letter,
                ))

    product_categories = (
        "Tablets", "Eye Care", "Tablets", "Capsules", "Tablets", "Tablets", "Tablets",
        "Capsules", "Capsules", "Tablets", "Capsules", "Tablets", "Capsules", "Tablets",
    )
    for index, (_, _, _, _, pack, mrp_paise) in enumerate(KNOWN_PRODUCTS, start=1):
        product = db.scalar(select(Product).where(Product.code == f"CF-{index:04d}"))
        if product is not None:
            product.category = product.category or product_categories[index - 1]
            product.unit = "pack" if product.unit == "unit" else product.unit
            product.pack = product.pack or pack
            product.purchase_price_paise = product.purchase_price_paise or int(mrp_paise * 0.65)
            product.selling_price_paise = product.selling_price_paise or int(mrp_paise * 0.85)
            product.minimum_stock = product.minimum_stock or 10
            product.reorder_level = product.reorder_level or 20

    product_two = db.scalar(select(Product).where(Product.code == "CF-0002"))
    product_three = db.scalar(select(Product).where(Product.code == "CF-0003"))
    demo_batches = [
        (product_two, "DEMO-CAT-EXPIRING", date.today() + timedelta(days=60), 7, "RELEASED"),
        (product_two, "DEMO-CAT-QUARANTINE", date.today() + timedelta(days=420), 12, "QUARANTINED"),
        (product_two, "DEMO-CAT-BLOCKED", date.today() + timedelta(days=760), 4, "BLOCKED"),
        (product_three, "DEMO-DOXO-LOT-B", date.today() + timedelta(days=540), 15, "RELEASED"),
    ]
    for product, batch_number, expiry_date, quantity, quality_status in demo_batches:
        if product is None:
            continue
        batch = db.scalar(select(Batch).where(
            Batch.product_id == product.id,
            Batch.batch_number == batch_number,
        ))
        if batch is None:
            db.add(Batch(
                product_id=product.id,
                batch_number=batch_number,
                expiry_date=expiry_date,
                quantity=quantity,
                quality_status=quality_status,
                location="WH01-GF-Z01-R01-B01",
            ))
            db.flush()

    for model, records in (
        (Supplier, [
            ("SUP-DEMO-01", "Demo Healthcare Supplies", "supplier@example.invalid"),
            ("SUP-DEMO-02", "Northstar Pharma Distribution", "northstar@example.invalid"),
        ]),
        (Customer, [
            ("CUS-DEMO-01", "Aarogya Demo Pharmacy", "aarogya@example.invalid"),
            ("CUS-DEMO-02", "CityCare Medical Store", "citycare@example.invalid"),
        ]),
    ):
        for code, name, email in records:
            if db.scalar(select(model).where(model.code == code)) is None:
                db.add(model(code=code, name=name, email=email, address="Fictional demo contact"))

    db.flush()
    for batch in db.scalars(select(Batch).where(Batch.quantity > 0)).all():
        has_receipt = db.scalar(select(LedgerMovement.id).where(
            LedgerMovement.batch_id == batch.id,
            LedgerMovement.quantity > 0,
            LedgerMovement.movement_type.in_(["GRN_RECEIPT", "OPENING_BALANCE"]),
        ))
        if has_receipt is None:
            db.add(LedgerMovement(
                transaction_id=f"SEED-OPENING-{batch.id}",
                product_id=batch.product_id,
                batch_id=batch.id,
                quantity=batch.quantity,
                movement_type="OPENING_BALANCE",
                reference="DEMO-SEED",
                reason="Fictional demo opening balance",
            ))
        has_location_balance = db.scalar(select(InventoryLocationBalance.id).where(
            InventoryLocationBalance.batch_id == batch.id,
        ))
        legacy_location = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.code == batch.location,
        )) if batch.location else None
        if not has_location_balance and legacy_location is not None:
            db.add(InventoryLocationBalance(
                batch_id=batch.id,
                location_id=legacy_location.id,
                quantity=batch.quantity,
            ))
            db.add(LocationMovement(
                batch_id=batch.id,
                to_location_id=legacy_location.id,
                quantity=batch.quantity,
                movement_type="LEGACY_LOCATION_IMPORT",
                reference=f"BATCH-{batch.id}",
                reason="Imported the existing batch location into location-level inventory",
                created_by="system",
            ))

    role_permissions = {
        "Super Admin": ["*"],
        "Warehouse Manager": ["auth:write", "dashboard:read", "inventory:read", "inventory:write", "master:read", "master:write", "purchase:read", "purchase:write", "reports:read", "rfid:read", "rfid:write", "sales:read", "sales:write"],
        "Inventory Manager": ["dashboard:read", "inventory:read", "inventory:write", "master:read", "master:write", "rfid:read", "rfid:write"],
        "Purchase Manager": ["dashboard:read", "inventory:read", "master:read", "purchase:read", "purchase:write", "reports:read"],
        "Sales Manager": ["dashboard:read", "inventory:read", "master:read", "reports:read", "sales:read", "sales:write"],
        "Store Operator": ["dashboard:read", "inventory:read", "inventory:write", "master:read", "rfid:read", "rfid:write"],
        "Quality Control Officer": ["dashboard:read", "inventory:read", "inventory:write", "master:read", "purchase:read"],
        "Picker": ["dashboard:read", "inventory:read", "sales:read"],
        "Checker": ["dashboard:read", "inventory:read", "sales:read"],
        "Viewer": ["dashboard:read", "inventory:read", "master:read", "purchase:read", "reports:read", "rfid:read", "sales:read"],
    }
    roles = {}
    for role_name, permissions in role_permissions.items():
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            role = Role(name=role_name, permissions=json.dumps(permissions))
            db.add(role)
            db.flush()
        roles[role_name] = role
    if not db.scalar(select(User).where(User.username == "admin")):
        demo_admin = demo_mode_enabled()
        admin_password = configured_demo_password() if demo_admin else os.getenv("WMS_ADMIN_PASSWORD")
        if not admin_password or (not demo_admin and len(admin_password) < 12):
            setting = "WMS_DEMO_PASSWORD" if demo_admin else "WMS_ADMIN_PASSWORD"
            raise RuntimeError(f"Set {setting} before first startup.")
        db.add(User(
            username="admin",
            password_hash=hash_password(admin_password),
            display_name="Demo Administrator",
            role_id=roles["Super Admin"].id,
        ))
    db.commit()


@app.get("/api/v1/health")
def health(db: Session = Depends(get_db)):
    return {"ok": True, "database": "connected", "products": db.scalar(select(func.count(Product.id)))}


@app.get("/api/v1/dashboard/summary")
def dashboard(db: Session = Depends(get_db)):
    return {
        "products": db.scalar(select(func.count(Product.id))) or 0,
        "warehouses": db.scalar(select(func.count(Warehouse.id))) or 0,
        "batches": db.scalar(select(func.count(Batch.id))) or 0,
        "physical_stock": db.scalar(select(func.coalesce(func.sum(Batch.quantity), 0))) or 0,
        "pending_documents": db.scalar(select(func.count(Document.id)).where(Document.status == "REVIEW")) or 0,
        "generated_tags": db.scalar(select(func.count(RfidTag.id))) or 0,
    }


@app.get("/api/v1/products")
def products(db: Session = Depends(get_db)):
    return [
        {**{c.name: getattr(p, c.name) for c in Product.__table__.columns},
         "mrp": p.mrp_paise / 100,
         "suggested_section": product_storage_letter(p)}
        for p in db.scalars(select(Product).order_by(Product.name)).all()
    ]


@app.post("/api/v1/products", status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Product).where(Product.code == payload.code)):
        raise HTTPException(409, "Product code already exists")
    product = Product(**payload.model_dump())
    db.add(product)
    db.commit()
    db.refresh(product)
    return {"id": product.id, "code": product.code, "name": product.name,
            "storage_section": product.storage_section,
            "suggested_section": product_storage_letter(product)}


@app.get("/api/v1/batches")
def batches(product_id: int | None = None, db: Session = Depends(get_db)):
    statement = select(Batch).order_by(Batch.expiry_date)
    if product_id is not None:
        statement = statement.where(Batch.product_id == product_id)
    return [
        {"id": batch.id, "product_id": batch.product_id, "product": db.get(Product, batch.product_id).name,
         "batch_number": batch.batch_number, "manufacturing_date": batch.manufacturing_date.isoformat() if batch.manufacturing_date else None,
         "expiry_date": batch.expiry_date.isoformat(),
         "quantity": batch.quantity, "location": batch.location, "quality_status": batch.quality_status}
        for batch in db.scalars(statement).all()
    ]


@app.post("/api/v1/documents/extract")
async def extract_document(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename or Path(file.filename).suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise HTTPException(415, "Upload a PDF, PNG, or JPEG document")
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "Document exceeds 20 MB limit")
    try:
        text = extract_text(data, file.filename)
        if not text.strip():
            raise HTTPException(422, "No readable text found. Verify the document and enter fields manually.")
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, f"Could not read document: {exc}") from exc
    fields = extract_invoice(text)
    document = db.scalar(select(Document).where(Document.invoice_number == fields["invoice_number"])) if fields["invoice_number"] else None
    if document and document.status == "POSTED":
        raise HTTPException(409, "This invoice has already been posted")
    if document and document.status == "RECEIVING":
        raise HTTPException(409, "This invoice is already in carton verification")
    if document is None:
        document = Document(document_type="PURCHASE_INVOICE")
        db.add(document)
    document.invoice_number = fields["invoice_number"]
    document.invoice_date = fields["invoice_date"]
    document.party_name = fields["party_name"]
    document.total_paise = fields["grand_total_paise"]
    document.expected_cartons = fields["expected_cartons"] or 0
    document.original_filename = Path(file.filename).name
    document.extracted_text = text
    db.commit()
    db.refresh(document)
    fields["document_id"] = document.id
    return fields


@app.post("/api/v1/grn", status_code=201)
def create_grn(payload: PostGrn, db: Session = Depends(get_db)):
    if not payload.lines:
        raise HTTPException(422, "At least one verified GRN line is required")
    document = db.get(Document, payload.document_id) if payload.document_id else None
    if document is None and payload.invoice_number:
        document = db.scalar(select(Document).where(Document.invoice_number == payload.invoice_number))
    if document and document.status == "POSTED":
        raise HTTPException(409, "This invoice has already been posted")
    if document and document.status == "RECEIVING":
        raise HTTPException(409, "This GRN is already awaiting carton verification")
    if document is None:
        document = Document(document_type="GRN", invoice_number=payload.invoice_number, invoice_date=payload.invoice_date, party_name=payload.party_name, total_paise=payload.total_paise)
        db.add(document)
        db.flush()
    document.invoice_number = payload.invoice_number
    document.invoice_date = payload.invoice_date
    document.party_name = payload.party_name
    document.total_paise = payload.total_paise
    if payload.expected_cartons is not None:
        document.expected_cartons = payload.expected_cartons
        document.status = "RECEIVING"
        try:
            for line_number, line in enumerate(payload.lines, start=1):
                name = line.product_name.strip()
                product = db.scalar(select(Product).where(Product.name == name))
                if product is None:
                    product = Product(
                        code=f"GRN-{document.id}-{line_number}",
                        name=name,
                        hsn=line.hsn,
                        pack=line.pack,
                        manufacturer=line.manufacturer,
                        mrp_paise=line.mrp_paise,
                    )
                    db.add(product)
                    db.flush()
                batch_number = line.batch.strip() or f"UNB-{document.id}-{product.id}"
                batch = db.scalar(select(Batch).where(
                    Batch.product_id == product.id,
                    Batch.batch_number == batch_number,
                ))
                if batch is None:
                    if line.manufacturing_date and line.manufacturing_date >= line.expiry_date:
                        raise HTTPException(422, f"Manufacturing date must be earlier than expiry date for {name}")
                    batch = Batch(
                        product_id=product.id,
                        batch_number=batch_number,
                        manufacturing_date=line.manufacturing_date,
                        expiry_date=line.expiry_date,
                        quantity=0,
                        quality_status="QUARANTINED",
                    )
                    db.add(batch)
                    db.flush()
                elif batch.expiry_date != line.expiry_date:
                    raise HTTPException(409, f"Expiry date conflicts with the existing batch {batch_number}")
                elif line.manufacturing_date and batch.manufacturing_date and batch.manufacturing_date != line.manufacturing_date:
                    raise HTTPException(409, f"Manufacturing date conflicts with the existing batch {batch_number}")
                elif line.manufacturing_date and batch.manufacturing_date is None:
                    batch.manufacturing_date = line.manufacturing_date
                db.add(GrnLineItem(
                    document_id=document.id,
                    line_number=line_number,
                    product_id=product.id,
                    batch_id=batch.id,
                    expected_quantity=line.quantity,
                ))
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {
            "id": document.id,
            "status": document.status,
            "expected_cartons": document.expected_cartons,
            "verified_cartons": 0,
            "items_to_verify": len(payload.lines),
        }
    try:
        for line_number, line in enumerate(payload.lines, start=1):
            quantity = line.quantity
            name = line.product_name.strip()
            product = db.scalar(select(Product).where(Product.name == name))
            if product is None:
                product = Product(code=f"GRN-{document.id}-{line_number}", name=name, hsn=line.hsn, pack=line.pack, manufacturer=line.manufacturer, mrp_paise=line.mrp_paise)
                db.add(product)
                db.flush()
            batch_number = line.batch.strip() or f"UNB-{document.id}-{product.id}"
            batch = db.scalar(select(Batch).where(Batch.product_id == product.id, Batch.batch_number == batch_number))
            if batch is None:
                if line.manufacturing_date and line.manufacturing_date >= line.expiry_date:
                    raise HTTPException(422, f"Manufacturing date must be earlier than expiry date for {name}")
                batch = Batch(
                    product_id=product.id,
                    batch_number=batch_number,
                    manufacturing_date=line.manufacturing_date,
                    expiry_date=line.expiry_date,
                    quantity=0,
                )
                db.add(batch)
                db.flush()
            batch.quantity += quantity
            grn_line = GrnLineItem(
                document_id=document.id,
                line_number=line_number,
                product_id=product.id,
                batch_id=batch.id,
                expected_quantity=quantity,
                verified_quantity=quantity,
                verified_by="manual-entry",
                verified_at=utcnow(),
            )
            db.add(grn_line)
            db.flush()
            db.add(LedgerMovement(transaction_id=f"GRN-{document.id}-{line_number}-{product.id}-{batch.id}", product_id=product.id, batch_id=batch.id, quantity=quantity, movement_type="GRN_RECEIPT", reference=payload.invoice_number, reason="Verified inward receipt"))
            recommendation = suggested_locations(db, product.name, product.storage_section)
            db.add(PutawayTask(
                document_id=document.id,
                grn_line_id=grn_line.id,
                batch_id=batch.id,
                quantity=quantity,
                suggested_section=product_storage_letter(product),
                suggested_location_id=(recommendation["suggested_location"] or {}).get("id"),
            ))
        document.status = "POSTED"
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"id": document.id, "status": document.status, "posted_lines": len(payload.lines)}


@app.get("/api/v1/grn")
def list_grn(db: Session = Depends(get_db)):
    records = []
    for document in db.scalars(
        select(Document)
        .where(Document.status.in_(("RECEIVING", "POSTED")))
        .order_by(Document.id.desc())
    ).all():
        records.append({
            "id": document.id,
            "invoice_number": document.invoice_number,
            "invoice_date": document.invoice_date,
            "party_name": document.party_name,
            "total": document.total_paise / 100,
            "status": document.status,
            "expected_cartons": document.expected_cartons,
            "verified_cartons": db.scalar(select(func.count(GrnCarton.id)).where(GrnCarton.document_id == document.id)) or 0,
        })
    return records


@app.get("/api/v1/grn/{document_id}")
def get_grn_receiving(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "GRN not found")
    lines = []
    for item in db.scalars(select(GrnLineItem).where(
        GrnLineItem.document_id == document.id,
    ).order_by(GrnLineItem.line_number)).all():
        product = db.get(Product, item.product_id)
        batch = db.get(Batch, item.batch_id)
        lines.append({
            "id": item.id,
            "line_number": item.line_number,
            "product": product.name,
            "batch": batch.batch_number,
            "expiry_date": batch.expiry_date.isoformat(),
            "expected_quantity": item.expected_quantity,
            "verified_quantity": item.verified_quantity,
            "verified": item.verified_quantity == item.expected_quantity,
        })
    cartons = db.scalars(select(GrnCarton).where(
        GrnCarton.document_id == document.id,
    ).order_by(GrnCarton.id)).all()
    return {
        "id": document.id,
        "invoice_number": document.invoice_number,
        "invoice_date": document.invoice_date,
        "party_name": document.party_name,
        "total": document.total_paise / 100,
        "status": document.status,
        "expected_cartons": document.expected_cartons,
        "verified_cartons": len(cartons),
        "cartons": [{
            "id": carton.id,
            "carton_code": carton.carton_code,
            "status": carton.status,
            "mixed": carton.mixed,
            "location_id": carton.location_id,
            "verified_by": carton.verified_by,
            "verified_at": carton.verified_at.isoformat(),
            "items": [{
                "grn_line_id": row.grn_line_id,
                "product": db.get(Product, db.get(GrnLineItem, row.grn_line_id).product_id).name,
                "batch": db.get(Batch, db.get(GrnLineItem, row.grn_line_id).batch_id).batch_number,
                "quantity": row.quantity,
            } for row in db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all()],
        } for carton in cartons],
        "lines": lines,
    }


@app.patch("/api/v1/grn/{document_id}/carton-count")
def update_grn_carton_count(
    document_id: int,
    payload: GrnCartonCountUpdate,
    db: Session = Depends(get_db),
):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "GRN not found")
    if document.status != "RECEIVING":
        raise HTTPException(409, "Carton count can only be corrected while the GRN is receiving")
    verified_cartons = db.scalar(select(func.count(GrnCarton.id)).where(
        GrnCarton.document_id == document.id,
    )) or 0
    if payload.expected_cartons < verified_cartons:
        raise HTTPException(
            409,
            f"Carton count cannot be lower than the {verified_cartons} cartons already scanned",
        )
    document.expected_cartons = payload.expected_cartons
    db.commit()
    return {
        "id": document.id,
        "expected_cartons": document.expected_cartons,
        "verified_cartons": verified_cartons,
    }


@app.post("/api/v1/grn/{document_id}/cartons/verify", status_code=201)
def verify_grn_carton(
    document_id: int,
    payload: CartonVerificationInput,
    request: Request,
    db: Session = Depends(get_db),
):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "GRN not found")
    if document.status != "RECEIVING":
        raise HTTPException(409, "Only a GRN awaiting receipt can accept carton scans")
    carton_code = payload.carton_code.strip()
    if not carton_code:
        raise HTTPException(422, "Carton code cannot be blank")
    if db.scalar(select(GrnCarton.id).where(
        GrnCarton.document_id == document.id,
        GrnCarton.carton_code == carton_code,
    )):
        raise HTTPException(409, "This carton has already been verified against this GRN")
    count = db.scalar(select(func.count(GrnCarton.id)).where(
        GrnCarton.document_id == document.id,
    )) or 0
    if count >= document.expected_cartons:
        raise HTTPException(409, "The expected carton count has already been verified")
    carton = GrnCarton(
        document_id=document.id,
        carton_code=carton_code,
        status="IN_PROGRESS",
        verified_by=request.state.user.username,
    )
    db.add(carton)
    db.commit()
    db.refresh(carton)
    return {
        "id": carton.id,
        "carton_code": carton.carton_code,
        "status": carton.status,
        "mixed": carton.mixed,
        "location_id": carton.location_id,
        "verified_cartons": count + 1,
        "expected_cartons": document.expected_cartons,
    }


@app.post("/api/v1/grn/{document_id}/lines/{line_id}/verify")
def verify_grn_line(
    document_id: int,
    line_id: int,
    payload: GrnLineVerificationInput,
    request: Request,
    db: Session = Depends(get_db),
):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "GRN not found")
    if document.status != "RECEIVING":
        raise HTTPException(409, "Only a GRN awaiting receipt can verify item quantities")
    line = db.scalar(select(GrnLineItem).where(
        GrnLineItem.id == line_id,
        GrnLineItem.document_id == document.id,
    ))
    if line is None:
        raise HTTPException(404, "GRN line not found")
    line.verified_quantity = payload.verified_quantity
    line.verified_by = request.state.user.username
    line.verified_at = utcnow()
    db.commit()
    return {
        "id": line.id,
        "expected_quantity": line.expected_quantity,
        "verified_quantity": line.verified_quantity,
        "verified": line.verified_quantity == line.expected_quantity,
    }


@app.post("/api/v1/grn/{document_id}/receive")
def receive_verified_grn(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "GRN not found")
    if document.status != "RECEIVING":
        raise HTTPException(409, "Only a GRN awaiting receipt can be completed")
    lines = db.scalars(select(GrnLineItem).where(GrnLineItem.document_id == document.id)).all()
    cartons = db.scalars(select(GrnCarton).where(
        GrnCarton.document_id == document.id,
    ).order_by(GrnCarton.id)).all()
    if len(cartons) != document.expected_cartons:
        raise HTTPException(409, f"Verify all expected cartons first ({len(cartons)}/{document.expected_cartons})")
    mismatched_lines = [
        item.line_number for item in lines
        if item.verified_quantity != item.expected_quantity
    ]
    if mismatched_lines:
        raise HTTPException(409, f"Verify the physical quantity for every GRN line first (pending lines: {', '.join(map(str, mismatched_lines))})")
    if not lines:
        raise HTTPException(409, "This GRN has no saved product lines")
    carton_items = db.scalars(
        select(GrnCartonItem)
        .join(GrnCarton, GrnCarton.id == GrnCartonItem.carton_id)
        .where(GrnCarton.document_id == document.id)
    ).all()
    cartons_with_contents = {item.carton_id for item in carton_items}
    cartons_missing_contents = [
        carton.carton_code for carton in cartons
        if carton.id not in cartons_with_contents
    ]
    if cartons_missing_contents:
        raise HTTPException(
            409,
            f"Assign verified contents to every carton first (missing: {', '.join(cartons_missing_contents)})",
        )
    allocated_by_line: dict[int, int] = {}
    for carton_item in carton_items:
        allocated_by_line[carton_item.grn_line_id] = (
            allocated_by_line.get(carton_item.grn_line_id, 0) + carton_item.quantity
        )
    for item in lines:
        allocated = allocated_by_line.get(item.id, 0)
        if allocated != item.verified_quantity:
            raise HTTPException(
                409,
                f"Carton contents for line {item.line_number} total {allocated}; "
                f"the physically verified quantity is {item.verified_quantity}",
            )
    try:
        for item in lines:
            batch = db.get(Batch, item.batch_id)
            batch.quantity += item.verified_quantity
            product = db.get(Product, item.product_id)
            recommendation = suggested_locations(db, product.name, product.storage_section)
            db.add(PutawayTask(
                document_id=document.id,
                grn_line_id=item.id,
                batch_id=batch.id,
                quantity=item.verified_quantity,
                suggested_section=product_storage_letter(product),
                suggested_location_id=(recommendation["suggested_location"] or {}).get("id"),
            ))
            db.add(LedgerMovement(
                transaction_id=f"GRN-{document.id}-{item.line_number}-{item.product_id}-{item.batch_id}",
                product_id=item.product_id,
                batch_id=item.batch_id,
                quantity=item.verified_quantity,
                movement_type="GRN_RECEIPT",
                reference=document.invoice_number,
                reason="Cartons and received quantity physically verified",
            ))
        for carton in db.scalars(select(GrnCarton).where(GrnCarton.document_id == document.id)).all():
            carton.status = "VERIFIED"
        document.status = "POSTED"
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"id": document.id, "status": document.status, "posted_lines": len(lines), "verified_cartons": len(cartons)}


@app.get("/api/v1/stock-movements")
def stock_movements(db: Session = Depends(get_db)):
    return [{"transaction_id": m.transaction_id, "product": db.get(Product, m.product_id).name, "batch": db.get(Batch, m.batch_id).batch_number, "quantity": m.quantity, "movement_type": m.movement_type, "reference": m.reference, "created_at": m.created_at.isoformat()} for m in db.scalars(select(LedgerMovement).order_by(LedgerMovement.id.desc())).all()]


@app.get("/api/v1/sales/orders")
def list_sales_orders(db: Session = Depends(get_db)):
    result = []
    for order in db.scalars(select(SalesOrder).order_by(SalesOrder.id.desc())).all():
        lines = []
        for line in db.scalars(select(SalesOrderLine).where(SalesOrderLine.order_id == order.id)).all():
            allocations = db.execute(
                select(StockReservation, Batch)
                .join(Batch, StockReservation.batch_id == Batch.id)
                .where(StockReservation.order_line_id == line.id)
                .order_by(StockReservation.id)
            ).all()
            lines.append({
                "product_id": line.product_id,
                "product": db.get(Product, line.product_id).name,
                "quantity": line.quantity,
                "allocations": [
                    {
                        "batch": batch.batch_number,
                        "expiry_date": batch.expiry_date.isoformat(),
                        "quantity": reservation.quantity,
                        "location": (
                            {
                                "id": location.id,
                                "code": location.code,
                                "name": location.name,
                                "section": section_for_location(db, location),
                            }
                            if (location := db.get(WarehouseLocation, reservation.location_id))
                            else None
                        ),
                    }
                    for reservation, batch in allocations
                ],
            })
        result.append({
            "id": order.id,
            "order_number": order.order_number,
            "customer_name": order.customer_name,
            "allocation_strategy": order.allocation_strategy,
            "status": order.status,
            "created_at": order.created_at.isoformat(),
            "lines": lines,
        })
    return result


@app.post("/api/v1/sales/orders", status_code=201)
def create_sales_order(payload: SalesOrderCreate, db: Session = Depends(get_db)):
    if db.scalar(select(SalesOrder).where(SalesOrder.order_number == payload.order_number)):
        raise HTTPException(409, "Sales order number already exists")
    products = {product.id: product for product in db.scalars(
        select(Product).where(Product.id.in_({line.product_id for line in payload.lines}), Product.active.is_(True))
    ).all()}
    if len(products) != len({line.product_id for line in payload.lines}):
        raise HTTPException(422, "Select an active product for every sales order line")

    order = SalesOrder(
        order_number=payload.order_number,
        customer_name=payload.customer_name.strip(),
        allocation_strategy=payload.allocation_strategy,
        status="RESERVED",
    )
    db.add(order)
    try:
        db.flush()
        for requested_line in payload.lines:
            order_line = SalesOrderLine(order_id=order.id, product_id=requested_line.product_id, quantity=requested_line.quantity)
            db.add(order_line)
            db.flush()
            remaining = requested_line.quantity
            received_at = (
                select(func.min(LedgerMovement.created_at))
                .where(
                    LedgerMovement.batch_id == Batch.id,
                    LedgerMovement.quantity > 0,
                    LedgerMovement.movement_type.in_(["GRN_RECEIPT", "OPENING_BALANCE"]),
                )
                .correlate(Batch)
                .scalar_subquery()
            )
            receipt_order = [received_at.is_(None), received_at, Batch.id]
            allocation_order = (
                [Batch.expiry_date, *receipt_order]
                if payload.allocation_strategy == "FEFO"
                else receipt_order
            )
            eligible_batches = db.scalars(
                select(Batch)
                .where(
                    Batch.product_id == requested_line.product_id,
                    Batch.quantity > 0,
                    Batch.quality_status == "RELEASED",
                    Batch.expiry_date >= date.today(),
                )
                .order_by(*allocation_order)
            ).all()
            for batch in eligible_batches:
                balances = db.scalars(select(InventoryLocationBalance).where(
                    InventoryLocationBalance.batch_id == batch.id,
                    InventoryLocationBalance.quantity > 0,
                ).order_by(InventoryLocationBalance.location_id)).all()
                for balance in balances:
                    reserved = db.scalar(
                        select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                            StockReservation.batch_id == batch.id,
                            StockReservation.location_id == balance.location_id,
                            StockReservation.status == "RESERVED",
                        )
                    ) or 0
                    available = max(0, balance.quantity - reserved)
                    quantity = min(remaining, available)
                    if quantity:
                        db.add(StockReservation(
                            order_line_id=order_line.id,
                            batch_id=batch.id,
                            location_id=balance.location_id,
                            quantity=quantity,
                        ))
                        db.flush()
                        remaining -= quantity
                    if not remaining:
                        break
                if not remaining:
                    break
            if remaining:
                db.rollback()
                raise HTTPException(409, f"Insufficient releasable, unexpired stock for {products[requested_line.product_id].name}; shortage: {remaining}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "id": order.id,
        "order_number": order.order_number,
        "allocation_strategy": order.allocation_strategy,
        "status": order.status,
    }


@app.post("/api/v1/sales/orders/{order_id}/dispatch", status_code=201)
def dispatch_sales_order(order_id: int, db: Session = Depends(get_db)):
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    if order.status != "RESERVED":
        raise HTTPException(409, "Only a reserved sales order can be dispatched")
    reservations = db.scalars(
        select(StockReservation)
        .join(SalesOrderLine, StockReservation.order_line_id == SalesOrderLine.id)
        .where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
    ).all()
    if not reservations:
        raise HTTPException(409, "Sales order has no active stock reservations")
    dispatch_number = f"DISP-{order.order_number}"
    try:
        for reservation in reservations:
            batch = db.get(Batch, reservation.batch_id)
            if batch is None or batch.quantity < reservation.quantity:
                raise HTTPException(409, "Reserved batch stock is no longer available")
            location_id = reservation.location_id
            if location_id is not None:
                location_balance = db.scalar(select(InventoryLocationBalance).where(
                    InventoryLocationBalance.batch_id == batch.id,
                    InventoryLocationBalance.location_id == location_id,
                ))
                if location_balance is None or location_balance.quantity < reservation.quantity:
                    raise HTTPException(409, "Reserved location stock is no longer available")
                location_balance.quantity -= reservation.quantity
                db.add(LocationMovement(
                    batch_id=batch.id,
                    from_location_id=location_id,
                    quantity=reservation.quantity,
                    movement_type="DISPATCH",
                    reference=order.order_number,
                    reason="Sales order dispatched from reserved location",
                    created_by="system",
                ))
            batch.quantity -= reservation.quantity
            reservation.status = "DISPATCHED"
            line = db.get(SalesOrderLine, reservation.order_line_id)
            db.add(LedgerMovement(
                transaction_id=f"{dispatch_number}-{reservation.id}",
                product_id=line.product_id,
                batch_id=batch.id,
                quantity=-reservation.quantity,
                movement_type="DISPATCH",
                reference=order.order_number,
                reason="Sales order dispatch",
            ))
        order.status = "DISPATCHED"
        db.add(DispatchRecord(order_id=order.id, dispatch_number=dispatch_number))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"order_id": order.id, "dispatch_number": dispatch_number, "status": order.status}


@app.post("/api/v1/rfid/tags", status_code=201)
def create_tag(payload: dict, db: Session = Depends(get_db)):
    product = db.get(Product, int(payload.get("product_id", 0)))
    batch = db.get(Batch, int(payload.get("batch_id", 0)))
    if not product or not batch or batch.product_id != product.id:
        raise HTTPException(422, "Select a valid product and its batch")
    epc = str(payload.get("epc") or make_epc())
    if db.scalar(select(RfidTag).where(RfidTag.epc == epc)):
        raise HTTPException(409, "EPC already exists")
    carton = str(payload.get("carton_code", ""))
    tag = RfidTag(epc=epc, product_id=product.id, batch_id=batch.id, carton_code=carton, qr_payload=make_payload(epc, product.name, batch.batch_number, carton))
    db.add(tag)
    db.commit()
    db.refresh(tag)
    return {"id": tag.id, "epc": tag.epc, "product": product.name, "batch": batch.batch_number, "carton_code": carton, "status": tag.status, "simulation": True}


@app.get("/api/v1/rfid/tags")
def list_tags(db: Session = Depends(get_db)):
    return [{"id": tag.id, "epc": tag.epc, "product": db.get(Product, tag.product_id).name, "batch": db.get(Batch, tag.batch_id).batch_number, "carton_code": tag.carton_code, "status": tag.status, "simulation": True} for tag in db.scalars(select(RfidTag).order_by(RfidTag.id.desc())).all()]


@app.get("/api/v1/rfid/tags/{tag_id}/qr")
def tag_qr(tag_id: int, db: Session = Depends(get_db)):
    tag = db.get(RfidTag, tag_id)
    if tag is None:
        raise HTTPException(404, "Tag not found")
    image = qrcode.make(tag.qr_payload)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    stream.seek(0)
    return StreamingResponse(stream, media_type="image/png")


@app.post("/api/v1/rfid/scans/simulate")
def simulate_scan(payload: dict, db: Session = Depends(get_db)):
    tag = db.scalar(select(RfidTag).where(RfidTag.epc == str(payload.get("epc", ""))))
    if tag is None:
        return {"result": "UNKNOWN_TAG", "simulation": True}
    batch = db.get(Batch, tag.batch_id)
    balances = db.scalars(
        select(InventoryLocationBalance)
        .where(
            InventoryLocationBalance.batch_id == batch.id,
            InventoryLocationBalance.quantity > 0,
        )
        .order_by(InventoryLocationBalance.location_id)
    ).all()
    locations = []
    for balance in balances:
        location = db.get(WarehouseLocation, balance.location_id)
        if location is None:
            continue
        details = location_dict(db, location)
        path = " / ".join([details["warehouse"], *details["path"], details["code"]])
        locations.append(f"{path} ({balance.quantity} units)")
    return {
        "result": "TAG_FOUND",
        "simulation": True,
        "epc": tag.epc,
        "product": db.get(Product, tag.product_id).name,
        "batch": batch.batch_number,
        "location": "; ".join(locations) if locations else "Not put away",
    }


frontend_dir = Path(os.getenv("WMS_FRONTEND_DIR", "")).expanduser()
if frontend_dir.is_dir() and (frontend_dir / "index.html").is_file():
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
