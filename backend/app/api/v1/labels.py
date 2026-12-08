"""Printer-neutral persisted identity data for local roll-printer jobs."""
import hashlib
import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import Batch, Document, GrnCarton, GrnCartonItem, GrnLineItem, Product, RfidTag
from app.models.entities import LabelPrintEvent
from app.services.receiving_service import carton_dict, carton_payload
from app.services.storage_service import product_storage_letter

router = APIRouter(prefix="/api/v1", tags=["roll printer labels"])


def _versioned(data: dict) -> dict:
    # Hash the rendered data, not the wall-clock timestamp of this GET request.
    content = {key: value for key, value in data.items() if key not in {"verified_at", "label_version"}}
    data["label_version"] = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return data


def _carton_label(db: Session, carton_id: int) -> dict:
    carton = db.get(GrnCarton, carton_id)
    if carton is None:
        raise HTTPException(404, "Carton not found")
    document = db.get(Document, carton.document_id)
    data = carton_dict(db, carton)
    items = data["items"]
    printable = data["printable"]
    if not printable:
        raise HTTPException(409, "Verify this received carton's actual contents before printing; missing or empty cartons have no physical label")
    if not items or sum(item["quantity"] for item in items) <= 0:
        raise HTTPException(409, "This carton has no received stock to label")
    first = items[0]
    quantity = sum(item["quantity"] for item in items)
    return _versioned({
        "id": f"carton-{carton.id}", "carton_id": carton.id, "grn_id": document.id,
        "grn_number": f"GRN-{document.id:05d}", "invoice_number": document.invoice_number,
        "carton_code": carton.carton_code, "qr_payload": carton_payload(carton),
        # Deterministic reserved prefix for old cartons without a stored EPC;
        # newly-created carton EPCs are random persisted 96-bit values.
        "epc": carton.epc or f"CFE00000{carton.id:016X}",
        "product_name": first["product"] if len(items) == 1 else "Mixed carton",
        "product_code": first["product_code"] if len(items) == 1 else "",
        "batch_number": first["batch"] if len(items) == 1 else "MULTIPLE",
        "expiry_date": first["expiry_date"] if len(items) == 1 else min(i["expiry_date"] for i in items),
        "actual_quantity": quantity, "quantity": quantity,
        "unit": first["unit"] if len({i["unit"] for i in items}) == 1 else "mixed units",
        "storage_section": first["section"] if len({i["section"] for i in items}) == 1 else "MIXED",
        "verified_at": data["verified_at"], "items": items,
        "company": "CARE FORMULATION LABS PVT. LTD.",
    })


@router.get("/storage/cartons/{carton_id}/label")
def carton_label(carton_id: int, db: Session = Depends(get_db)):
    return _carton_label(db, carton_id)


@router.get("/rfid/tags/{tag_id}/label")
def tag_label(tag_id: int, db: Session = Depends(get_db)):
    tag = db.get(RfidTag, tag_id)
    if tag is None:
        raise HTTPException(404, "RFID tag not found")
    product, batch = db.get(Product, tag.product_id), db.get(Batch, tag.batch_id)
    return _versioned({"id": f"tag-{tag.id}", "tag_id": tag.id, "epc": tag.epc,
            "qr_payload": tag.epc, "carton_code": tag.carton_code,
            "product_name": product.name, "product_code": product.code,
            "batch_number": batch.batch_number, "expiry_date": batch.expiry_date.isoformat(),
            "quantity": None, "actual_quantity": None, "unit": product.unit,
            "storage_section": product_storage_letter(product),
            "company": "CARE FORMULATION LABS PVT. LTD."})


class PrintEventInput(BaseModel):
    job_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")
    status: Literal["SUBMITTED", "DEVICE_CONFIRMED", "FAILED", "UNKNOWN"]
    detail: str = Field(default="", max_length=1000)
    expected_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def _record_event(db: Session, payload: PrintEventInput, operator: str,
                  carton_id: int | None = None, tag_id: int | None = None):
    event = db.scalar(select(LabelPrintEvent).where(LabelPrintEvent.job_id == payload.job_id))
    if event and (event.carton_id != carton_id or event.rfid_tag_id != tag_id):
        raise HTTPException(409, "Print job ID already belongs to another label")
    if event is None:
        event = LabelPrintEvent(job_id=payload.job_id, carton_id=carton_id, rfid_tag_id=tag_id,
                                operator=operator, status=payload.status)
        db.add(event)
    # This is explicitly client-reported service evidence, never a physical-label
    # or EPC readback certification made by the cloud backend.
    event.status = payload.status
    event.detail = payload.detail
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This print job was recorded concurrently; reload its history")
    return {"id": event.id, "job_id": event.job_id, "status": event.status,
            "evidence_source": "CLIENT_REPORTED_PRINTER_SERVICE"}


@router.post("/storage/cartons/{carton_id}/print-events")
def carton_print_event(carton_id: int, payload: PrintEventInput, request: Request, db: Session = Depends(get_db)):
    if payload.status == "SUBMITTED":
        label = _carton_label(db, carton_id)
        if payload.expected_version != label["label_version"]:
            raise HTTPException(409, "Label details changed or were not versioned. Refresh the carton label before printing.")
    elif db.get(GrnCarton, carton_id) is None:
        raise HTTPException(404, "Carton not found")
    return _record_event(db, payload, request.state.user.username, carton_id=carton_id)


@router.post("/rfid/tags/{tag_id}/print-events")
def tag_print_event(tag_id: int, payload: PrintEventInput, request: Request, db: Session = Depends(get_db)):
    label = tag_label(tag_id, db)
    if payload.status == "SUBMITTED" and payload.expected_version != label["label_version"]:
        raise HTTPException(409, "Label details changed or were not versioned. Refresh the RFID label before printing.")
    return _record_event(db, payload, request.state.user.username, tag_id=tag_id)
