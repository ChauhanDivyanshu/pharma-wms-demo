import io
import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
import qrcode

from app.database.session import get_db
from app.models import (
    Batch, CartonLocationMovement, CartonStockBalance, Document, GrnCarton, GrnCartonItem, GrnLineItem,
    InventoryLocationBalance, LocationMovement, Product, PutawayTask,
    StockReservation, WarehouseLocation,
)
from app.models.entities import utcnow
from app.services.receiving_service import carton_dict, carton_printable, lock_receiving
from app.services.storage_service import (
    location_dict, location_path, product_storage_letter, section_for_location, suggested_locations,
)

router = APIRouter()


class PutawayConfirmation(BaseModel):
    location_id: int | None = Field(default=None, gt=0)
    scanned_code: str | None = Field(default=None, min_length=1, max_length=80)
    override_reason: str = Field(default="", max_length=240)

    @model_validator(mode="after")
    def require_one_destination(self):
        if (self.location_id is None) == (self.scanned_code is None):
            raise ValueError("Provide either a location ID or a scanned location code")
        return self


class StockMove(BaseModel):
    batch_id: int = Field(gt=0)
    from_location_id: int = Field(gt=0)
    to_location_id: int = Field(gt=0)
    quantity: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=240)


class CartonContentsInput(BaseModel):
    items: list[dict]


class CartonLocationInput(BaseModel):
    location_id: int = Field(gt=0)
    override_reason: str = Field(default="", max_length=240)


class CartonMove(BaseModel):
    location_id: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=240)


def _can_override(request: Request) -> bool:
    permissions = request.state.permissions
    return "master.update" in permissions or "system.configure" in permissions


def _eligible_location(db: Session, location_id: int) -> WarehouseLocation:
    location = db.get(WarehouseLocation, location_id)
    if location is None or not location.active:
        raise HTTPException(422, "Destination location is missing or inactive")
    if location.level not in {"SECTION", "BIN", "LOCATION", "MIXED"}:
        raise HTTPException(422, "Stock must be assigned to an active Basement section or a Ground Floor storage location")
    if location.level != "MIXED" and db.scalar(select(WarehouseLocation.id).where(
        WarehouseLocation.parent_id == location.id,
        WarehouseLocation.active.is_(True),
    )):
        raise HTTPException(422, "Select a leaf bin or location; this location has active child locations")
    return location


def _check_section_override(
    db: Session,
    request: Request,
    location: WarehouseLocation,
    expected_letter: str | None,
    reason: str,
) -> None:
    actual_letter = section_for_location(db, location)
    if expected_letter is not None and actual_letter == expected_letter:
        return
    if not _can_override(request):
        raise HTTPException(403, "An authorized warehouse manager must approve a cross-section location")
    if not reason.strip():
        raise HTTPException(422, "Enter an override reason for this location assignment")


def _balance(db: Session, batch_id: int, location_id: int) -> InventoryLocationBalance:
    row = db.scalar(select(InventoryLocationBalance).where(
        InventoryLocationBalance.batch_id == batch_id,
        InventoryLocationBalance.location_id == location_id,
    ))
    if row is None:
        row = InventoryLocationBalance(batch_id=batch_id, location_id=location_id, quantity=0)
        db.add(row)
        db.flush()
    return row


def _legacy_source_balance(db: Session, batch: Batch, source: WarehouseLocation) -> InventoryLocationBalance:
    existing = db.scalar(select(InventoryLocationBalance.id).where(
        InventoryLocationBalance.batch_id == batch.id,
    ))
    if existing is None:
        balance = _balance(db, batch.id, source.id)
        balance.quantity = batch.quantity
        db.add(LocationMovement(
            batch_id=batch.id,
            to_location_id=source.id,
            quantity=batch.quantity,
            movement_type="LEGACY_LOCATION_IMPORT",
            reference=f"BATCH-{batch.id}",
            reason="Imported the existing batch location into location-level inventory",
            created_by="system",
        ))
        db.flush()
        return balance
    return _balance(db, batch.id, source.id)


