"""Carton verification and stable identities; all writes join the caller transaction."""
import json
import secrets
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from app.models import (Batch, CartonLocationMovement, CartonStockBalance, Document,
                        GrnCarton, GrnCartonItem, GrnLineItem, InventoryLocationBalance,
                        LocationMovement, Product, PutawayTask, ReceivingAudit, StockReservation,
                        ReceivingVariance, Warehouse, WarehouseLocation)
from app.models.entities import utcnow
from app.services.storage_service import location_path, product_storage_letter


def lock_receiving(db: Session, document_id: int) -> Document:
    # A conditional UPDATE locks the row on PostgreSQL and obtains a write lock
    # on SQLite before reading mutable receipt state. No lost read/modify/write.
    changed = db.execute(update(Document).where(
        Document.id == document_id, Document.status == "RECEIVING",
    ).values(status="RECEIVING").execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        if db.get(Document, document_id) is None:
            raise HTTPException(404, "GRN not found")
        raise HTTPException(409, "Only a GRN awaiting receipt can be changed")
    db.expire_all()
    return db.get(Document, document_id)


def carton_payload(carton: GrnCarton, document: Document | None = None,
                   items: list[dict] | None = None, location_name: str | None = None) -> str:
    # JSON remains directly readable by phone cameras; EPC remains a distinct,
    # fixed-width RFID value and is included so a scan can identify both.
    data = {
        "type": "CARTON", "id": carton.id, "code": carton.carton_code,
        "epc": carton.epc or f"CFE00000{carton.id:016X}",
        "grn": f"GRN-{carton.document_id:05d}",
        "invoice": (document.invoice_number if document else ""),
        "items": [{"product": row["product"] or "", "code": row["product_code"] or "", "batch": row["batch"] or "",
                   "expiry": row["expiry_date"], "qty": row["quantity"],
                   "unit": row["unit"] or ""}
                  for row in (items or [])],
        "location": location_name or "Basement",
    }
    return json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("|", "\\u007c")


def _ensure_section_leaf(db: Session, warehouse: Warehouse, section: WarehouseLocation,
                         prefix: str, letter: str) -> WarehouseLocation:
    parent = section
    for suffix, name, level in (
        ("R01", "Rack 01", "RACK"), ("S01", "Shelf 01", "SHELF"),
        ("B01", "Bin 01", "BIN"), ("L01", "Carton location", "LOCATION"),
    ):
        code = f"{warehouse.code}-{prefix}-{letter}-{suffix}"
        location = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == warehouse.id, WarehouseLocation.code == code,
        ))
        if location is None:
            display_name = f"Basement {letter} {name}" if prefix == "BSMT" else f"Ground Floor {letter} loose stock {name}"
            location = WarehouseLocation(warehouse_id=warehouse.id, parent_id=parent.id,
                code=code, name=display_name, level=level, active=True)
            db.add(location)
            db.flush()
        parent = location
    return parent


def basement_location(db: Session, warehouse: Warehouse, letter: str | None = None) -> WarehouseLocation:
    """Return the physical Basement location for one A–Z section (or mixed stock)."""
    code = f"{warehouse.code}-BSMT"
    floor = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id, WarehouseLocation.code == code,
    ))
    if floor is None:
        floor = WarehouseLocation(warehouse_id=warehouse.id, code=code,
                                  name="Basement", level="FLOOR", active=True)
        db.add(floor)
        db.flush()
    elif floor.parent_id is None:
        # Older installs used the Basement itself as a terminal MIXED location.
        # Turn it into a floor so cartons can live in real, selectable sections.
        floor.level = "FLOOR"
        floor.name = "Basement"
        floor.active = True
        db.flush()
    if letter is None:
        code = f"{warehouse.code}-BSMT-MIXED"
        mixed = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == warehouse.id, WarehouseLocation.code == code,
        ))
        if mixed is None:
            mixed = WarehouseLocation(warehouse_id=warehouse.id, parent_id=floor.id,
                code=code, name="Basement mixed cartons", level="MIXED", active=True)
            db.add(mixed)
            db.flush()
        return mixed
    normalized = letter.strip().upper()
    if len(normalized) != 1 or normalized not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        return basement_location(db, warehouse, None)
    section = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
        WarehouseLocation.parent_id == floor.id,
        WarehouseLocation.level == "SECTION",
        WarehouseLocation.storage_letter == normalized,
    ))
    if section is None:
        section = WarehouseLocation(warehouse_id=warehouse.id, parent_id=floor.id,
            code=f"{warehouse.code}-BSMT-{normalized}", name=f"Section {normalized}",
            level="SECTION", storage_letter=normalized, active=True)
        db.add(section)
        db.flush()
    return section


