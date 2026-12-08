from fastapi import APIRouter, Depends, HTTPException
from datetime import date

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import (
    Batch, Customer, GrnLineItem, InventoryLocationBalance, LedgerMovement,
    LocationMovement, Product, PutawayTask, RfidTag, SalesOrderLine,
    StockReservation, Supplier, Warehouse, WarehouseLocation,
)

router = APIRouter()


class WarehouseInput(BaseModel):
    code: str = Field(min_length=2, max_length=30, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(default="", max_length=240)


class WarehousePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    address: str | None = Field(default=None, max_length=240)
    active: bool | None = None


class LocationInput(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    level: str = Field(pattern=r"^(FLOOR|ZONE|SECTION|RACK|SHELF|BIN|LOCATION|MIXED)$")
    parent_id: int | None = Field(default=None, gt=0)
    storage_letter: str | None = Field(default=None, pattern=r"^[A-Za-z]$")

    @model_validator(mode="after")
    def validate_section_letter(self):
        if self.level == "SECTION" and self.storage_letter is None:
            raise ValueError("An alphabetical section must have an A-Z letter")
        if self.level != "SECTION" and self.storage_letter is not None:
            raise ValueError("Only a SECTION location can have an alphabetical letter")
        return self


class ContactInput(BaseModel):
    code: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=180)
    gstin: str = Field(default="", max_length=20)
    phone: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=160)
    address: str = Field(default="", max_length=300)


class ContactPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    gstin: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=160)
    address: str | None = Field(default=None, max_length=300)
    active: bool | None = None


class ProductCreate(BaseModel):
    code: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=180)
    hsn: str = Field(default="", max_length=20)
    pack: str = Field(default="", max_length=60)
    manufacturer: str = Field(default="", max_length=120)
    category: str = Field(default="", max_length=100)
    subcategory: str = Field(default="", max_length=100)
    unit: str = Field(default="unit", min_length=1, max_length=30)
    purchase_price_paise: int = Field(default=0, ge=0)
    selling_price_paise: int = Field(default=0, ge=0)
    tax_rate_bps: int = Field(default=0, ge=0, le=10000)
    minimum_stock: int = Field(default=0, ge=0)
    reorder_level: int = Field(default=0, ge=0)
    mrp_paise: int = Field(default=0, ge=0)
    storage_section: str | None = Field(default=None, pattern=r"^[A-Za-z]$")


class ProductPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    hsn: str | None = Field(default=None, max_length=20)
    pack: str | None = Field(default=None, max_length=60)
    manufacturer: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=100)
    subcategory: str | None = Field(default=None, max_length=100)
    unit: str | None = Field(default=None, min_length=1, max_length=30)
    purchase_price_paise: int | None = Field(default=None, ge=0)
    selling_price_paise: int | None = Field(default=None, ge=0)
    tax_rate_bps: int | None = Field(default=None, ge=0, le=10000)
    minimum_stock: int | None = Field(default=None, ge=0)
    reorder_level: int | None = Field(default=None, ge=0)
    mrp_paise: int | None = Field(default=None, ge=0)
    storage_section: str | None = Field(default=None, pattern=r"^[A-Za-z]$")
    active: bool | None = None


class BatchCreate(BaseModel):
    product_id: int = Field(gt=0)
    batch_number: str = Field(min_length=1, max_length=60)
    manufacturing_date: date | None = None
    expiry_date: date
    location: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.manufacturing_date and self.manufacturing_date >= self.expiry_date:
            raise ValueError("Manufacturing date must be earlier than expiry date")
        if self.expiry_date <= date.today():
            raise ValueError("Cannot create a saleable batch that is already expired")
        return self


class BatchPatch(BaseModel):
    manufacturing_date: date | None = None
    expiry_date: date | None = None
    location: str | None = Field(default=None, max_length=80)
    quality_status: str | None = Field(default=None, pattern=r"^(RELEASED|QUARANTINED|DAMAGED|BLOCKED)$")