@router.get("/storage/suggestions")
def storage_suggestions(
    product_id: int | None = None,
    name: str | None = None,
    warehouse_id: int | None = None,
    db: Session = Depends(get_db),
):
    product = db.get(Product, product_id) if product_id else None
    if product_id and product is None:
        raise HTTPException(404, "Product not found")
    product_name = product.name if product else (name or "").strip()
    if not product_name:
        raise HTTPException(422, "Provide a product ID or medicine name")
    return suggested_locations(
        db,
        product_name,
        product.storage_section if product else None,
        warehouse_id,
    )


@router.get("/storage/locations")
def storage_locations(db: Session = Depends(get_db)):
    return [
        location_dict(db, location)
        for location in db.scalars(select(WarehouseLocation).order_by(WarehouseLocation.code)).all()
    ]


@router.get("/storage/floors")
def storage_floors(db: Session = Depends(get_db)):
    roots = {}
    for location in db.scalars(select(WarehouseLocation).where(WarehouseLocation.active.is_(True))).all():
        path = location_path(db, location)
        if path and (path[0].level == "FLOOR" or path[0].code.endswith(("-BSMT", "-GF", "-1F", "-2F", "-FF"))):
            root = path[0]
            roots[root.code] = {"code": root.code, "name": root.name, "display_name": root.name}
    return sorted(roots.values(), key=lambda floor: (0 if "BSMT" in floor["code"] else 1, floor["name"]))


@router.get("/storage/section-balances")
def storage_section_balances(floor_code: str, letter: str, db: Session = Depends(get_db)):
    letter = letter.upper()
    if len(letter) != 1 or letter not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        raise HTTPException(422, "Choose a section from A to Z")
    floors = {item["code"] for item in storage_floors(db)}
    if floor_code not in floors:
        raise HTTPException(422, "Choose a configured warehouse floor")
    rows = db.scalars(select(InventoryLocationBalance).where(InventoryLocationBalance.quantity > 0)).all()
    result = []
    for balance in rows:
        location = db.get(WarehouseLocation, balance.location_id)
        batch = db.get(Batch, balance.batch_id)
        product = db.get(Product, batch.product_id) if batch else None
        path = location_path(db, location) if location else []
        if not product or not batch or not path or path[0].code != floor_code or product_storage_letter(product) != letter:
            continue
        result.append({"id":batch.id,"product_id":product.id,"product":product.name,
                       "batch_number":batch.batch_number,"manufacturing_date":batch.manufacturing_date.isoformat() if batch.manufacturing_date else None,
                       "expiry_date":batch.expiry_date.isoformat(),"quantity":balance.quantity,
                       "location":" / ".join(location_dict(db, location)["display_path"]),
                       "location_code":location.code,"quality_status":batch.quality_status})
    return result