def ensure_default_section_locations(db: Session, warehouse: Warehouse) -> None:
    """Create Basement letter sections and Ground Floor loose-stock locations."""
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        basement_location(db, warehouse, letter)
    ground = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
        WarehouseLocation.code == f"{warehouse.code}-GF",
    ))
    if ground is None:
        ground = WarehouseLocation(warehouse_id=warehouse.id, code=f"{warehouse.code}-GF",
                                   name="Ground Floor", level="FLOOR", active=True)
        db.add(ground)
        db.flush()
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        section = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == warehouse.id,
            WarehouseLocation.parent_id == ground.id,
            WarehouseLocation.level == "SECTION",
            WarehouseLocation.storage_letter == letter,
        ))
        if section is None:
            section = WarehouseLocation(warehouse_id=warehouse.id, parent_id=ground.id,
                code=f"{warehouse.code}-GF-{letter}", name=f"Section {letter}",
                level="SECTION", storage_letter=letter, active=True)
            db.add(section)
            db.flush()
        _ensure_section_leaf(db, warehouse, section, "GF", letter)
    db.flush()


def _simplify_basement_hierarchy(db: Session, warehouse: Warehouse) -> None:
    """Move legacy Basement rack-tree stock to its letter section and retire the tree."""
    sections = db.scalars(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
        WarehouseLocation.level == "SECTION",
        WarehouseLocation.active.is_(True),
    )).all()
    all_locations = db.scalars(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id,
    )).all()
    by_id = {item.id: item for item in all_locations}
    for section in sections:
        ancestors = location_path(db, section)
        if not ancestors or ancestors[0].code != f"{warehouse.code}-BSMT":
            continue
        descendants = {section.id}
        changed = True
        while changed:
            changed = False
            for location in all_locations:
                if location.parent_id in descendants and location.id not in descendants:
                    descendants.add(location.id)
                    changed = True
        old_children = [by_id[item_id] for item_id in descendants if item_id != section.id]
        if not old_children:
            continue
        old_ids = {item.id for item in old_children}
        for balance in db.scalars(select(InventoryLocationBalance).where(
            InventoryLocationBalance.location_id.in_(old_ids),
        )).all():
            source_id = balance.location_id
            moved_quantity = balance.quantity
            target = db.scalar(select(InventoryLocationBalance).where(
                InventoryLocationBalance.batch_id == balance.batch_id,
                InventoryLocationBalance.location_id == section.id,
            ))
            if target is None:
                balance.location_id = section.id
            else:
                target.quantity += balance.quantity
                balance.quantity = 0
            if moved_quantity > 0:
                batch = db.get(Batch, balance.batch_id)
                if batch:
                    batch.location = section.code
                db.add(LocationMovement(batch_id=balance.batch_id, from_location_id=source_id,
                    to_location_id=section.id, quantity=moved_quantity,
                    movement_type="BSMT_SECTION_SIMPLIFY", reference=section.code,
                    reason="Basement stock moved to its alphabetic section", created_by="system"))
        for stock in db.scalars(select(CartonStockBalance).where(
            CartonStockBalance.location_id.in_(old_ids),
        )).all():
            stock.location_id = section.id
        for carton in db.scalars(select(GrnCarton).where(GrnCarton.location_id.in_(old_ids))).all():
            previous_id = carton.location_id
            carton.location_id = section.id
            db.add(CartonLocationMovement(carton_id=carton.id, from_location_id=previous_id,
                to_location_id=section.id, reason="Basement carton location simplified to its section",
                created_by="system"))
        db.execute(update(StockReservation).where(
            StockReservation.location_id.in_(old_ids), StockReservation.status == "RESERVED",
        ).values(location_id=section.id))
        db.execute(update(PutawayTask).where(
            PutawayTask.destination_location_id.in_(old_ids),
        ).values(destination_location_id=section.id))
        for child in old_children:
            child.active = False
    db.flush()


