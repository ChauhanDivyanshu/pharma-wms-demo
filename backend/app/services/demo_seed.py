from datetime import date, timedelta
import json
import os
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.core.demo_accounts import configured_demo_password, demo_mode_enabled
from app.core.security import hash_password
from app.core.rbac import bootstrap_rbac
from app.models import Batch, Customer, LedgerMovement, InventoryLocationBalance, LocationMovement, Product, RbacMigration, Role, Supplier, User, Warehouse, WarehouseLocation
from app.services.ocr_service import KNOWN_PRODUCTS

def seed_demo(db: Session):
    if os.getenv("WMS_FORCE_DEMO_SEED_AFTER_RESET", "").strip().lower() not in {"1", "true", "yes"}:
        reset_marker = db.scalar(select(RbacMigration).order_by(RbacMigration.applied_at.desc()).limit(1))
        if reset_marker:
            try:
                report = json.loads(reset_marker.report_json or "{}")
            except json.JSONDecodeError:
                report = {}
            if report.get("last_reset", {}).get("demo_seed_disabled"):
                return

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

    basement = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
        WarehouseLocation.code == f"{warehouse.code}-BSMT",
    ))
    if basement is None:
        db.add(WarehouseLocation(warehouse_id=warehouse.id, code=f"{warehouse.code}-BSMT",
                                 name="Basement", level="MIXED", active=True))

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
    bootstrap_rbac(db)
    db.commit()