@router.get("/storage/overview")
def storage_overview(floor_code: str | None = None, db: Session = Depends(get_db)):
    products = db.scalars(select(Product).where(Product.active.is_(True))).all()
    batches = db.scalars(select(Batch)).all()
    locations = db.scalars(select(WarehouseLocation).where(WarehouseLocation.active.is_(True))).all()
    roots = {location.id: location_path(db, location)[0] for location in locations if location_path(db, location)}
    floors = {root.code for root in roots.values() if root.level == "FLOOR" or root.code.endswith(("-BSMT", "-GF", "-1F", "-2F", "-FF"))}
    if floor_code and floor_code not in floors:
        raise HTTPException(422, "Choose a configured warehouse floor")
    if floor_code:
        locations = [location for location in locations if roots.get(location.id) and roots[location.id].code == floor_code]
    balances = db.scalars(select(InventoryLocationBalance).where(InventoryLocationBalance.quantity > 0)).all()
    location_qty: dict[int, int] = {}
    batch_qty: dict[int, int] = {}
    for balance in balances:
        location_qty[balance.location_id] = location_qty.get(balance.location_id, 0) + balance.quantity
        batch_qty[balance.batch_id] = batch_qty.get(balance.batch_id, 0) + balance.quantity
    products_by_id = {item.id: item for item in products}
    batches_by_id = {item.id: item for item in batches}
    section_locations: dict[str, set[int]] = {letter: set() for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    active_children = {location.parent_id for location in locations if location.parent_id is not None}
    usable_locations = [location for location in locations
                        if location.level in {"SECTION", "BIN", "LOCATION", "MIXED"}]
    leaf_location_ids: dict[str, set[int]] = {letter: set() for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    for location in usable_locations:
        letter = section_for_location(db, location)
        if letter in section_locations:
            section_locations[letter].add(location.id)
            if location.id not in active_children:
                leaf_location_ids[letter].add(location.id)
    cartons = db.scalars(select(GrnCarton)).all()
    if floor_code:
        cartons = [carton for carton in cartons if carton.location_id in {loc.id for loc in locations}]
    pending = db.scalars(select(PutawayTask).where(PutawayTask.status == "PENDING")).all()
    if floor_code:
        pending = [task for task in pending if task.suggested_location_id in {loc.id for loc in locations}]
    result = []
    today = date.today()
    for letter, location_ids in section_locations.items():
        section_product_ids = {
            product.id for product in products
            if product_storage_letter(product) == letter
        }
        section_batch_ids = {
            batch.id for batch in batches
            if batch.product_id in section_product_ids
        }
        occupied = sum(1 for location_id in location_ids if location_qty.get(location_id, 0) > 0)
        occupied_leaf = sum(1 for location_id in leaf_location_ids[letter] if location_qty.get(location_id, 0) > 0)
        section_batch_stock = {
            batch.id: sum(balance.quantity for balance in balances
                          if balance.batch_id == batch.id and balance.location_id in location_ids)
            for batch in batches if batch.product_id in section_product_ids
        }
        section_cartons = [
            carton for carton in cartons
            if carton.location_id in location_ids
        ]
        low_stock = sum(
            1 for product in products
            if product.id in section_product_ids
            and product.reorder_level > 0
            and sum(section_batch_stock.get(batch.id, 0) for batch in batches if batch.product_id == product.id) < product.reorder_level
        )
        near_expiry = sum(
            1 for batch in batches
            if batch.id in section_batch_ids
            and today <= batch.expiry_date <= today + timedelta(days=90)
            and section_batch_stock.get(batch.id, 0) > 0
        )
        floor_products = {batch.product_id for batch in batches if batch.id in batch_qty and any(
            balance.batch_id == batch.id and balance.location_id in location_ids and balance.quantity > 0 for balance in balances)}
        result.append({
            "letter": letter,
            "products": len(floor_products) if floor_code else len(section_product_ids),
            "cartons": len(section_cartons),
            "available_stock": sum(
                balance.quantity for balance in balances
                if balance.location_id in location_ids
            ),
            "occupied_locations": occupied,
            "empty_locations": max(len(leaf_location_ids[letter]) - occupied_leaf, 0),
            "low_stock_alerts": low_stock,
            "near_expiry_items": near_expiry,
            "pending_putaway": sum(1 for task in pending if task.suggested_section == letter),
            "locations": len(leaf_location_ids[letter]),
        })
    return result


@router.get("/storage/search")
def search_storage(q: str = "", db: Session = Depends(get_db)):
    term = q.strip()
    carton_id = None
    if term.startswith("WMS:CARTON:") and term.removeprefix("WMS:CARTON:").isdigit():
        carton_id = int(term.removeprefix("WMS:CARTON:"))
    elif term.startswith("{"):
        try:
            payload = json.loads(term)
            if payload.get("type") in {"CARTON", "WMS_CARTON"}:
                carton_id = int(payload.get("carton_id") or payload.get("id"))
        except (ValueError, TypeError, AttributeError):
            pass
    if carton_id is not None:
        carton = db.get(GrnCarton, carton_id)
        return [{"type": "CARTON", **get_carton(carton.id, db)}] if carton else []
    tagged = db.scalar(select(GrnCarton).where(GrnCarton.epc == term.upper())) if term else None
    if tagged:
        return [{"type": "CARTON", **get_carton(tagged.id, db)}]
    if not term:
        return []
    pattern = f"%{term}%"
    products = db.scalars(select(Product).where(
        Product.name.ilike(pattern) | Product.code.ilike(pattern)
    ).order_by(Product.name).limit(50)).all()
    batches = db.scalars(select(Batch).where(Batch.batch_number.ilike(pattern)).limit(50)).all()
    locations = db.scalars(select(WarehouseLocation).where(
        WarehouseLocation.code.ilike(pattern) | WarehouseLocation.name.ilike(pattern)
    ).limit(50)).all()
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.carton_code.ilike(pattern)).limit(50)).all()
    result = []
    for product in products:
        result.append({
            "type": "PRODUCT",
            "product": product.name,
            "product_code": product.code,
            "section": product_storage_letter(product),
            "locations": [
                location_dict(db, db.get(WarehouseLocation, balance.location_id))
                for balance in db.scalars(
                    select(InventoryLocationBalance).join(Batch)
                    .where(Batch.product_id == product.id, InventoryLocationBalance.quantity > 0)
                ).all()
                if db.get(WarehouseLocation, balance.location_id)
            ],
        })
    for batch in batches:
        product = db.get(Product, batch.product_id)
        balances = db.scalars(select(InventoryLocationBalance).where(
            InventoryLocationBalance.batch_id == batch.id,
            InventoryLocationBalance.quantity > 0,
        )).all()
        result.append({
            "type": "BATCH",
            "product": product.name if product else "",
            "product_code": product.code if product else "",
            "batch": batch.batch_number,
            "expiry_date": batch.expiry_date.isoformat(),
            "quantity": batch.quantity,
            "section": product_storage_letter(product) if product else None,
            "locations": [location_dict(db, db.get(WarehouseLocation, row.location_id)) for row in balances],
        })
    for location in locations:
        result.append({"type": "LOCATION", **location_dict(db, location)})
    for carton in cartons:
        location = db.get(WarehouseLocation, carton.location_id) if carton.location_id else None
        result.append({
            "type": "CARTON",
            "carton_id": carton.id,
            "carton_code": carton.carton_code,
            "status": carton.status,
            "mixed": carton.mixed,
            "location": location_dict(db, location) if location else None,
        })
    return result