def migrate_pending_grn_putaway_to_basement(db: Session) -> int:
    """Place legacy receipts into Basement A–Z sections and preserve stock totals."""
    warehouse = db.scalar(select(Warehouse).where(Warehouse.active.is_(True)).order_by(Warehouse.id))
    if warehouse is None:
        return 0
    ensure_default_section_locations(db, warehouse)
    _simplify_basement_hierarchy(db, warehouse)
    basement = db.scalar(select(WarehouseLocation).where(
        WarehouseLocation.warehouse_id == warehouse.id, WarehouseLocation.code == f"{warehouse.code}-BSMT",
    ))

    def carton_destination(carton: GrnCarton | None, fallback_batch: Batch | None = None) -> WarehouseLocation:
        letters: set[str | None] = set()
        if carton:
            rows = db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all()
            for row in rows:
                line = db.get(GrnLineItem, row.grn_line_id)
                product = db.get(Product, line.product_id) if line else None
                letters.add(product_storage_letter(product) if product else None)
        if not letters and fallback_batch:
            product = db.get(Product, fallback_batch.product_id)
            letters.add(product_storage_letter(product) if product else None)
        if len(letters) == 1 and None not in letters:
            return basement_location(db, warehouse, next(iter(letters)))
        return basement_location(db, warehouse, None)

    tasks = db.scalars(select(PutawayTask).join(Document).where(
        PutawayTask.status == "PENDING", Document.status == "POSTED",
    ).order_by(PutawayTask.id)).all()
    migrated = 0
    for task in tasks:
        batch = db.get(Batch, task.batch_id)
        if batch is None:
            continue
        stock = db.scalar(select(CartonStockBalance).where(
            CartonStockBalance.carton_id == task.carton_id,
            CartonStockBalance.batch_id == task.batch_id,
        )) if task.carton_id else None
        carton = db.get(GrnCarton, task.carton_id) if task.carton_id else None
        if stock and stock.location_id is not None:
            destination = db.get(WarehouseLocation, stock.location_id)
            if destination is None or not destination.active:
                continue
        else:
            destination = carton_destination(db.get(GrnCarton, task.carton_id) if task.carton_id else None, batch)
            if carton and carton.location_id not in (None, destination.id, basement.id if basement else None):
                continue
            located_quantity = db.scalar(select(func.coalesce(func.sum(
                InventoryLocationBalance.quantity), 0)).where(
                    InventoryLocationBalance.batch_id == batch.id,
            )) or 0
            if batch.quantity - located_quantity < task.quantity:
                continue
            balance = db.scalar(select(InventoryLocationBalance).where(
                InventoryLocationBalance.batch_id == batch.id,
                InventoryLocationBalance.location_id == destination.id,
            ))
            if balance is None:
                db.add(InventoryLocationBalance(batch_id=batch.id, location_id=destination.id,
                                                quantity=task.quantity))
            else:
                balance.quantity += task.quantity
            db.add(LocationMovement(batch_id=batch.id, to_location_id=destination.id,
                quantity=task.quantity, movement_type="GRN_RECEIPT",
                reference=f"GRN-{task.document_id:05d}-TASK-{task.id}",
                reason="Legacy received stock assigned to its Basement A–Z section",
                created_by="system"))
            if task.carton_id:
                if stock is None:
                    stock = CartonStockBalance(carton_id=task.carton_id, batch_id=batch.id,
                                               location_id=destination.id, quantity=task.quantity)
                    db.add(stock)
                else:
                    stock.location_id = destination.id

        if carton:
            if carton.location_id is None:
                db.add(CartonLocationMovement(carton_id=carton.id,
                    to_location_id=destination.id,
                    reason="Legacy received carton assigned to its Basement A–Z section",
                    created_by="system"))
            carton.location_id = destination.id
            carton.status = "STORED"
        task.destination_location_id = destination.id
        task.status = "COMPLETED"
        task.confirmed_by = "system"
        task.completed_at = utcnow()
        migrated += 1
    # Re-home stock already posted to the old, letter-less Basement root.
    if basement is not None:
        source_balances = db.scalars(select(InventoryLocationBalance).where(
            InventoryLocationBalance.location_id == basement.id,
            InventoryLocationBalance.quantity > 0,
        )).all()
        for source in source_balances:
            batch = db.get(Batch, source.batch_id)
            if batch is None:
                continue
            stock_rows = db.scalars(select(CartonStockBalance).where(
                CartonStockBalance.batch_id == batch.id,
                CartonStockBalance.location_id == basement.id,
                CartonStockBalance.quantity > 0,
            )).all()
            allocations: dict[int, int] = {}
            for stock in stock_rows:
                carton = db.get(GrnCarton, stock.carton_id)
                destination = carton_destination(carton, batch)
                stock.location_id = destination.id
                allocations[destination.id] = allocations.get(destination.id, 0) + stock.quantity
                if carton and carton.location_id == basement.id:
                    carton.location_id = destination.id
                    db.add(CartonLocationMovement(carton_id=carton.id, from_location_id=basement.id,
                        to_location_id=destination.id, reason="Assigned legacy Basement carton to its A–Z section",
                        created_by="system"))
            assigned_to_cartons = sum(allocations.values())
            if assigned_to_cartons > source.quantity:
                raise RuntimeError(f"Carton stock exceeds the Basement balance for batch {batch.id}; refusing an unsafe location migration.")
            unassigned = source.quantity - assigned_to_cartons
            product = db.get(Product, batch.product_id)
            if unassigned:
                destination = basement_location(db, warehouse, product_storage_letter(product) if product else None)
                allocations[destination.id] = allocations.get(destination.id, 0) + unassigned
            for reservation in db.scalars(select(StockReservation).where(
                StockReservation.batch_id == batch.id,
                StockReservation.location_id == basement.id,
                StockReservation.status == "RESERVED",
            )).all():
                reserved_carton = db.get(GrnCarton, reservation.carton_id) if reservation.carton_id else None
                reservation.location_id = carton_destination(
                    reserved_carton, batch,
                ).id if reserved_carton else basement_location(
                    db, warehouse, product_storage_letter(product) if product else None,
                ).id
            for destination_id, quantity in allocations.items():
                target = db.scalar(select(InventoryLocationBalance).where(
                    InventoryLocationBalance.batch_id == batch.id,
                    InventoryLocationBalance.location_id == destination_id,
                ))
                if target is None:
                    db.add(InventoryLocationBalance(batch_id=batch.id, location_id=destination_id, quantity=quantity))
                else:
                    target.quantity += quantity
                db.add(LocationMovement(batch_id=batch.id, from_location_id=basement.id,
                    to_location_id=destination_id, quantity=quantity,
                    movement_type="BSMT_SECTION_ASSIGN", reference=f"BATCH-{batch.id}",
                    reason="Existing Basement stock assigned to its A–Z section", created_by="system"))
            source.quantity = 0
            product = db.get(Product, batch.product_id)
            for task in db.scalars(select(PutawayTask).where(
                PutawayTask.batch_id == batch.id,
                PutawayTask.destination_location_id == basement.id,
            )).all():
                task_carton = db.get(GrnCarton, task.carton_id) if task.carton_id else None
                task.destination_location_id = carton_destination(task_carton, batch).id

        for carton in db.scalars(select(GrnCarton).where(GrnCarton.location_id == basement.id)).all():
            destination = carton_destination(carton)
            if destination.id == basement.id:
                continue
            carton.location_id = destination.id
            db.add(CartonLocationMovement(carton_id=carton.id, from_location_id=basement.id,
                to_location_id=destination.id, reason="Assigned legacy Basement carton to its A–Z section",
                created_by="system"))
            for task in db.scalars(select(PutawayTask).where(PutawayTask.carton_id == carton.id)).all():
                task.destination_location_id = destination.id
    return migrated


