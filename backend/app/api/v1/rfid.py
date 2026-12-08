import io
import json
import re
import qrcode
from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import Batch, InventoryLocationBalance, Product, RfidTag, WarehouseLocation
from app.services.rfid_service import make_epc
from app.services.storage_service import location_dict
from fastapi import APIRouter

router = APIRouter()

@router.post("/api/v1/rfid/tags", status_code=201)
def create_tag(payload: dict, db: Session = Depends(get_db)):
    product = db.get(Product, int(payload.get("product_id", 0)))
    batch = db.get(Batch, int(payload.get("batch_id", 0)))
    if not product or not batch or batch.product_id != product.id:
        raise HTTPException(422, "Select a valid product and its batch")
    epc = str(payload.get("epc") or make_epc()).strip().upper()
    if not re.fullmatch(r"[0-9A-F]{24}", epc):
        raise HTTPException(422, "Use a 96-bit EPC: exactly 24 hexadecimal characters")
    if db.scalar(select(RfidTag).where(RfidTag.epc == epc)):
        raise HTTPException(409, "EPC already exists")
    carton = str(payload.get("carton_code", ""))
    tag = RfidTag(epc=epc, product_id=product.id, batch_id=batch.id, carton_code=carton, qr_payload=epc)
    db.add(tag)
    db.commit()
    db.refresh(tag)
    return {"id": tag.id, "epc": tag.epc, "product": product.name, "batch": batch.batch_number, "carton_code": carton, "status": tag.status, "simulation": True}


@router.get("/api/v1/rfid/tags")
def list_tags(db: Session = Depends(get_db)):
    return [{"id": tag.id, "epc": tag.epc, "product": db.get(Product, tag.product_id).name, "batch": db.get(Batch, tag.batch_id).batch_number, "carton_code": tag.carton_code, "status": tag.status, "simulation": True} for tag in db.scalars(select(RfidTag).order_by(RfidTag.id.desc())).all()]


@router.get("/api/v1/rfid/tags/{tag_id}/qr")
def tag_qr(tag_id: int, db: Session = Depends(get_db)):
    tag = db.get(RfidTag, tag_id)
    if tag is None:
        raise HTTPException(404, "Tag not found")
    image = qrcode.make(tag.epc)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    stream.seek(0)
    return StreamingResponse(stream, media_type="image/png")


@router.post("/api/v1/rfid/scans/simulate")
def simulate_scan(payload: dict, db: Session = Depends(get_db)):
    value = str(payload.get("epc", "")).strip()
    if value.startswith("{"):
        try:
            value = str(json.loads(value).get("epc", ""))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(422, "Invalid legacy QR payload")
    tag = db.scalar(select(RfidTag).where(RfidTag.epc == value.upper()))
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