@router.get("/storage/putaway")
def pending_putaway(db: Session = Depends(get_db)):
    tasks = db.scalars(select(PutawayTask).order_by(PutawayTask.created_at.desc())).all()
    result = []
    for task in tasks:
        batch = db.get(Batch, task.batch_id)
        product = db.get(Product, batch.product_id) if batch else None
        result.append({
            "id": task.id,
            "carton_id": task.carton_id,
            "document_id": task.document_id,
            "grn_line_id": task.grn_line_id,
            "batch_id": task.batch_id,
            "product": product.name if product else "",
            "product_code": product.code if product else "",
            "batch": batch.batch_number if batch else "",
            "expiry_date": batch.expiry_date.isoformat() if batch else "",
            "quantity": task.quantity,
            "suggested_section": task.suggested_section,
            "suggested_location": location_dict(db, db.get(WarehouseLocation, task.suggested_location_id)) if task.suggested_location_id else None,
            "destination_location": location_dict(db, db.get(WarehouseLocation, task.destination_location_id)) if task.destination_location_id else None,
            "status": task.status,
            "override_reason": task.override_reason,
        })
    return result


def _confirm_putaway(
    task_id: int,
    payload: PutawayConfirmation,
    request: Request,
    db: Session,
):
    db.flush()
    candidate = db.get(PutawayTask, task_id)
    if candidate is None:
        raise HTTPException(404, "Putaway task not found")
    # Lock a shared carton before any individual task/batch. Different contents
    # cannot concurrently place the same physical carton in different bins.
    if candidate.carton_id:
        db.execute(update(GrnCarton).where(GrnCarton.id == candidate.carton_id).values(
            status=GrnCarton.status).execution_options(synchronize_session=False))
    changed = db.execute(update(PutawayTask).where(
        PutawayTask.id == task_id, PutawayTask.status == "PENDING",
    ).values(status="PENDING").execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        if db.get(PutawayTask, task_id) is None:
            raise HTTPException(404, "Putaway task not found")
        raise HTTPException(409, "This putaway task is already complete")
    db.expire_all()
    task = db.get(PutawayTask, task_id)
    db.execute(update(Batch).where(Batch.id == task.batch_id).values(quantity=Batch.quantity))
    db.expire_all()
    location = (
        db.get(WarehouseLocation, payload.location_id)
        if payload.location_id is not None
        else db.scalar(select(WarehouseLocation).where(WarehouseLocation.code == payload.scanned_code))
    )
    if location is None:
        raise HTTPException(404, "Scanned or selected location was not found")
    location = _eligible_location(db, location.id)
    batch = db.get(Batch, task.batch_id)
    product = db.get(Product, batch.product_id)
    linked_carton = db.get(GrnCarton, task.carton_id) if task.carton_id else None
    if linked_carton:
        completed_locations = db.scalars(select(PutawayTask.destination_location_id).where(
            PutawayTask.carton_id == linked_carton.id, PutawayTask.status == "COMPLETED")).all()
        if any(value != location.id for value in completed_locations):
            raise HTTPException(409, "All contents of one carton must use the same physical location")
    if linked_carton and linked_carton.mixed:
        if location.level != "MIXED":
            raise HTTPException(422, "Mixed cartons require a designated mixed location")
    else:
        _check_section_override(db, request, location, task.suggested_section, payload.override_reason)
    currently_located = db.scalar(select(func.coalesce(func.sum(InventoryLocationBalance.quantity), 0)).where(
        InventoryLocationBalance.batch_id == batch.id,
    )) or 0
    if task.quantity > batch.quantity - currently_located:
        raise HTTPException(409, "Putaway quantity exceeds the batch's unlocated stock")
    balance = _balance(db, batch.id, location.id)
    balance.quantity += task.quantity
    carton_stock = (
        db.scalar(select(CartonStockBalance).where(
            CartonStockBalance.carton_id == task.carton_id,
            CartonStockBalance.batch_id == batch.id,
        ))
        if task.carton_id
        else None
    )
    if carton_stock is not None:
        if carton_stock.location_id not in {None, location.id}:
            raise HTTPException(409, "Current carton stock is assigned to a different location")
        carton_stock.location_id = location.id
    task.destination_location_id = location.id
    task.status = "COMPLETED"
    task.confirmed_by = request.state.user.username
    task.override_reason = payload.override_reason.strip()
    task.completed_at = utcnow()
    db.add(LocationMovement(
        batch_id=batch.id,
        to_location_id=location.id,
        quantity=task.quantity,
        movement_type="PUTAWAY",
        reference=f"GRN-{task.document_id}",
        reason=task.override_reason or "Confirmed alphabetical putaway",
        created_by=request.state.user.username,
    ))
    if not batch.location:
        batch.location = location.code
    db.flush()
    if task.carton_id:
        carton = db.get(GrnCarton, task.carton_id)
        remaining = db.scalar(select(func.count(PutawayTask.id)).where(
            PutawayTask.carton_id == task.carton_id, PutawayTask.status == "PENDING")) or 0
        if carton and not remaining:
            db.add(CartonLocationMovement(carton_id=carton.id, from_location_id=carton.location_id,
                to_location_id=location.id, reason="Confirmed physical carton putaway", created_by=request.state.user.username))
            carton.location_id = location.id
            carton.status = "STORED"
    db.flush()
    return {"id": task.id, "status": task.status, "location": location_dict(db, location)}


@router.post("/storage/putaway/{task_id}/confirm")
def confirm_putaway(task_id: int, payload: PutawayConfirmation, request: Request, db: Session = Depends(get_db)):
    result = _confirm_putaway(task_id, payload, request, db)
    db.commit()
    return result


@router.post("/storage/move")
def move_stock(payload: StockMove, request: Request, db: Session = Depends(get_db)):
    batch = db.get(Batch, payload.batch_id)
    if batch is None:
        raise HTTPException(404, "Batch not found")
    source = _eligible_location(db, payload.from_location_id)
    destination = _eligible_location(db, payload.to_location_id)
    if source.warehouse_id != destination.warehouse_id:
        raise HTTPException(422, "A stock movement cannot cross warehouses")
    product = db.get(Product, batch.product_id)
    _check_section_override(
        db, request, destination, product_storage_letter(product), payload.reason,
    )
    source_balance = _legacy_source_balance(db, batch, source)
    reserved = db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
        StockReservation.batch_id == batch.id,
        StockReservation.location_id == source.id,
        StockReservation.status == "RESERVED",
    )) or 0
    if source_balance.quantity - reserved < payload.quantity:
        raise HTTPException(409, "Movement would consume stock reserved or picked for a sales order")
    mapped_carton_quantity = db.scalar(select(func.coalesce(func.sum(CartonStockBalance.quantity), 0)).where(
        CartonStockBalance.batch_id == batch.id,
        CartonStockBalance.location_id == source.id,
    )) or 0
    if source_balance.quantity - mapped_carton_quantity < payload.quantity:
        raise HTTPException(409, "Movement would split mapped carton stock; use a carton-aware relocation")
    source_balance.quantity -= payload.quantity
    destination_balance = _balance(db, batch.id, destination.id)
    destination_balance.quantity += payload.quantity
    db.add(LocationMovement(
        batch_id=batch.id,
        from_location_id=source.id,
        to_location_id=destination.id,
        quantity=payload.quantity,
        movement_type="RELOCATION",
        reference=f"BATCH-{batch.id}",
        reason=payload.reason,
        created_by=request.state.user.username,
    ))
    db.commit()
    return {"batch_id": batch.id, "quantity": payload.quantity, "from": location_dict(db, source), "to": location_dict(db, destination)}