@router.get("/warehouses")
def list_warehouses(db: Session = Depends(get_db)):
    return [
        {"id": w.id, "code": w.code, "name": w.name, "address": w.address, "active": w.active}
        for w in db.scalars(select(Warehouse).order_by(Warehouse.name)).all()
    ]


@router.post("/warehouses", status_code=201)
def create_warehouse(payload: WarehouseInput, db: Session = Depends(get_db)):
    if db.scalar(select(Warehouse).where(Warehouse.code == payload.code)):
        raise HTTPException(409, "Warehouse code already exists")
    warehouse = Warehouse(**payload.model_dump())
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    return {"id": warehouse.id, "code": warehouse.code, "name": warehouse.name, "address": warehouse.address, "active": warehouse.active}


@router.patch("/warehouses/{warehouse_id}")
def update_warehouse(warehouse_id: int, payload: WarehousePatch, db: Session = Depends(get_db)):
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(404, "Warehouse not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(warehouse, field, value)
    db.commit()
    return {"id": warehouse.id, "code": warehouse.code, "name": warehouse.name, "address": warehouse.address, "active": warehouse.active}


@router.get("/warehouses/{warehouse_id}/locations")
def list_locations(warehouse_id: int, db: Session = Depends(get_db)):
    if db.get(Warehouse, warehouse_id) is None:
        raise HTTPException(404, "Warehouse not found")
    return [
        {"id": loc.id, "warehouse_id": loc.warehouse_id, "parent_id": loc.parent_id, "code": loc.code,
         "name": loc.name, "level": loc.level, "storage_letter": loc.storage_letter, "active": loc.active}
        for loc in db.scalars(
            select(WarehouseLocation)
            .where(WarehouseLocation.warehouse_id == warehouse_id)
            .order_by(WarehouseLocation.level, WarehouseLocation.code)
        ).all()
    ]


@router.post("/warehouses/{warehouse_id}/locations", status_code=201)
def create_location(warehouse_id: int, payload: LocationInput, db: Session = Depends(get_db)):
    if db.get(Warehouse, warehouse_id) is None:
        raise HTTPException(404, "Warehouse not found")
    allowed_parents = {
        "FLOOR": set(),
        "ZONE": {"FLOOR"},
        "SECTION": {"FLOOR"},
        "RACK": {"ZONE", "SECTION"},
        "SHELF": {"RACK"},
        "BIN": {"SHELF"},
        "LOCATION": {"BIN"},
        "MIXED": {"FLOOR"},
    }
    parent = db.get(WarehouseLocation, payload.parent_id) if payload.parent_id else None
    if payload.level == "FLOOR":
        if payload.parent_id is not None:
            raise HTTPException(422, "A floor must be a root location")
    elif parent is None or parent.warehouse_id != warehouse_id or parent.level not in allowed_parents[payload.level]:
        expected = " or ".join(sorted(allowed_parents[payload.level]))
        raise HTTPException(422, f"{payload.level} must have a {expected} parent in this warehouse")
    storage_letter = payload.storage_letter.upper() if payload.storage_letter else None
    if storage_letter and db.scalar(select(WarehouseLocation.id).where(
        WarehouseLocation.warehouse_id == warehouse_id,
        WarehouseLocation.parent_id == payload.parent_id,
        WarehouseLocation.level == "SECTION",
        WarehouseLocation.storage_letter == storage_letter,
    )):
        raise HTTPException(409, f"Section {storage_letter} already exists on this floor")
    if db.scalar(select(WarehouseLocation).where(WarehouseLocation.warehouse_id == warehouse_id, WarehouseLocation.code == payload.code)):
        raise HTTPException(409, "Location code already exists in this warehouse")
    location = WarehouseLocation(
        warehouse_id=warehouse_id,
        **payload.model_dump(exclude={"storage_letter"}),
        storage_letter=storage_letter,
    )
    db.add(location)
    db.commit()
    db.refresh(location)
    return {"id": location.id, "warehouse_id": location.warehouse_id, "parent_id": location.parent_id,
            "code": location.code, "name": location.name, "level": location.level,
            "storage_letter": location.storage_letter, "active": location.active}


@router.get("/suppliers")
def list_suppliers(db: Session = Depends(get_db)):
    return [_contact_dict(item) for item in db.scalars(select(Supplier).order_by(Supplier.name)).all()]


@router.post("/suppliers", status_code=201)
def create_supplier(payload: ContactInput, db: Session = Depends(get_db)):
    return _create_contact(Supplier, payload, db)


@router.patch("/suppliers/{contact_id}")
def update_supplier(contact_id: int, payload: ContactPatch, db: Session = Depends(get_db)):
    return _update_contact(Supplier, contact_id, payload, db)


@router.get("/customers")
def list_customers(db: Session = Depends(get_db)):
    return [_contact_dict(item) for item in db.scalars(select(Customer).order_by(Customer.name)).all()]


@router.post("/customers", status_code=201)
def create_customer(payload: ContactInput, db: Session = Depends(get_db)):
    return _create_contact(Customer, payload, db)


@router.patch("/customers/{contact_id}")
def update_customer(contact_id: int, payload: ContactPatch, db: Session = Depends(get_db)):
    return _update_contact(Customer, contact_id, payload, db)


def _contact_dict(item):
    return {"id": item.id, "code": item.code, "name": item.name, "gstin": item.gstin, "phone": item.phone,
            "email": item.email, "address": item.address, "active": item.active}


def _create_contact(model, payload: ContactInput, db: Session):
    if db.scalar(select(model).where(model.code == payload.code)):
        raise HTTPException(409, "Contact code already exists")
    item = model(**payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return _contact_dict(item)


def _update_contact(model, contact_id: int, payload: ContactPatch, db: Session):
    item = db.get(model, contact_id)
    if item is None:
        raise HTTPException(404, "Contact not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    db.commit()
    return _contact_dict(item)


@router.get("/products/{product_id}")
def get_product(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Product not found")
    return _product_dict(product)


@router.patch("/products/{product_id}")
def update_product(product_id: int, payload: ProductPatch, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Product not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(product, field, value)
    db.commit()
    return _product_dict(product)


@router.delete("/products/{product_id}")
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(404, "Product not found")
    if db.scalar(select(Batch.id).where(Batch.product_id == product_id).limit(1)) is not None:
        raise HTTPException(409, "Cannot delete a product with batch records. Deactivate it to preserve history.")
    if db.scalar(select(GrnLineItem.id).where(GrnLineItem.product_id == product_id).limit(1)) is not None:
        raise HTTPException(409, "Cannot delete a product referenced by receiving history. Deactivate it instead.")
    if db.scalar(select(LedgerMovement.id).where(LedgerMovement.product_id == product_id).limit(1)) is not None:
        raise HTTPException(409, "Cannot delete a product referenced by stock ledger history. Deactivate it instead.")
    if db.scalar(select(RfidTag.id).where(RfidTag.product_id == product_id).limit(1)) is not None:
        raise HTTPException(409, "Cannot delete a product with RFID tags. Deactivate it instead.")
    if db.scalar(select(SalesOrderLine.id).where(SalesOrderLine.product_id == product_id).limit(1)) is not None:
        raise HTTPException(409, "Cannot delete a product referenced by sales history. Deactivate it instead.")
    try:
        db.delete(product)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Cannot delete a product linked to existing records. Deactivate it instead.") from exc
    return {"id": product_id, "deleted": True}


def _product_dict(product: Product):
    from app.services.storage_service import product_storage_letter

    return {
        "id": product.id, "code": product.code, "name": product.name, "hsn": product.hsn,
        "pack": product.pack, "manufacturer": product.manufacturer, "category": product.category,
        "subcategory": product.subcategory, "unit": product.unit,
        "purchase_price_paise": product.purchase_price_paise, "selling_price_paise": product.selling_price_paise,
        "tax_rate_bps": product.tax_rate_bps, "minimum_stock": product.minimum_stock,
        "reorder_level": product.reorder_level, "mrp_paise": product.mrp_paise,
        "mrp": product.mrp_paise / 100, "active": product.active,
        "storage_section": product.storage_section,
        "suggested_section": product_storage_letter(product),
    }


@router.post("/batches", status_code=201)
def create_batch(payload: BatchCreate, db: Session = Depends(get_db)):
    product = db.get(Product, payload.product_id)
    if product is None or not product.active:
        raise HTTPException(422, "Select an active product")
    if db.scalar(select(WarehouseLocation.id).where(WarehouseLocation.code == payload.location)) is None and payload.location:
        raise HTTPException(422, "Selected stock location does not exist")
    batch = Batch(
        product_id=payload.product_id,
        batch_number=payload.batch_number.strip(),
        manufacturing_date=payload.manufacturing_date,
        expiry_date=payload.expiry_date,
        quantity=0,
        quality_status="QUARANTINED",
        location=payload.location or "",
    )
    db.add(batch)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        from sqlalchemy.exc import IntegrityError
        if isinstance(exc, IntegrityError):
            raise HTTPException(409, "Batch number already exists for this product") from exc
        raise
    db.refresh(batch)
    return {"id": batch.id, "product_id": batch.product_id, "batch_number": batch.batch_number,
            "manufacturing_date": batch.manufacturing_date.isoformat() if batch.manufacturing_date else None,
            "expiry_date": batch.expiry_date.isoformat(), "quantity": batch.quantity,
            "quality_status": batch.quality_status, "location": batch.location}


@router.delete("/batches/{batch_id}")
def delete_batch(batch_id: int, db: Session = Depends(get_db)):
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(404, "Batch not found")
    if batch.quantity != 0:
        raise HTTPException(409, "Cannot delete a batch with on-hand stock. Keep it for inventory history.")
    references = (
        (GrnLineItem, GrnLineItem.batch_id, "receiving history"),
        (InventoryLocationBalance, InventoryLocationBalance.batch_id, "location balances"),
        (LocationMovement, LocationMovement.batch_id, "location movement history"),
        (PutawayTask, PutawayTask.batch_id, "putaway history"),
        (LedgerMovement, LedgerMovement.batch_id, "stock ledger history"),
        (RfidTag, RfidTag.batch_id, "RFID tags"),
        (StockReservation, StockReservation.batch_id, "stock reservations"),
    )
    for model, batch_column, history_name in references:
        if db.scalar(select(model.id).where(batch_column == batch_id).limit(1)) is not None:
            raise HTTPException(409, f"Cannot delete a batch referenced by {history_name}. Keep it for audit history.")
    try:
        db.delete(batch)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Cannot delete a batch linked to existing records. Keep it for audit history.") from exc
    return {"id": batch_id, "deleted": True}


@router.patch("/batches/{batch_id}")
def update_batch(batch_id: int, payload: BatchPatch, db: Session = Depends(get_db)):
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(404, "Batch not found")
    values = payload.model_dump(exclude_unset=True)
    manufacturing_date = values.pop("manufacturing_date", None)
    expiry_date = values.pop("expiry_date", None)
    if manufacturing_date:
        batch.manufacturing_date = manufacturing_date
    if expiry_date:
        batch.expiry_date = expiry_date
    if batch.manufacturing_date and batch.manufacturing_date >= batch.expiry_date:
        raise HTTPException(422, "Manufacturing date must be earlier than expiry date")
    if "location" in values:
        batch.location = values["location"]
    if "quality_status" in values:
        batch.quality_status = values["quality_status"]
    db.commit()
    return {"id": batch.id, "product_id": batch.product_id, "batch_number": batch.batch_number,
            "manufacturing_date": batch.manufacturing_date.isoformat() if batch.manufacturing_date else None,
            "expiry_date": batch.expiry_date.isoformat(), "quantity": batch.quantity,
            "quality_status": batch.quality_status, "location": batch.location}
