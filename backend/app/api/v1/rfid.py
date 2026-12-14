import io
import json

import qrcode
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models import (Batch, CartonStockBalance, GrnCarton,
                        InventoryLocationBalance, LocationMovement,
                        Product, RfidTag, StockReservation, WarehouseLocation)
from app.services.rfid_service import make_epc
from app.services.storage_service import (location_dict, location_path,
    product_storage_letter, section_for_location)

router = APIRouter()


def _tag_dict(db: Session, tag: RfidTag) -> dict:
    product, batch = db.get(Product, tag.product_id), db.get(Batch, tag.batch_id)
    location = db.get(WarehouseLocation, tag.location_id) if tag.location_id else None
    details = location_dict(db, location) if location else None
    return {
        "id": tag.id, "epc": tag.epc, "product": product.name,
        "product_code": product.code, "batch": batch.batch_number,
        "expiry_date": batch.expiry_date.isoformat(), "carton_code": tag.carton_code,
        "tag_type": tag.tag_type, "quantity": tag.quantity,
        "location": " / ".join(details["display_path"]) if details else "",
        "location_code": location.code if location else "",
        "status": tag.status, "simulation": True,
    }


@router.get("/api/v1/rfid/loose-locations")
def loose_item_locations(db: Session = Depends(get_db)):
    result = []
    for location in db.scalars(select(WarehouseLocation).where(
        WarehouseLocation.active.is_(True), WarehouseLocation.level == "LOCATION",
    ).order_by(WarehouseLocation.code)).all():
        path = location_path(db, location)
        if path and path[0].code.endswith("-GF") and not db.scalar(select(WarehouseLocation.id).where(
            WarehouseLocation.parent_id == location.id, WarehouseLocation.active.is_(True))):
            result.append(location_dict(db, location))
    return result


@router.get("/api/v1/rfid/source-cartons")
def source_cartons(db: Session = Depends(get_db)):
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.status == "STORED").order_by(GrnCarton.id.desc())).all()
    result = []
    for carton in cartons:
        if not carton.location_id:
            continue
        path = location_path(db, db.get(WarehouseLocation, carton.location_id))
        if not path or not path[0].code.endswith("-BSMT"):
            continue
        items = []
        rows = db.scalars(select(CartonStockBalance).where(
            CartonStockBalance.carton_id == carton.id, CartonStockBalance.quantity > 0,
        )).all()
        for stock in rows:
            batch = db.get(Batch, stock.batch_id)
            product = db.get(Product, batch.product_id) if batch else None
            if not batch or not product:
                continue
            reserved = db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                StockReservation.carton_id == carton.id,
                StockReservation.batch_id == batch.id,
                StockReservation.status.in_(("RESERVED", "PARTIALLY_PICKED")),
            )) or 0
            items.append({"product_id": product.id, "product": product.name, "product_code": product.code,
                          "batch_id": batch.id, "batch": batch.batch_number,
                          "expiry_date": batch.expiry_date.isoformat(),
            "available_quantity": max(stock.quantity - int(reserved), 0),
            "storage_letter": product_storage_letter(product)})
        if items:
            result.append({"id": carton.id, "carton_code": carton.carton_code,
                           "location": location_dict(db, db.get(WarehouseLocation, carton.location_id)), "items": items})
    return result