@router.get("/storage/movements")
def location_movements(db: Session = Depends(get_db)):
    movements = db.scalars(select(LocationMovement).order_by(LocationMovement.id.desc()).limit(500)).all()
    return [{
        "id": item.id,
        "batch_id": item.batch_id,
        "batch": db.get(Batch, item.batch_id).batch_number,
        "product": db.get(Product, db.get(Batch, item.batch_id).product_id).name,
        "from_location": location_dict(db, db.get(WarehouseLocation, item.from_location_id)) if item.from_location_id else None,
        "to_location": location_dict(db, db.get(WarehouseLocation, item.to_location_id)) if item.to_location_id else None,
        "quantity": item.quantity,
        "movement_type": item.movement_type,
        "reference": item.reference,
        "reason": item.reason,
        "created_by": item.created_by,
        "created_at": item.created_at.isoformat(),
    } for item in movements]


@router.post("/storage/cartons/{carton_id}/move")
def move_carton(
    carton_id: int,
    payload: CartonMove,
    request: Request,
    db: Session = Depends(get_db),
):
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    if carton.status != "STORED" or carton.location_id is None:
        raise HTTPException(409, "Only a stored carton can be relocated")
    contents = db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all()
    if not contents:
        raise HTTPException(409, "Carton contents must be recorded before relocation")

    source = db.get(WarehouseLocation, carton.location_id)
    destination = _eligible_location(db, payload.location_id)
    if source is None or source.warehouse_id != destination.warehouse_id:
        raise HTTPException(422, "A carton movement cannot cross warehouses")
    if source.id == destination.id:
        raise HTTPException(422, "Carton is already assigned to this location")

    storage_letters = set()
    for item in contents:
        line = db.get(GrnLineItem, item.grn_line_id)
        if line is None:
            raise HTTPException(409, "Carton contents refer to a missing receipt line")
        product = db.get(Product, line.product_id)
        storage_letters.add(product_storage_letter(product))
    mixed = len(storage_letters) > 1 or None in storage_letters
    if mixed and destination.level != "MIXED":
        raise HTTPException(422, "A mixed-product carton must be moved to a designated MIXED location")
    if not mixed and destination.level == "MIXED":
        raise HTTPException(422, "Use a medicine section location for a single-section carton")

    stock_rows = db.scalars(select(CartonStockBalance).where(
        CartonStockBalance.carton_id == carton.id,
        CartonStockBalance.quantity > 0,
    )).all()
    if not stock_rows:
        raise HTTPException(409, "Carton has no remaining stock to relocate")

    reason = payload.reason.strip()
    for stock in stock_rows:
        if stock.location_id != source.id:
            raise HTTPException(409, "Carton stock and carton location are inconsistent")
        batch = db.get(Batch, stock.batch_id)
        if batch is None:
            raise HTTPException(409, "Carton stock refers to a missing batch")
        product = db.get(Product, batch.product_id)
        if not mixed:
            _check_section_override(db, request, destination, product_storage_letter(product), reason)
        reserved = db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
            StockReservation.batch_id == batch.id,
            StockReservation.location_id == source.id,
            StockReservation.status == "RESERVED",
        )) or 0
        source_balance = _balance(db, batch.id, source.id)
        if source_balance.quantity - reserved < stock.quantity:
            raise HTTPException(409, "Carton relocation would consume stock reserved or picked for a sales order")

    for stock in stock_rows:
        batch = db.get(Batch, stock.batch_id)
        source_balance = _balance(db, batch.id, source.id)
        destination_balance = _balance(db, batch.id, destination.id)
        source_balance.quantity -= stock.quantity
        destination_balance.quantity += stock.quantity
        stock.location_id = destination.id
        db.add(LocationMovement(
            batch_id=batch.id,
            from_location_id=source.id,
            to_location_id=destination.id,
            quantity=stock.quantity,
            movement_type="CARTON_RELOCATION",
            reference=f"CARTON-{carton.carton_code}",
            reason=reason,
            created_by=request.state.user.username,
        ))

    db.add(CartonLocationMovement(
        carton_id=carton.id,
        from_location_id=source.id,
        to_location_id=destination.id,
        reason=reason,
        created_by=request.state.user.username,
    ))
    carton.location_id = destination.id
    db.commit()
    return {
        "carton_id": carton.id,
        "carton_code": carton.carton_code,
        "location": location_dict(db, destination),
        "moved_items": len(stock_rows),
    }