def new_expected_carton(db: Session, document: Document, line: GrnLineItem) -> GrnCarton:
    carton = GrnCarton(document_id=document.id, grn_line_id=line.id,
                       carton_code=f"GRN-{document.id:05d}-CTN-{line.line_number:03d}",
                       expected_quantity=line.expected_quantity, status="PENDING",
                       verification_status="PENDING", epc=secrets.token_hex(12).upper())
    db.add(carton)
    return carton


def audit(db: Session, document_id: int, carton_id: int | None,
          action: str, operator: str, before: dict, after: dict):
    db.add(ReceivingAudit(document_id=document_id, carton_id=carton_id,
                          action=action, operator=operator,
                          before_json=json.dumps(before, default=str),
                          after_json=json.dumps(after, default=str)))


def reconcile_variance(db: Session, line: GrnLineItem, carton: GrnCarton | None,
                       actual: int, reason: str, operator: str):
    key = f"carton:{carton.id}:line:{line.id}" if carton else f"line:{line.id}"
    record = db.scalar(select(ReceivingVariance).where(ReceivingVariance.identity_key == key))
    expected = carton.expected_quantity if carton else line.expected_quantity
    delta = actual - expected
    if not delta:
        if record:
            record.actual_quantity = actual
            record.variance_quantity = 0
            record.status = "RESOLVED"
            record.resolved_by = operator
            record.resolved_at = utcnow()
            record.resolution_remarks = "Verification corrected to expected quantity before posting."
        return
    if record is None:
        record = ReceivingVariance(identity_key=key, document_id=line.document_id,
                                    grn_line_id=line.id, carton_id=carton.id if carton else None)
        db.add(record)
    # A genuine changed verification reopens review; identical API retries are
    # detected by the caller before reaching this function.
    record.expected_quantity = expected
    record.actual_quantity = actual
    record.variance_quantity = delta
    record.variance_type = "SHORTAGE" if delta < 0 else "EXCESS"
    record.reason = reason
    record.status = "OPEN"
    record.verified_by = operator
    record.resolved_by = ""
    record.resolved_at = None
    record.resolution_remarks = ""