@router.post("/api/v1/rfid/tags/bulk", status_code=201)
def create_bulk_tags(payload: dict, db: Session = Depends(get_db)):
    try:
        carton_id = int(payload.get("carton_id", 0))
        product_id = int(payload.get("product_id", 0))
        batch_id = int(payload.get("batch_id", 0))
        quantity = int(payload.get("quantity", 0))
    except (ValueError, TypeError):
        raise HTTPException(422, "Choose a carton, product, batch and valid loose-item quantity")
    carton = db.scalar(select(GrnCarton).where(GrnCarton.id == carton_id).with_for_update())
    product, batch = db.get(Product, product_id), db.get(Batch, batch_id)
    if not carton or carton.status != "STORED" or not carton.location_id:
        raise HTTPException(409, "Choose a stored Basement carton with available stock")
    if not product or not batch or batch.product_id != product.id:
        raise HTTPException(422, "Select a valid product and its batch")
    letter = product_storage_letter(product)
    location = None
    for candidate in db.scalars(select(WarehouseLocation).where(
        WarehouseLocation.active.is_(True), WarehouseLocation.level == "SECTION",
    )).all():
        candidate_path = location_path(db, candidate)
        if section_for_location(db, candidate) == letter and candidate_path and candidate_path[0].code.endswith("-GF"):
            location = candidate
            break
    if not letter or location is None or section_for_location(db, location) != letter:
        raise HTTPException(409, f"Ground Floor Section {letter or 'A-Z'} is not configured. Ask a manager to configure it before creating labels.")
    stock = db.scalar(select(CartonStockBalance).where(
        CartonStockBalance.carton_id == carton.id, CartonStockBalance.batch_id == batch.id,
    ).with_for_update())
    source_balance = db.scalar(select(InventoryLocationBalance).where(
        InventoryLocationBalance.batch_id == batch.id,
        InventoryLocationBalance.location_id == carton.location_id,
    ).with_for_update())
    if stock is None or stock.location_id != carton.location_id or source_balance is None:
        raise HTTPException(409, "This carton has no reconciled stock balance for that batch")
    reserved = db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
        StockReservation.carton_id == carton.id, StockReservation.batch_id == batch.id,
        StockReservation.status.in_(("RESERVED", "PARTIALLY_PICKED")),
    )) or 0
    available = min(stock.quantity - int(reserved), source_balance.quantity)
    if quantity <= 0 or quantity > available:
        raise HTTPException(409, f"Only {max(available, 0)} units are available in carton {carton.carton_code}")
    tags = []
    for _ in range(quantity):
        epc = make_epc()
        while db.scalar(select(RfidTag.id).where(RfidTag.epc == epc)):
            epc = make_epc()
        qr_payload = json.dumps({"type":"ITEM", "epc":epc, "product":product.name,
            "code":product.code, "batch":batch.batch_number, "qty":1,
            "expiry":batch.expiry_date.isoformat(), "location":location.code,
            "carton":carton.carton_code}, ensure_ascii=True, separators=(",", ":"))
        tag = RfidTag(epc=epc, product_id=product.id, batch_id=batch.id,
            carton_code=carton.carton_code, tag_type="LOOSE_ITEM", quantity=1,
            location_id=location.id, source_carton_id=carton.id, qr_payload=qr_payload)
        db.add(tag); tags.append(tag)
    stock.quantity -= quantity
    source_balance.quantity -= quantity
    destination_balance = db.scalar(select(InventoryLocationBalance).where(
        InventoryLocationBalance.batch_id == batch.id, InventoryLocationBalance.location_id == location.id,
    ).with_for_update())
    if destination_balance is None:
        destination_balance = InventoryLocationBalance(batch_id=batch.id, location_id=location.id, quantity=0)
        db.add(destination_balance)
    destination_balance.quantity += quantity
    db.add(LocationMovement(batch_id=batch.id, from_location_id=carton.location_id,
        to_location_id=location.id, quantity=quantity, movement_type="LOOSE_ITEM_PUTAWAY",
        reference=f"CARTON-{carton.id}-BULK-{tags[0].epc}",
        reason=f"Opened carton {carton.carton_code}; tagged {quantity} loose units",
        created_by="rfid-station"))
    db.flush()
    db.commit()
    return {"tags": [_tag_dict(db, tag) for tag in tags], "carton_code": carton.carton_code,
            "quantity": quantity, "available_after": stock.quantity,
            "section_letter": letter, "floor_code": location_path(db, location)[0].code}


@router.post("/api/v1/rfid/tags", status_code=201)
def create_tag(payload: dict, db: Session = Depends(get_db)):
    # Older clients must also provide a carton; loose stock stays traceable.
    return create_bulk_tags(payload, db)


@router.get("/api/v1/rfid/tags")
def list_tags(db: Session = Depends(get_db)):
    return [_tag_dict(db, tag) for tag in db.scalars(select(RfidTag).order_by(RfidTag.id.desc())).all()]


@router.get("/api/v1/rfid/tags/{tag_id}/qr")
def tag_qr(tag_id: int, db: Session = Depends(get_db)):
    tag = db.get(RfidTag, tag_id)
    if tag is None:
        raise HTTPException(404, "Tag not found")
    image = qrcode.make(tag.qr_payload or tag.epc)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    stream.seek(0)
    return StreamingResponse(stream, media_type="image/png")


@router.post("/api/v1/rfid/scans/simulate")
def simulate_scan(payload: dict, db: Session = Depends(get_db)):
    value = str(payload.get("epc", "")).strip()
    scanned_payload = {}
    if value.startswith("{"):
        try:
            scanned_payload = json.loads(value)
            value = str(scanned_payload.get("epc", ""))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, "Invalid QR payload")
    tag = db.scalar(select(RfidTag).where(RfidTag.epc == value.upper()))
    if tag is None:
        return {"result": "UNKNOWN_TAG", "simulation": True}
    result = _tag_dict(db, tag)
    return {"result": "TAG_FOUND", "simulation": True, **result,
            "location": result["location"] or "Not put away",
            "qr_data": scanned_payload or json.loads(tag.qr_payload or "{}") if (scanned_payload or tag.qr_payload.startswith("{")) else {"epc": tag.epc}}