@router.put("/storage/cartons/{carton_id}/contents")
def set_carton_contents(
    carton_id: int,
    payload: CartonContentsInput,
    db: Session = Depends(get_db),
):
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    document = lock_receiving(db, carton.document_id)
    if document.carton_mode == "LINE":
        raise HTTPException(409, "Use carton quantity verification to change this line-mapped carton")
    line_ids = set()
    clean_items = []
    for raw_item in payload.items:
        try:
            line_id = raw_item["grn_line_id"]
            quantity = raw_item["quantity"]
            if type(line_id) is not int or type(quantity) is not int:
                raise ValueError("Whole integer quantities and line IDs are required")
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "Each carton item needs a GRN line ID and positive quantity")
        if line_id in line_ids or quantity <= 0:
            raise HTTPException(422, "Carton items must be unique and have positive quantities")
        line_ids.add(line_id)
        line = db.scalar(select(GrnLineItem).where(
            GrnLineItem.id == line_id,
            GrnLineItem.document_id == carton.document_id,
        ))
        if line is None:
            raise HTTPException(422, "A carton item does not belong to this GRN")
        assigned_elsewhere = db.scalar(select(func.coalesce(func.sum(GrnCartonItem.quantity), 0)).join(
            GrnCarton, GrnCarton.id == GrnCartonItem.carton_id,
        ).where(
            GrnCartonItem.grn_line_id == line_id,
            GrnCarton.id != carton.id,
        )) or 0
        if assigned_elsewhere + quantity > (line.verified_quantity if line.verified_quantity is not None else line.expected_quantity):
            raise HTTPException(409, "Carton contents exceed the actual verified line quantity")
        clean_items.append((line_id, quantity))
    db.query(GrnCartonItem).filter(GrnCartonItem.carton_id == carton.id).delete()
    for line_id, quantity in clean_items:
        db.add(GrnCartonItem(carton_id=carton.id, grn_line_id=line_id, quantity=quantity))
    letters = {
        product_storage_letter(db.get(Product, db.get(GrnLineItem, line_id).product_id))
        for line_id, _ in clean_items
    }
    carton.mixed = len(letters) > 1 or None in letters
    if carton.mixed:
        carton.location_id = None
    db.commit()
    return {"carton_id": carton.id, "mixed": carton.mixed, "items": len(clean_items)}