def carton_printable(db: Session, carton: GrnCarton) -> bool:
    """Read-only eligibility shared by UI metadata and printer label endpoints.

    Legacy manual cartons were created by an authenticated physical scan, before
    the explicit presence column existed. Their existing scan actor/time/status
    can establish presence; this function never writes a verification timestamp.
    """
    document = db.get(Document, carton.document_id)
    if document is None:
        return False
    if document.carton_mode == "LINE":
        return bool(carton.quantity_verified_at is not None and carton.physically_present
                    and (carton.actual_quantity or 0) > 0)
    present = carton.physically_present is True or (
        carton.physically_present is None
        and bool(carton.verified_by)
        and carton.verified_at is not None
        and carton.status in {"IN_PROGRESS", "VERIFIED", "RECEIVED", "STORED"}
    )
    if not present:
        return False
    items = db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all()
    if not items or any(row.quantity <= 0 for row in items):
        return False
    for row in items:
        line = db.get(GrnLineItem, row.grn_line_id)
        if line is None or line.document_id != carton.document_id or line.verified_quantity is None:
            return False
        total = db.scalar(select(func.coalesce(func.sum(GrnCartonItem.quantity), 0)).join(
            GrnCarton, GrnCarton.id == GrnCartonItem.carton_id).where(
            GrnCarton.document_id == carton.document_id,
            GrnCartonItem.grn_line_id == line.id,
        )) or 0
        if total != line.verified_quantity:
            return False
    return True


