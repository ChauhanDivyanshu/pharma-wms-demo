"""Printer-neutral persisted identity data for local roll-printer jobs."""
import hashlib
import json
import re
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import Batch, Document, GrnCarton, GrnCartonItem, GrnLineItem, Product, RfidTag
from app.models.entities import LabelPrintEvent
from app.services.receiving_service import carton_dict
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
        "carton_code": carton.carton_code, "qr_payload": data["qr_payload"],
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
            "qr_payload": tag.qr_payload or tag.epc,
            "carton_code": f"ITEM-{tag.id:06d}" if tag.tag_type == "LOOSE_ITEM" else (tag.carton_code or f"ITEM-{tag.id:06d}"),
            "source_carton_code": tag.carton_code if tag.tag_type == "LOOSE_ITEM" else None,
            "product_name": product.name, "product_code": product.code,
            "batch_number": batch.batch_number, "expiry_date": batch.expiry_date.isoformat(),
            "quantity": tag.quantity or None, "actual_quantity": tag.quantity or None, "unit": product.unit,
            "storage_section": product_storage_letter(product),
            "company": "CARE FORMULATION LABS PVT. LTD."})


class PrintEventInput(BaseModel):
    job_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")
    status: Literal["SUBMITTED", "DEVICE_CONFIRMED", "FAILED", "UNKNOWN"]
    detail: str = Field(default="", max_length=1000)
    expected_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    rfid_encoding_requested: bool | None = None
    reprint_requested: bool | None = None


class PrinterAuthorizationInput(BaseModel):
    request_id: str = Field(min_length=10, max_length=100, pattern=r"^[A-Za-z0-9-]+$")
    job: dict[str, object]
    roll_type: Literal["RFID", "PLAIN"]
    reprint_requested: bool = False


@router.post("/printer/authorize")
def authorize_printer_request(payload: PrinterAuthorizationInput, request: Request, db: Session = Depends(get_db)):
    job = payload.job
    job_id = job.get("id")
    match = re.fullmatch(r"(carton|tag)-(\d{1,12})", job_id) if isinstance(job_id, str) else None
    if match is None:
        raise HTTPException(422, "Printer authorization requires a persisted carton or tag identity")

    kind, raw_id = match.groups()
    record_id = int(raw_id)
    if kind == "carton":
        if "grn.print_qr" not in request.state.permissions:
            raise HTTPException(403, "Carton QR print permission is required")
        label = _carton_label(db, record_id)
        event = db.scalar(select(LabelPrintEvent).where(
            LabelPrintEvent.job_id == f"{payload.request_id}:{job_id}",
            LabelPrintEvent.carton_id == record_id,
        ))
    else:
        if "rfid.print" not in request.state.permissions:
            raise HTTPException(403, "RFID label print permission is required")
        label = tag_label(record_id, db)
        event = db.scalar(select(LabelPrintEvent).where(
            LabelPrintEvent.job_id == f"{payload.request_id}:{job_id}",
            LabelPrintEvent.rfid_tag_id == record_id,
        ))

    permissions = request.state.permissions
    if payload.roll_type == "RFID" and "rfid.encode" not in permissions:
        raise HTTPException(403, "RFID encoding permission is required for this print job")
    if payload.reprint_requested and "rfid.reprint" not in permissions:
        raise HTTPException(403, "Reprint permission is required for this print job")

    if event is None or event.operator != request.state.user.username:
        raise HTTPException(409, "Submit this print attempt through the authorized WMS workflow first")
    if event.status != "SUBMITTED":
        raise HTTPException(409, "This print authorization is no longer pending")
    if (
        event.rfid_encoding_requested != (payload.roll_type == "RFID")
        or event.reprint_requested != payload.reprint_requested
    ):
        raise HTTPException(409, "Print operation differs from its submitted authorization")

    expected_job = {
        "id": label["id"],
        "labelVersion": label["label_version"],
        "qrData": label["qr_payload"],
        "epc": label.get("epc") or None,
        "productName": label.get("product_name") or label.get("product") or label.get("carton_code") or "Carton",
        "batchNumber": label.get("batch_number") or label.get("batch"),
        "expiryDate": label.get("expiry_date"),
        "quantity": label.get("actual_quantity") if label.get("actual_quantity") is not None else label.get("quantity"),
        "unit": label.get("unit") or "units",
        "cartonCode": label.get("carton_code"),
        "grnNumber": label.get("grn_number") or (
            f"GRN-{int(label['grn_id']):05d}" if label.get("grn_id") else None
        ),
        "section": label.get("storage_section") or label.get("section"),
    }
    expected_job = {key: value for key, value in expected_job.items() if value is not None}
    submitted_job = {key: value for key, value in job.items() if value is not None}
    if expected_job != submitted_job:
        raise HTTPException(409, "Label data differs from the current persisted WMS record")

    return {
        "authorized": True,
        "request_id": payload.request_id,
        "job_id": job_id,
        "operation": "rfid_encode_and_print" if payload.roll_type == "RFID" else "qr_print",
        "label_version": label["label_version"],
    }


def _record_event(db: Session, payload: PrintEventInput, operator: str,
                  carton_id: int | None = None, tag_id: int | None = None):
    event = db.scalar(select(LabelPrintEvent).where(LabelPrintEvent.job_id == payload.job_id))
    if event and (event.carton_id != carton_id or event.rfid_tag_id != tag_id):
        raise HTTPException(409, "Print job ID already belongs to another label")
    if event and payload.rfid_encoding_requested is not None and (
        event.rfid_encoding_requested != payload.rfid_encoding_requested
    ):
        raise HTTPException(409, "Print job RFID encoding intent cannot be changed")
    if event and payload.reprint_requested is not None and event.reprint_requested != payload.reprint_requested:
        raise HTTPException(409, "Print job reprint authorization cannot be changed")
    if event is None:
        event = LabelPrintEvent(job_id=payload.job_id, carton_id=carton_id, rfid_tag_id=tag_id,
                                operator=operator, status=payload.status,
                                rfid_encoding_requested=bool(payload.rfid_encoding_requested),
                                reprint_requested=bool(payload.reprint_requested))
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
    permissions = request.state.permissions
    if payload.rfid_encoding_requested and "rfid.encode" not in permissions:
        raise HTTPException(403, "RFID encoding permission is required for this print job")
    if payload.reprint_requested and "rfid.reprint" not in permissions:
        raise HTTPException(403, "Reprint permission is required for this print job")
    if payload.status == "SUBMITTED":
        label = _carton_label(db, carton_id)
        if payload.expected_version != label["label_version"]:
            raise HTTPException(409, "Label details changed or were not versioned. Refresh the carton label before printing.")
    elif db.get(GrnCarton, carton_id) is None:
        raise HTTPException(404, "Carton not found")
    return _record_event(db, payload, request.state.user.username, carton_id=carton_id)


@router.post("/rfid/tags/{tag_id}/print-events")
def tag_print_event(tag_id: int, payload: PrintEventInput, request: Request, db: Session = Depends(get_db)):
    permissions = request.state.permissions
    if payload.rfid_encoding_requested and "rfid.encode" not in permissions:
        raise HTTPException(403, "RFID encoding permission is required for this print job")
    if payload.reprint_requested and "rfid.reprint" not in permissions:
        raise HTTPException(403, "Reprint permission is required for this print job")
    label = tag_label(tag_id, db)
    if payload.status == "SUBMITTED" and payload.expected_version != label["label_version"]:
        raise HTTPException(409, "Label details changed or were not versioned. Refresh the RFID label before printing.")
    return _record_event(db, payload, request.state.user.username, tag_id=tag_id)