@router.post("/storage/cartons/{carton_id}/location")
def assign_carton_location(
    carton_id: int,
    payload: CartonLocationInput,
    request: Request,
    db: Session = Depends(get_db),
):
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    location = _eligible_location(db, payload.location_id)
    contents = db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all()
    if not contents:
        raise HTTPException(409, "Assign and verify carton contents before choosing a storage location")
    letters = set()
    for item in contents:
        line = db.get(GrnLineItem, item.grn_line_id)
        product = db.get(Product, line.product_id)
        letters.add(product_storage_letter(product))
    mixed = len(letters) > 1 or None in letters
    if mixed and location.level != "MIXED":
        raise HTTPException(422, "A mixed-product carton must be assigned to a designated MIXED location")
    if not mixed and location.level == "MIXED":
        raise HTTPException(422, "Use a medicine section location for a single-section carton")
    expected = next(iter(letters)) if letters else None
    if not mixed:
        _check_section_override(db, request, location, expected, payload.override_reason)
    document = db.get(Document, carton.document_id)
    if document and document.carton_mode == "LINE" and document.status != "POSTED":
        raise HTTPException(409, "Complete the receipt before confirming physical putaway")
    pending_tasks = db.scalars(select(PutawayTask).where(
        PutawayTask.carton_id == carton.id, PutawayTask.status == "PENDING")).all()
    if document and document.status == "POSTED" and pending_tasks:
        for task in pending_tasks:
            _confirm_putaway(task.id, PutawayConfirmation(location_id=location.id,
                override_reason=payload.override_reason), request, db)
        db.commit()
        return {"carton_id": carton.id, "mixed": carton.mixed, "location": location_dict(db, location), "status": "STORED"}
    if document and document.status == "POSTED" and carton.status == "STORED" and carton.location_id != location.id:
        raise HTTPException(409, "Use stock movement for an already stored carton; changing its label cannot move inventory")
    if carton.location_id != location.id:
        db.add(CartonLocationMovement(
            carton_id=carton.id,
            from_location_id=carton.location_id,
            to_location_id=location.id,
            reason=payload.override_reason.strip() or ("Mixed carton assigned to designated storage" if mixed else "Alphabetical carton putaway"),
            created_by=request.state.user.username,
        ))
    carton.mixed = mixed
    carton.location_id = location.id
    db.commit()
    return {"carton_id": carton.id, "mixed": carton.mixed, "location": location_dict(db, location)}


