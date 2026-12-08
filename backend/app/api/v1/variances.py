"""Receiving discrepancies, with explicit human resolution and immutable audit events."""
import csv
import io
import json
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import (Batch, Document, GrnCarton, GrnLineItem, Product,
                        ReceivingAudit, ReceivingVariance)
from app.models.entities import utcnow
from app.services.receiving_service import audit

router = APIRouter(prefix="/api/v1/variances", tags=["receiving variances"])


class ResolutionInput(BaseModel):
    status: Literal["OPEN", "UNDER_REVIEW", "RESOLVED"]
    remarks: str = Field(min_length=3, max_length=500)


def record_dict(db: Session, item: ReceivingVariance):
    doc = db.get(Document, item.document_id)
    line = db.get(GrnLineItem, item.grn_line_id)
    carton = db.get(GrnCarton, item.carton_id) if item.carton_id else None
    product, batch = db.get(Product, line.product_id), db.get(Batch, line.batch_id)
    return {"id": item.id, "grn_id": doc.id, "grn_number": f"GRN-{doc.id:05d}",
            "invoice_number": doc.invoice_number, "supplier": doc.party_name,
            "grn_line_id": line.id, "carton_id": item.carton_id,
            "carton_code": carton.carton_code if carton else "Manual line allocation",
            "product_id": product.id, "product": product.name, "product_code": product.code,
            "batch": batch.batch_number, "expiry_date": batch.expiry_date.isoformat(),
            "expected_quantity": item.expected_quantity, "actual_quantity": item.actual_quantity,
            "variance_quantity": item.variance_quantity,
            "shortage_quantity": max(0, -item.variance_quantity), "excess_quantity": max(0, item.variance_quantity),
            "variance_type": item.variance_type, "reason": item.reason, "status": item.status,
            "verified_by": item.verified_by, "detected_at": item.detected_at.isoformat(),
            "resolved_by": item.resolved_by, "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
            "resolution_remarks": item.resolution_remarks}


def filtered(q: str, kind: str | None, status: str | None, date_from: date | None, date_to: date | None):
    statement = select(ReceivingVariance).join(Document, ReceivingVariance.document_id == Document.id).join(
        GrnLineItem, ReceivingVariance.grn_line_id == GrnLineItem.id).join(
        Product, GrnLineItem.product_id == Product.id).join(Batch, GrnLineItem.batch_id == Batch.id).outerjoin(
        GrnCarton, ReceivingVariance.carton_id == GrnCarton.id)
    if q.strip():
        term = q.strip()
        pattern = f"%{term}%"
        parts = [Document.invoice_number.ilike(pattern), Document.party_name.ilike(pattern),
                 Product.name.ilike(pattern), Product.code.ilike(pattern), Batch.batch_number.ilike(pattern),
                 GrnCarton.carton_code.ilike(pattern)]
        grn_number = term.upper().removeprefix("GRN-")
        if grn_number.isdigit():
            parts.append(Document.id == int(grn_number))
        statement = statement.where(or_(*parts))
    if kind:
        statement = statement.where(ReceivingVariance.variance_type == kind)
    if status:
        statement = statement.where(ReceivingVariance.status == status)
    if date_from:
        statement = statement.where(ReceivingVariance.detected_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        statement = statement.where(ReceivingVariance.detected_at < datetime.combine(date_to+timedelta(days=1), time.min, tzinfo=timezone.utc))
    return statement


@router.get("")
def list_variances(q: str = "", type: Literal["SHORTAGE", "EXCESS"] | None = None,
                   status: Literal["OPEN", "UNDER_REVIEW", "RESOLVED"] | None = None,
                   date_from: date | None = None, date_to: date | None = None,
                   page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                   db: Session = Depends(get_db)):
    statement = filtered(q, type, status, date_from, date_to)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    items = db.scalars(statement.order_by(ReceivingVariance.id.desc()).offset((page-1)*page_size).limit(page_size)).all()
    return {"items": [record_dict(db, item) for item in items], "total": total, "page": page, "page_size": page_size}


@router.get("/summary")
def variance_summary(db: Session = Depends(get_db)):
    records = db.scalars(select(ReceivingVariance)).all()
    return {"total": len(records), "open": sum(i.status == "OPEN" for i in records),
            "under_review": sum(i.status == "UNDER_REVIEW" for i in records),
            "resolved": sum(i.status == "RESOLVED" for i in records),
            "shortage": sum(i.variance_quantity < 0 for i in records),
            "excess": sum(i.variance_quantity > 0 for i in records),
            "shortage_quantity": sum(max(0, -i.variance_quantity) for i in records),
            "excess_quantity": sum(max(0, i.variance_quantity) for i in records)}


@router.get("/export")
def export_variances(q: str = "", type: Literal["SHORTAGE", "EXCESS"] | None = None,
                     status: Literal["OPEN", "UNDER_REVIEW", "RESOLVED"] | None = None,
                     date_from: date | None = None, date_to: date | None = None,
                     db: Session = Depends(get_db)):
    statement = filtered(q, type, status, date_from, date_to).order_by(ReceivingVariance.id)
    out = io.StringIO()
    columns = ["grn_number", "invoice_number", "supplier", "carton_code", "product", "batch",
               "expected_quantity", "actual_quantity", "variance_quantity", "variance_type", "status", "reason", "verified_by"]
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for item in db.scalars(statement).yield_per(200):
        row = record_dict(db, item)
        for key, value in row.items():
            if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                row[key] = "'"+value
        writer.writerow(row)
    return Response("\ufeff"+out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="receiving-variances.csv"'})


@router.get("/{variance_id}")
def variance_detail(variance_id: int, db: Session = Depends(get_db)):
    item = db.get(ReceivingVariance, variance_id)
    if item is None:
        raise HTTPException(404, "Variance not found")
    events = db.scalars(select(ReceivingAudit).where(
        ReceivingAudit.document_id == item.document_id,
        ReceivingAudit.carton_id == item.carton_id,
    ).order_by(ReceivingAudit.id.desc())).all()
    return {**record_dict(db, item), "history": [{"id": e.id, "action": e.action,
        "operator": e.operator, "created_at": e.created_at.isoformat(),
        "before": json.loads(e.before_json), "after": json.loads(e.after_json)} for e in events]}


@router.patch("/{variance_id}")
def resolve_variance(variance_id: int, payload: ResolutionInput, request: Request, db: Session = Depends(get_db)):
    # This lock also serializes against verification corrections of the same row.
    count = db.execute(update(ReceivingVariance).where(ReceivingVariance.id == variance_id).values(
        status=ReceivingVariance.status).execution_options(synchronize_session=False)).rowcount
    if count != 1:
        raise HTTPException(404, "Variance not found")
    db.expire_all()
    item = db.get(ReceivingVariance, variance_id)
    if len(payload.remarks.strip()) < 3:
        raise HTTPException(422, "Resolution remarks cannot be blank")
    before = {"status": item.status, "remarks": item.resolution_remarks}
    item.status = payload.status
    item.resolution_remarks = payload.remarks.strip()
    item.resolved_by = request.state.user.username if payload.status == "RESOLVED" else ""
    item.resolved_at = utcnow() if payload.status == "RESOLVED" else None
    audit(db, item.document_id, item.carton_id, "variance.resolve", request.state.user.username,
          before, {"variance_id": item.id, "status": item.status, "remarks": item.resolution_remarks})
    db.commit()
    return record_dict(db, item)
