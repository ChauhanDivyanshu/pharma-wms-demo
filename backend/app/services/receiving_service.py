"""Carton verification and stable identities; all writes join the caller transaction."""
import json
import secrets
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from app.models import (Batch, Document, GrnCarton, GrnCartonItem, GrnLineItem,
                        Product, ReceivingAudit, ReceivingVariance)
from app.models.entities import utcnow
from app.services.storage_service import product_storage_letter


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


def carton_payload(carton: GrnCarton) -> str:
    # Persisted numeric identity + unchanged carton reference. Reprints are stable.
    return f"WMS:CARTON:{carton.id}"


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
        "qr_payload": carton_payload(carton), "items": items,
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