@router.get("/storage/cartons/{carton_id}/movements")
def carton_location_history(carton_id: int, db: Session = Depends(get_db)):
    if db.get(GrnCarton, carton_id) is None:
        raise HTTPException(404, "Carton not found")
    movements = db.scalars(select(CartonLocationMovement).where(
        CartonLocationMovement.carton_id == carton_id,
    ).order_by(CartonLocationMovement.id.desc())).all()
    return [{
        "id": item.id,
        "from_location": location_dict(db, db.get(WarehouseLocation, item.from_location_id)) if item.from_location_id else None,
        "to_location": location_dict(db, db.get(WarehouseLocation, item.to_location_id)),
        "reason": item.reason,
        "created_by": item.created_by,
        "created_at": item.created_at.isoformat(),
    } for item in movements]


@router.get("/storage/cartons/{carton_id}")
def get_carton(carton_id: int, db: Session = Depends(get_db)):
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    items = []
    for row in db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id == carton.id)).all():
        line = db.get(GrnLineItem, row.grn_line_id)
        product = db.get(Product, line.product_id)
        batch = db.get(Batch, line.batch_id)
        items.append({
            "product": product.name,
            "product_code": product.code,
            "batch": batch.batch_number,
            "expiry_date": batch.expiry_date.isoformat(),
            "quantity": row.quantity,
            "section": product_storage_letter(product),
        })
    document = db.get(Document, carton.document_id)
    location = db.get(WarehouseLocation, carton.location_id) if carton.location_id else None
    return {
        **carton_dict(db, carton),
        "id": carton.id,
        "carton_code": carton.carton_code,
        "grn_number": f"GRN-{carton.document_id:05d}",
        "grn_status": document.status if document else "",
        "label_available": carton_printable(db, carton),
        "grn_id": carton.document_id,
        "invoice_number": document.invoice_number if document else "",
        "status": carton.status,
        "mixed": carton.mixed,
        "location": location_dict(db, location) if location else None,
        "items": items,
    }


@router.get("/storage/cartons")
def list_cartons(db: Session = Depends(get_db)):
    cartons = db.scalars(select(GrnCarton).order_by(GrnCarton.id.desc())).all()
    return [get_carton(carton.id, db) for carton in cartons]


@router.get("/storage/cartons/{carton_id}/qr")
def carton_qr(carton_id: int, db: Session = Depends(get_db)):
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    from app.api.v1.labels import _carton_label
    label = _carton_label(db, carton_id)
    image = qrcode.make(label["qr_payload"])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return StreamingResponse(buffer, media_type="image/png")