def carton_dict(db: Session, carton: GrnCarton) -> dict:
    line = db.get(GrnLineItem, carton.grn_line_id) if carton.grn_line_id else None
    product = db.get(Product, line.product_id) if line else None
    batch = db.get(Batch, line.batch_id) if line else None
    items = []
    for row in db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all():
        item_line = db.get(GrnLineItem, row.grn_line_id)
        item_product = db.get(Product, item_line.product_id)
        item_batch = db.get(Batch, item_line.batch_id)
        items.append({"grn_line_id": row.grn_line_id, "product": item_product.name,
                      "product_code": item_product.code, "batch": item_batch.batch_number,
                      "expiry_date": item_batch.expiry_date.isoformat(), "quantity": row.quantity,
                      "unit": item_product.unit, "section": product_storage_letter(item_product)})
    verified = carton.quantity_verified_at is not None
    document = db.get(Document, carton.document_id)
    location = db.get(WarehouseLocation, carton.location_id) if carton.location_id else None
    qr_location = "Basement mixed"
    if location:
        path = location_path(db, location)
        floor = next((part.name for part in path if part.level == "FLOOR"), location.name)
        letter = next((part.storage_letter for part in reversed(path) if part.level == "SECTION"), None)
        qr_location = f"{floor} {letter}" if letter else floor
    elif items:
        letters = {item["section"] for item in items}
        if len(letters) == 1 and None not in letters:
            qr_location = f"Basement {next(iter(letters))}"
    return {
        "id": carton.id, "carton_code": carton.carton_code, "grn_line_id": carton.grn_line_id,
        "product": product.name if product else "Mixed / manual carton",
        "product_code": product.code if product else "", "batch": batch.batch_number if batch else "",
        "expiry_date": batch.expiry_date.isoformat() if batch else "",
        "unit": product.unit if product else "unit", "storage_section": product_storage_letter(product) if product else None,
        "status": carton.status, "mixed": carton.mixed, "location_id": carton.location_id,
        "expected_quantity": carton.expected_quantity, "actual_quantity": carton.actual_quantity,
        "variance_quantity": (carton.actual_quantity - carton.expected_quantity) if carton.actual_quantity is not None else None,
        "verification_status": carton.verification_status, "physically_present": carton.physically_present,
        "verified": verified, "printable": carton_printable(db, carton),
        "verified_by": carton.verified_by,
        "verified_at": carton.quantity_verified_at.isoformat() if verified else None,
        "reason": carton.verification_reason, "epc": carton.epc,
        "qr_payload": carton_payload(carton, document, items, qr_location), "items": items,
    }


def verify_quantity(db: Session, document: Document, carton: GrnCarton,
                    actual: int, present: bool, acknowledgement: bool,
                    reason: str, operator: str) -> dict:
    if carton.grn_line_id is None:
        raise HTTPException(409, "This is a manual/mixed carton. Verify its lines and assign its actual contents first.")
    if not present and actual != 0:
        raise HTTPException(422, "A missing carton must have zero received quantity")
    reason = reason.strip()
    delta = actual - carton.expected_quantity
    if (delta or not present) and (not acknowledgement or len(reason) < 3):
        raise HTTPException(422, "Acknowledge the variance and enter a reason of at least 3 characters")
    if carton.quantity_verified_at and (carton.actual_quantity, carton.physically_present, carton.verification_reason) == (actual, present, reason):
        return carton_dict(db, carton)
    line = db.get(GrnLineItem, carton.grn_line_id)
    before = {"quantity": carton.actual_quantity, "present": carton.physically_present,
              "reason": carton.verification_reason, "status": carton.verification_status}
    carton.actual_quantity = actual
    carton.physically_present = present
    carton.verification_status = "MISSING" if not present else "SHORTAGE" if delta < 0 else "EXCESS" if delta > 0 else "MATCHED"
    carton.status = "VERIFIED" if present else "MISSING"
    carton.quantity_verified_at = utcnow()
    carton.verified_at = carton.quantity_verified_at
    carton.verified_by = operator
    carton.verification_reason = reason
    if not carton.epc:
        carton.epc = secrets.token_hex(12).upper()
    line.verified_quantity = actual
    line.verified_by = operator
    line.verified_at = carton.quantity_verified_at
    db.query(GrnCartonItem).filter(GrnCartonItem.carton_id == carton.id).delete()
    if actual > 0:
        db.add(GrnCartonItem(carton_id=carton.id, grn_line_id=line.id, quantity=actual))
    reconcile_variance(db, line, carton, actual, reason, operator)
    audit(db, document.id, carton.id, "carton.verify", operator, before,
          {"quantity": actual, "present": present, "reason": reason, "status": carton.verification_status})
    db.flush()
    return carton_dict(db, carton)
