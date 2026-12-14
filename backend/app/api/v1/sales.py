import csv
import hashlib
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import fitz
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database.session import get_db
from app.models import (
    Batch, CartonStockBalance, Customer, DispatchRecord, GrnCarton, InventoryLocationBalance,
    LedgerMovement, LocationMovement, Product, RfidTag, SalesDocumentIntake,
    SalesIdempotencyRecord, SalesOrder, SalesOrderEvent, SalesOrderLine,
    SalesPickEvent, StockReservation, User, Warehouse, WarehouseLocation,
)
from app.models.entities import utcnow
from app.schemas.sales import (
    SalesCancelInput, SalesDispatchInput, SalesDocumentReview, SalesOrderCreate,
    SalesHandheldPickInput, SalesHandheldSubmitInput, SalesInvoiceIssueInput, SalesPickInput, SalesReserveInput,
    SalesScanResolveInput, SalesUndoPickInput,
)
from app.services.outbound_ocr import (
    MAX_UPLOAD_BYTES, PARSER_VERSION, UPLOAD_DIRECTORY, extract_delivery_challan,
    private_upload_path,
)
from app.services.storage_service import section_for_location


router = APIRouter()
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{8,120}$")


def _warehouse_today() -> date:
    zone_name = os.getenv("WMS_WAREHOUSE_TIMEZONE", "Asia/Kolkata")
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(f"Unknown WMS_WAREHOUSE_TIMEZONE: {zone_name}") from exc
    return datetime.now(zone).date()


def _begin_write(db: Session) -> None:
    if db.info.get("sales_write_lock"):
        return
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        except OperationalError as exc:
            raise HTTPException(409, "Warehouse data is being updated; retry this operation.") from exc
    db.info["sales_write_lock"] = True


def _lock_order(db: Session, order_id: int) -> SalesOrder:
    _begin_write(db)
    order = db.scalar(
        select(SalesOrder).where(SalesOrder.id == order_id).with_for_update()
    )
    if order is None:
        raise HTTPException(404, "Sales order not found")
    return order


def _actor(request: Request) -> User:
    actor = getattr(request.state, "user", None)
    if actor is None:
        raise HTTPException(401, "Authentication required")
    return actor


def _payload_hash(payload: Any) -> str:
    if hasattr(payload, "model_dump"):
        value = payload.model_dump(mode="json")
    else:
        value = payload
    normalized = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _audit(
    db: Session,
    order: SalesOrder,
    request: Request,
    action: str,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    line_id: int | None = None,
    reservation_id: int | None = None,
    pick_event_id: int | None = None,
    carton_id: int | None = None,
    quantity_delta: int | None = None,
    reason: str = "",
    operation_id: str = "",
    source: str = "WEB",
    device_id: str = "",
) -> SalesOrderEvent:
    actor = _actor(request)
    event = SalesOrderEvent(
        order_id=order.id,
        action=action,
        order_line_id=line_id,
        reservation_id=reservation_id,
        pick_event_id=pick_event_id,
        carton_id=carton_id,
        quantity_delta=quantity_delta,
        before_json=_json(before or {}),
        after_json=_json(after or {}),
        actor_user_id=actor.id,
        actor_name=actor.username,
        source=source,
        device_id=device_id,
        reason=reason,
        operation_id=operation_id,
    )
    db.add(event)
    return event


def _operation(
    db: Session,
    order_id: int,
    action: str,
    operation_id: str,
    payload_hash: str,
) -> SalesIdempotencyRecord | None:
    if not _ID_PATTERN.fullmatch(operation_id):
        raise HTTPException(422, "Invalid idempotency key")
    record = db.scalar(
        select(SalesIdempotencyRecord).where(
            SalesIdempotencyRecord.client_operation_id == operation_id
        )
    )
    if record is None:
        return None
    if (
        record.order_id != order_id
        or record.action != action
        or record.payload_hash != payload_hash
    ):
        raise HTTPException(409, "Idempotency key was already used with a different operation or payload")
    return record


def _save_operation(
    db: Session,
    order: SalesOrder,
    action: str,
    operation_id: str,
    payload_hash: str,
) -> None:
    db.add(SalesIdempotencyRecord(
        order_id=order.id,
        action=action,
        client_operation_id=operation_id,
        payload_hash=payload_hash,
        response_json=_json({"order_id": order.id}),
    ))


def _customer_for(
    db: Session,
    customer_id: int | None,
    customer_name: str | None,
) -> Customer:
    if customer_id is not None:
        customer = db.get(Customer, customer_id)
        if customer is None or not customer.active:
            raise HTTPException(422, "Select an active customer from the customer master")
        return customer
    name = (customer_name or "").strip()
    if not name:
        raise HTTPException(422, "Select an active customer from the customer master")
    matches = db.scalars(
        select(Customer).where(
            Customer.active.is_(True),
            func.lower(Customer.name) == name.casefold(),
        )
    ).all()
    if len(matches) != 1:
        raise HTTPException(422, "Customer must be selected from the active customer master")
    return matches[0]


def _validate_draft_inputs(
    db: Session,
    payload: SalesOrderCreate,
    *,
    allow_document_party: bool = False,
) -> tuple[Customer | None, dict[int, Product], Warehouse | None]:
    if not allow_document_party or payload.customer_id is not None:
        customer = _customer_for(db, payload.customer_id, payload.customer_name)
    else:
        party_name = (payload.customer_name or "").strip()
        if not party_name:
            raise HTTPException(422, "A party name is required from the uploaded document")
        matches = db.scalars(select(Customer).where(
            Customer.active.is_(True),
            func.lower(Customer.name) == party_name.casefold(),
        )).all()
        customer = matches[0] if len(matches) == 1 else None
    product_ids = {line.product_id for line in payload.lines}
    products = {
        product.id: product
        for product in db.scalars(select(Product).where(
            Product.id.in_(product_ids),
            Product.active.is_(True),
        )).all()
    }
    if len(products) != len(product_ids):
        raise HTTPException(422, "Every line must select an active product from the product master")
    warehouse = None
    if payload.warehouse_id is not None:
        warehouse = db.get(Warehouse, payload.warehouse_id)
        if warehouse is None or not warehouse.active:
            raise HTTPException(422, "Select an active source warehouse")
    return customer, products, warehouse


def _new_order_number() -> str:
    return f"SO-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(4).upper()}"


def _document_number(payload: SalesOrderCreate) -> str:
    return (payload.document_number or payload.order_number or "").strip() or (
        f"DC-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(3).upper()}"
    )


def _write_draft(
    db: Session,
    payload: SalesOrderCreate,
    request: Request,
    *,
    order: SalesOrder | None = None,
    source_document_id: int | None = None,
    source_type: str | None = None,
    allow_document_party: bool = False,
) -> SalesOrder:
    customer, products, warehouse = _validate_draft_inputs(
        db, payload, allow_document_party=allow_document_party,
    )
    actor = _actor(request)
    before = None
    if order is None:
        order = SalesOrder(
            order_number=_new_order_number(),
            created_by=actor.id,
            status="DRAFT",
            version=1,
        )
        db.add(order)
    else:
        if order.status != "DRAFT":
            raise HTTPException(409, "Only draft orders can be edited")
        before = {
            "document_number": order.document_number,
            "customer_id": order.customer_id,
            "line_count": db.scalar(select(func.count(SalesOrderLine.id)).where(
                SalesOrderLine.order_id == order.id,
            )) or 0,
        }
        db.query(SalesOrderLine).filter(SalesOrderLine.order_id == order.id).delete(
            synchronize_session=False
        )

    order.document_number = _document_number(payload)
    order.customer_id = customer.id if customer else None
    order.customer_name = customer.name if customer else (payload.customer_name or "").strip()
    order.customer_address_snapshot = customer.address if customer else ""
    order.document_date = payload.document_date
    order.warehouse_id = warehouse.id if warehouse else None
    order.allocation_strategy = payload.allocation_strategy
    order.source_type = source_type or payload.source_type
    order.source_document_id = source_document_id if source_document_id is not None else order.source_document_id
    order.reference = payload.reference.strip()
    order.remarks = payload.remarks.strip()
    order.status = "DRAFT"
    order.version += 1 if before else 0
    order.updated_by = actor.id
    order.updated_at = utcnow()
    db.flush()
    for index, requested_line in enumerate(payload.lines, start=1):
        product = products[requested_line.product_id]
        db.add(SalesOrderLine(
            order_id=order.id,
            product_id=product.id,
            quantity=requested_line.quantity,
            line_number=index,
            product_code_snapshot=product.code,
            product_name_snapshot=product.name,
            pack_snapshot=product.pack,
            batch_constraint=(requested_line.batch_constraint or "").strip() or None,
            hsn_snapshot=requested_line.hsn_snapshot,
            mrp_paise=requested_line.mrp_paise,
            rate_paise=requested_line.rate_paise,
            discount_bps=requested_line.discount_bps,
            cgst_bps=requested_line.cgst_bps,
            sgst_bps=requested_line.sgst_bps,
        ))
    db.flush()
    _audit(
        db,
        order,
        request,
        "DRAFT_EDITED" if before else "DRAFT_CREATED",
        before=before,
        after={
            "document_number": order.document_number,
            "customer_id": customer.id if customer else None,
            "line_count": len(payload.lines),
        },
        operation_id=f"draft:{order.id}:{order.version}",
        source=order.source_type,
    )
    return order


def _current_picked(db: Session, reservation_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SalesPickEvent.quantity_delta), 0)).where(
        SalesPickEvent.reservation_id == reservation_id,
    )) or 0)


def _serialize_orders(db: Session, orders: list[SalesOrder]) -> list[dict[str, Any]]:
    if not orders:
        return []
    order_ids = [order.id for order in orders]
    lines = db.scalars(select(SalesOrderLine).where(
        SalesOrderLine.order_id.in_(order_ids),
    ).order_by(SalesOrderLine.order_id, SalesOrderLine.line_number, SalesOrderLine.id)).all()
    line_ids = [line.id for line in lines]
    reservations = db.scalars(select(StockReservation).where(
        StockReservation.order_line_id.in_(line_ids),
    ).order_by(StockReservation.id)).all() if line_ids else []
    batch_ids = {item.batch_id for item in reservations}
    location_ids = {item.location_id for item in reservations if item.location_id is not None}
    carton_ids = {item.carton_id for item in reservations if item.carton_id is not None}
    product_ids = {line.product_id for line in lines}
    batches = {
        item.id: item for item in db.scalars(select(Batch).where(Batch.id.in_(batch_ids))).all()
    } if batch_ids else {}
    products = {
        item.id: item for item in db.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    } if product_ids else {}
    locations = {
        item.id: item for item in db.scalars(select(WarehouseLocation).where(
            WarehouseLocation.id.in_(location_ids),
        )).all()
    } if location_ids else {}
    cartons = {
        item.id: item for item in db.scalars(select(GrnCarton).where(
            GrnCarton.id.in_(carton_ids),
        )).all()
    } if carton_ids else {}
    events = db.scalars(select(SalesPickEvent).where(
        SalesPickEvent.order_id.in_(order_ids),
    ).order_by(SalesPickEvent.id)).all()
    picked_by_reservation: dict[int, int] = {}
    picks_by_reservation: dict[int, list[dict[str, Any]]] = {}
    for event in events:
        picked_by_reservation[event.reservation_id] = (
            picked_by_reservation.get(event.reservation_id, 0) + event.quantity_delta
        )
        picks_by_reservation.setdefault(event.reservation_id, []).append({
            "id": event.id,
            "action": event.action,
            "quantity_delta": event.quantity_delta,
            "reverses_event_id": event.reverses_event_id,
            "actor": event.actor_name,
            "reason": event.reason,
            "created_at": event.created_at.isoformat(),
        })
    reservation_by_line: dict[int, list[StockReservation]] = {}
    for reservation in reservations:
        reservation_by_line.setdefault(reservation.order_line_id, []).append(reservation)
    lines_by_order: dict[int, list[SalesOrderLine]] = {}
    for line in lines:
        lines_by_order.setdefault(line.order_id, []).append(line)
    dispatches = {
        item.order_id: item
        for item in db.scalars(select(DispatchRecord).where(
            DispatchRecord.order_id.in_(order_ids),
        )).all()
    }
    source_documents_by_order: dict[int, list[SalesDocumentIntake]] = {}
    for source_document in db.scalars(select(SalesDocumentIntake).where(
        SalesDocumentIntake.order_id.in_(order_ids),
    ).order_by(SalesDocumentIntake.id)).all():
        if source_document.order_id is not None:
            source_documents_by_order.setdefault(source_document.order_id, []).append(source_document)
    users = {
        item.id: item
        for item in db.scalars(select(User).where(
            User.id.in_({order.created_by for order in orders if order.created_by is not None}
                        | {order.updated_by for order in orders if order.updated_by is not None}),
        )).all()
    } if any(order.created_by is not None or order.updated_by is not None for order in orders) else {}
    last_events: dict[int, SalesOrderEvent] = {}
    for event in db.scalars(select(SalesOrderEvent).where(
        SalesOrderEvent.order_id.in_(order_ids),
    ).order_by(SalesOrderEvent.created_at.desc(), SalesOrderEvent.id.desc())).all():
        last_events.setdefault(event.order_id, event)

    result = []
    for order in orders:
        serialized_lines = []
        total_required = 0
        total_allocated = 0
        total_picked = 0
        for line in lines_by_order.get(order.id, []):
            product = products.get(line.product_id)
            allocations = []
            line_allocations = reservation_by_line.get(line.id, [])
            line_picked = 0
            for reservation in line_allocations:
                batch = batches.get(reservation.batch_id)
                location = locations.get(reservation.location_id) if reservation.location_id else None
                carton = cartons.get(reservation.carton_id) if reservation.carton_id else None
                picked = picked_by_reservation.get(reservation.id, 0)
                remaining = max(0, reservation.quantity - picked)
                line_picked += picked
                allocations.append({
                    "id": reservation.id,
                    "reservation_id": reservation.id,
                    "batch_id": reservation.batch_id,
                    "batch": batch.batch_number if batch else "",
                    "expiry_date": batch.expiry_date.isoformat() if batch else "",
                    "quality_status": batch.quality_status if batch else "UNKNOWN",
                    "location_id": reservation.location_id,
                    "location": (
                        {
                            "id": location.id,
                            "code": location.code,
                            "name": location.name,
                            "section": section_for_location(db, location),
                        }
                        if location
                        else None
                    ),
                    "carton_id": reservation.carton_id,
                    "carton_code": carton.carton_code if carton else None,
                    "carton_epc": carton.epc if carton else None,
                    "quantity": reservation.quantity,
                    "required_quantity": reservation.quantity,
                    "reserved_quantity": reservation.quantity,
                    "picked_quantity": picked,
                    "remaining_quantity": remaining,
                    "status": "PICKED" if remaining == 0 else ("PARTIAL" if picked else "PENDING"),
                    "permitted_actions": ["PICK"] if remaining else [],
                    "pick_events": picks_by_reservation.get(reservation.id, []),
                })
            required = line.quantity
            allocated = sum(item.quantity for item in line_allocations)
            total_required += required
            total_allocated += allocated
            total_picked += line_picked
            serialized_lines.append({
                "id": line.id,
                "line_id": line.id,
                "line_number": line.line_number,
                "product_id": line.product_id,
                "product_code": line.product_code_snapshot or (product.code if product else ""),
                "product": line.product_name_snapshot or (product.name if product else ""),
                "pack": line.pack_snapshot or (product.pack if product else ""),
                "batch_constraint": line.batch_constraint,
                "quantity": line.quantity,
                "required_quantity": line.quantity,
                "shortage_quantity": max(0, line.quantity - allocated),
                "hsn": line.hsn_snapshot or (product.hsn if product else ""),
                "mrp_paise": line.mrp_paise,
                "rate_paise": line.rate_paise,
                "discount_bps": line.discount_bps,
                "cgst_bps": line.cgst_bps,
                "sgst_bps": line.sgst_bps,
                "allocated_quantity": allocated,
                "picked_quantity": line_picked,
                "remaining_quantity": max(0, required - line_picked),
                "allocations": allocations,
            })
        dispatch = dispatches.get(order.id)
        result.append({
            "id": order.id,
            "order_id": order.id,
            "order_number": order.order_number,
            "document_number": order.document_number or order.order_number,
            "document_date": order.document_date.isoformat() if order.document_date else None,
            "customer_id": order.customer_id,
            "customer_name": order.customer_name,
            "customer_address": order.customer_address_snapshot,
            "warehouse_id": order.warehouse_id,
            "source_type": order.source_type,
            "source_document_id": order.source_document_id,
            "source_documents": [
                {"intake_id": item.id, "filename": item.original_filename}
                for item in source_documents_by_order.get(order.id, [])
            ],
            "allocation_strategy": order.allocation_strategy,
            "reference": order.reference,
            "remarks": order.remarks,
            "billing_status": order.billing_status,
            "invoice_number": order.invoice_number or None,
            "billed_by": order.billed_by or None,
            "billed_at": order.billed_at.isoformat() if order.billed_at else None,
            "status": order.status,
            "version": order.version,
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat() if order.updated_at else None,
            "created_by": users[order.created_by].username if order.created_by in users else None,
            "last_activity": (
                {
                    "action": last_events[order.id].action,
                    "actor": last_events[order.id].actor_name,
                    "created_at": last_events[order.id].created_at.isoformat(),
                }
                if order.id in last_events
                else None
            ),
            "line_count": len(serialized_lines),
            "required_quantity": total_required,
            "allocated_quantity": total_allocated,
            "picked_quantity": total_picked,
            "remaining_quantity": max(0, total_required - total_picked),
            "lines": serialized_lines,
            "dispatch": (
                {
                    "dispatch_number": dispatch.dispatch_number,
                    "status": dispatch.status,
                    "dispatched_by": dispatch.dispatched_by or None,
                    "created_at": dispatch.created_at.isoformat(),
                }
                if dispatch
                else None
            ),
        })
    return result


def _order_detail(db: Session, order_id: int) -> dict[str, Any]:
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    return _serialize_orders(db, [order])[0]


def _handheld_order_detail(db: Session, order_id: int) -> dict[str, Any]:
    full = _order_detail(db, order_id)
    return {
        key: full[key] for key in (
            "id", "order_id", "order_number", "document_number", "document_date",
            "customer_name", "status", "version", "line_count", "required_quantity",
            "allocated_quantity", "picked_quantity", "remaining_quantity",
        )
    } | {
        "lines": [{
            "id": line["id"], "product": line["product"], "pack": line["pack"],
            "batch_constraint": line["batch_constraint"], "quantity": line["quantity"],
            "allocated_quantity": line["allocated_quantity"],
            "shortage_quantity": line["shortage_quantity"],
            "picked_quantity": line["picked_quantity"],
            "allocations": [{
                key: allocation[key] for key in (
                    "reservation_id", "batch", "expiry_date", "location", "carton_id",
                    "carton_epc", "quantity", "picked_quantity", "remaining_quantity",
                )
            } for allocation in line["allocations"]],
        } for line in full["lines"]],
    }


@router.get("/api/v1/handheld/orders/search")
@router.get("/api/v1/handheld/orders")
def list_handheld_orders(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=50),
    search: str = Query(default="", max_length=120),
    status: str = Query(default="OPEN", pattern="^(OPEN|DRAFT|RESERVED|PICKING)$"),
    db: Session = Depends(get_db),
):
    reserve_attempts = select(SalesOrderEvent.order_id).where(SalesOrderEvent.action == "STOCK_RESERVED")
    if status == "OPEN":
        query = select(SalesOrder).where(or_(
            SalesOrder.status.in_(["RESERVED", "PICKING"]),
            and_(SalesOrder.status == "DRAFT", SalesOrder.id.in_(reserve_attempts)),
        ))
    else:
        query = select(SalesOrder).where(SalesOrder.status == status)
        if status == "DRAFT":
            query = query.where(SalesOrder.id.in_(reserve_attempts))
    if search.strip():
        value = f"%{search.strip()}%"
        line_orders = select(SalesOrderLine.order_id).join(Product).where(or_(
            Product.code.ilike(value), Product.name.ilike(value), SalesOrderLine.batch_constraint.ilike(value),
        ))
        query = query.where(or_(SalesOrder.order_number.ilike(value), SalesOrder.document_number.ilike(value),
                                SalesOrder.customer_name.ilike(value), SalesOrder.id.in_(line_orders)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    orders = db.scalars(query.order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
                        .offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [_handheld_order_detail(db, item.id) for item in orders],
            "total": total, "page": page, "page_size": page_size}


@router.get("/api/v1/handheld/orders/{order_id}/audit")
def handheld_order_audit(order_id: int, db: Session = Depends(get_db)):
    if db.get(SalesOrder, order_id) is None:
        raise HTTPException(404, "Sales order not found")
    events = db.scalars(select(SalesOrderEvent).where(
        SalesOrderEvent.order_id == order_id,
    ).order_by(SalesOrderEvent.created_at.desc(), SalesOrderEvent.id.desc()).limit(500)).all()
    return {
        "order_id": order_id,
        "items": [{
            "id": event.id,
            "action": event.action,
            "line_id": event.order_line_id,
            "reservation_id": event.reservation_id,
            "carton_id": event.carton_id,
            "quantity_delta": event.quantity_delta,
            "before": json.loads(event.before_json),
            "after": json.loads(event.after_json),
            "actor": event.actor_name or None,
            "source": event.source,
            "device_id": event.device_id or None,
            "reason": event.reason,
            "operation_id": event.operation_id,
            "created_at": event.created_at.isoformat(),
        } for event in events],
        "total": len(events),
    }


def _holds(db: Session, batch_id: int, location_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
        StockReservation.batch_id == batch_id,
        StockReservation.location_id == location_id,
        StockReservation.status == "RESERVED",
    )) or 0)


def _allocation_options(
    db: Session,
    order: SalesOrder,
    line: SalesOrderLine,
) -> list[tuple[int, int | None, int, int | None]]:
    receipt_at = (
        select(func.min(LedgerMovement.created_at))
        .where(
            LedgerMovement.batch_id == Batch.id,
            LedgerMovement.quantity > 0,
            LedgerMovement.movement_type.in_(["GRN_RECEIPT", "OPENING_BALANCE"]),
        )
        .correlate(Batch)
        .scalar_subquery()
    )
    receipt_order = [receipt_at.is_(None), receipt_at, Batch.id]
    allocation_order = (
        [Batch.expiry_date, *receipt_order]
        if order.allocation_strategy == "FEFO"
        else receipt_order
    )
    query = select(Batch).where(
        Batch.product_id == line.product_id,
        Batch.quantity > 0,
        Batch.quality_status == "RELEASED",
        Batch.expiry_date >= _warehouse_today(),
    )
    if line.batch_constraint:
        query = query.where(Batch.batch_number == line.batch_constraint)
    batches = db.scalars(query.order_by(*allocation_order).with_for_update()).all()
    choices: list[tuple[int, int | None, int, int | None]] = []
    for batch in batches:
        balances_query = select(InventoryLocationBalance).join(
            WarehouseLocation,
            InventoryLocationBalance.location_id == WarehouseLocation.id,
        ).where(
            InventoryLocationBalance.batch_id == batch.id,
            InventoryLocationBalance.quantity > 0,
            WarehouseLocation.active.is_(True),
        )
        if order.warehouse_id is not None:
            balances_query = balances_query.where(WarehouseLocation.warehouse_id == order.warehouse_id)
        balances = db.scalars(balances_query.order_by(
            InventoryLocationBalance.location_id,
        ).with_for_update()).all()
        for balance in balances:
            active_holds = _holds(db, batch.id, balance.location_id)
            available_total = max(0, balance.quantity - active_holds)
            if not available_total:
                continue
            carton_rows = db.scalars(select(CartonStockBalance).where(
                CartonStockBalance.batch_id == batch.id,
                CartonStockBalance.location_id == balance.location_id,
                CartonStockBalance.quantity > 0,
            ).order_by(CartonStockBalance.carton_id).with_for_update()).all()
            carton_total = sum(item.quantity for item in carton_rows)
            untyped_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                StockReservation.batch_id == batch.id,
                StockReservation.location_id == balance.location_id,
                StockReservation.status == "RESERVED",
                StockReservation.carton_id.is_(None),
            )) or 0)
            if untyped_holds:
                untracked = max(0, balance.quantity - carton_total - active_holds)
                if untracked:
                    choices.append((batch.id, balance.location_id, untracked, None))
                continue
            mapped_added = 0
            for carton_row in carton_rows:
                carton_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                    StockReservation.carton_id == carton_row.carton_id,
                    StockReservation.status == "RESERVED",
                )) or 0)
                carton_available = max(0, carton_row.quantity - carton_holds)
                carton_available = min(carton_available, available_total - mapped_added)
                if carton_available:
                    choices.append((batch.id, balance.location_id, carton_available, carton_row.carton_id))
                    mapped_added += carton_available
                if mapped_added >= available_total:
                    break
            untracked = max(0, balance.quantity - carton_total)
            untracked_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                StockReservation.batch_id == batch.id,
                StockReservation.location_id == balance.location_id,
                StockReservation.status == "RESERVED",
                StockReservation.carton_id.is_(None),
            )) or 0)
            untracked = min(max(0, untracked - untracked_holds), available_total - mapped_added)
            if untracked:
                choices.append((batch.id, balance.location_id, untracked, None))
    return choices


def _recalculate_order_status(db: Session, order: SalesOrder) -> None:
    reservations = db.scalars(
        select(StockReservation)
        .join(SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id)
        .where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
    ).all()
    if not reservations:
        return
    required = sum(item.quantity for item in reservations)
    picked = sum(_current_picked(db, item.id) for item in reservations)
    order.status = "PICKED" if picked == required else ("PICKING" if picked else "RESERVED")


def _validate_stock_reservation(
    db: Session,
    reservation: StockReservation,
) -> tuple[SalesOrderLine, Batch, WarehouseLocation | None]:
    line = db.get(SalesOrderLine, reservation.order_line_id)
    batch = db.get(Batch, reservation.batch_id)
    if line is None or batch is None or batch.product_id != line.product_id:
        raise HTTPException(409, "Reserved allocation is no longer valid")
    product = db.get(Product, line.product_id)
    if product is None or not product.active:
        raise HTTPException(409, "Product is inactive; refresh or reallocate this order")
    if batch.quality_status != "RELEASED":
        raise HTTPException(409, f"Batch {batch.batch_number} is no longer quality-released")
    if batch.expiry_date < _warehouse_today():
        raise HTTPException(409, f"Batch {batch.batch_number} has expired")
    batch_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
        StockReservation.batch_id == batch.id,
        StockReservation.status == "RESERVED",
    )) or 0)
    if batch.quantity < batch_holds:
        raise HTTPException(409, f"Batch {batch.batch_number} no longer covers its active reservations")
    location = db.get(WarehouseLocation, reservation.location_id) if reservation.location_id else None
    if reservation.location_id and (location is None or not location.active):
        raise HTTPException(409, "Reserved source location is no longer active")
    if reservation.location_id:
        location_balance = db.scalar(select(InventoryLocationBalance).where(
            InventoryLocationBalance.batch_id == batch.id,
            InventoryLocationBalance.location_id == reservation.location_id,
        ))
        location_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
            StockReservation.batch_id == batch.id,
            StockReservation.location_id == reservation.location_id,
            StockReservation.status == "RESERVED",
        )) or 0)
        if location_balance is None or location_balance.quantity < location_holds:
            raise HTTPException(409, "Source location no longer covers its active reservations")
    if reservation.carton_id:
        carton_balance = db.scalar(select(CartonStockBalance).where(
            CartonStockBalance.carton_id == reservation.carton_id,
            CartonStockBalance.batch_id == batch.id,
            CartonStockBalance.location_id == reservation.location_id,
        ))
        carton_holds = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
            StockReservation.carton_id == reservation.carton_id,
            StockReservation.status == "RESERVED",
        )) or 0)
        if carton_balance is None or carton_balance.quantity < carton_holds:
            raise HTTPException(409, "Reserved carton remainder no longer covers its active reservations")
    return line, batch, location


def _read_pick_amount(db: Session, reservation: StockReservation) -> int:
    return _current_picked(db, reservation.id)


@router.get("/api/v1/sales/orders")
@router.get("/api/v1/accounting/orders")
def list_sales_orders(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    search: str = Query(default="", max_length=120),
    status: str | None = Query(default=None, max_length=24),
    source: str | None = Query(default=None, max_length=16),
    date_from: date | None = None,
    date_to: date | None = None,
    warehouse_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
):
    query = select(SalesOrder)
    if search.strip():
        value = f"%{search.strip()}%"
        line_order_ids = select(SalesOrderLine.order_id).join(Product).where(
            or_(
                Product.code.ilike(value),
                Product.name.ilike(value),
                SalesOrderLine.batch_constraint.ilike(value),
            )
        )
        query = query.where(or_(
            SalesOrder.order_number.ilike(value),
            SalesOrder.document_number.ilike(value),
            SalesOrder.customer_name.ilike(value),
            SalesOrder.id.in_(line_order_ids),
        ))
    if status:
        query = query.where(SalesOrder.status == status.upper())
    if source:
        query = query.where(SalesOrder.source_type == source.upper())
    if date_from:
        query = query.where(SalesOrder.document_date >= date_from)
    if date_to:
        query = query.where(SalesOrder.document_date <= date_to)
    if warehouse_id:
        query = query.where(SalesOrder.warehouse_id == warehouse_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    orders = db.scalars(
        query.order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": _serialize_orders(db, orders),
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/api/v1/sales/summary")
def sales_summary(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(
        SalesOrder.status, func.count(SalesOrder.id)
    ).group_by(SalesOrder.status)).all())
    dispatched_today = db.scalar(select(func.count(DispatchRecord.id)).where(
        func.date(DispatchRecord.created_at) == _warehouse_today().isoformat(),
    )) or 0
    return {
        "pending_picking": counts.get("RESERVED", 0),
        "in_progress": counts.get("PICKING", 0),
        "ready_to_dispatch": counts.get("PICKED", 0),
        "dispatched_today": dispatched_today,
        "timezone": os.getenv("WMS_WAREHOUSE_TIMEZONE", "Asia/Kolkata"),
    }


@router.get("/api/v1/sales/orders/export.csv")
def export_sales_orders(
    search: str = Query(default="", max_length=120),
    status: str | None = Query(default=None, max_length=24),
    source: str | None = Query(default=None, max_length=16),
    db: Session = Depends(get_db),
):
    query = select(SalesOrder)
    if search.strip():
        value = f"%{search.strip()}%"
        query = query.where(or_(
            SalesOrder.order_number.ilike(value),
            SalesOrder.document_number.ilike(value),
            SalesOrder.customer_name.ilike(value),
        ))
    if status:
        query = query.where(SalesOrder.status == status.upper())
    if source:
        query = query.where(SalesOrder.source_type == source.upper())
    orders = db.scalars(query.order_by(SalesOrder.created_at.desc())).all()
    serialized = _serialize_orders(db, orders)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "Order ID", "Order number", "DC number", "Date", "Customer", "Source",
        "Status", "Lines", "Required", "Picked", "Remaining", "Dispatcher", "Dispatched at",
    ])
    for row in serialized:
        values = [
            row["id"], row["order_number"], row["document_number"], row["document_date"] or "",
            row["customer_name"], row["source_type"], row["status"], row["line_count"],
            row["required_quantity"], row["picked_quantity"], row["remaining_quantity"],
            (row["dispatch"] or {}).get("dispatched_by") or "",
            (row["dispatch"] or {}).get("created_at") or "",
        ]
        writer.writerow([
            f"'{value}" if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sales-orders.csv"'},
    )


@router.post("/api/v1/sales/orders", status_code=201)
def create_sales_order(
    payload: SalesOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    if payload.source_type != "MANUAL":
        raise HTTPException(422, "OCR orders must be created through the document review endpoint")
    digest = _payload_hash(payload)
    if payload.client_operation_id:
        if not _ID_PATTERN.fullmatch(payload.client_operation_id):
            raise HTTPException(422, "Invalid idempotency key")
        previous = db.scalar(select(SalesIdempotencyRecord).where(
            SalesIdempotencyRecord.client_operation_id == payload.client_operation_id,
        ))
        if previous:
            if previous.action != "CREATE" or previous.payload_hash != digest:
                raise HTTPException(409, "Draft creation key was already used with a different payload")
            return _order_detail(db, previous.order_id)
    order = _write_draft(db, payload, request, source_type="MANUAL")
    try:
        if payload.client_operation_id:
            _save_operation(db, order, "CREATE", payload.client_operation_id, digest)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Could not save the draft; reload and check its document number") from exc
    return _order_detail(db, order.id)


@router.put("/api/v1/sales/orders/{order_id}")
def update_sales_draft(
    order_id: int,
    payload: SalesOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    order = _lock_order(db, order_id)
    if order.status != "DRAFT":
        db.rollback()
        raise HTTPException(409, "Only draft orders can be edited")
    try:
        _write_draft(db, payload, request, order=order, source_type=order.source_type)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Could not update the draft; reload and check the document number") from exc
    return _order_detail(db, order_id)


@router.get("/api/v1/sales/orders/{order_id}")
def get_sales_order(order_id: int, db: Session = Depends(get_db)):
    return _order_detail(db, order_id)


@router.get("/api/v1/handheld/orders/{order_id}")
def get_handheld_sales_order(order_id: int, db: Session = Depends(get_db)):
    return _handheld_order_detail(db, order_id)


@router.post("/api/v1/sales/orders/{order_id}/reserve")
def reserve_sales_order(
    order_id: int,
    payload: SalesReserveInput,
    request: Request,
    db: Session = Depends(get_db),
):
    order = _lock_order(db, order_id)
    digest = _payload_hash(payload)
    replay = _operation(db, order.id, "RESERVE", payload.client_operation_id, digest)
    if replay:
        db.rollback()
        return _order_detail(db, order.id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before reserving.")
    if order.status != "DRAFT":
        db.rollback()
        raise HTTPException(409, "Only a draft order can reserve stock")
    lines = db.scalars(select(SalesOrderLine).where(
        SalesOrderLine.order_id == order.id,
    ).order_by(SalesOrderLine.line_number, SalesOrderLine.id)).all()
    if not lines:
        db.rollback()
        raise HTTPException(409, "Add at least one product line before reserving")
    shortages: list[dict[str, Any]] = []
    try:
        for line in lines:
            remaining = line.quantity
            for batch_id, location_id, available, carton_id in _allocation_options(db, order, line):
                quantity = min(remaining, available)
                if quantity <= 0:
                    continue
                if carton_id is not None:
                    carton_row = db.scalar(select(CartonStockBalance).where(
                        CartonStockBalance.carton_id == carton_id,
                        CartonStockBalance.batch_id == batch_id,
                        CartonStockBalance.location_id == location_id,
                    ).with_for_update())
                    if carton_row is None:
                        raise HTTPException(409, "Mapped carton stock changed during reservation")
                    held = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).where(
                        StockReservation.carton_id == carton_id,
                        StockReservation.status == "RESERVED",
                    )) or 0)
                    if carton_row.quantity - held < quantity:
                        raise HTTPException(409, "Mapped carton stock changed during reservation")
                db.add(StockReservation(
                    order_line_id=line.id,
                    batch_id=batch_id,
                    location_id=location_id,
                    carton_id=carton_id,
                    quantity=quantity,
                    status="RESERVED",
                ))
                db.flush()
                remaining -= quantity
                if not remaining:
                    break
            if remaining:
                product = db.get(Product, line.product_id)
                shortages.append({
                    "line_id": line.id,
                    "product": product.name if product else "product",
                    "requested": line.quantity,
                    "allocated": line.quantity - remaining,
                    "shortage": remaining,
                    "batch": line.batch_constraint,
                })
        allocated_total = int(db.scalar(select(func.coalesce(func.sum(StockReservation.quantity), 0)).join(
            SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id,
        ).where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")) or 0)
        before = {"status": order.status, "version": order.version}
        order.status = "RESERVED" if allocated_total else "DRAFT"
        order.version += 1
        order.updated_by = _actor(request).id
        order.updated_at = utcnow()
        _audit(
            db, order, request, "STOCK_RESERVED", before=before,
            after={"status": order.status, "version": order.version, "shortages": shortages},
            operation_id=payload.client_operation_id,
        )
        _save_operation(db, order, "RESERVE", payload.client_operation_id, digest)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Stock changed concurrently; refresh and retry reservation.") from exc
    detail = _order_detail(db, order.id)
    detail["shortages"] = shortages
    return detail


@router.post("/api/v1/sales/orders/{order_id}/validate")
def validate_sales_order(
    order_id: int,
    expected_order_version: int = Query(gt=0),
    db: Session = Depends(get_db),
):
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    if order.version != expected_order_version:
        raise HTTPException(409, "Order changed since it was opened. Refresh before final validation.")
    reservations = db.scalars(
        select(StockReservation)
        .join(SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id)
        .where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
        .order_by(StockReservation.id)
    ).all()
    if not reservations:
        return {"eligible": False, "errors": ["Order has no active stock reservations"]}
    errors = []
    for reservation in reservations:
        picked = _read_pick_amount(db, reservation)
        if picked != reservation.quantity:
            errors.append(f"Allocation {reservation.id} has {reservation.quantity - picked} units remaining to pick")
        try:
            _validate_stock_reservation(db, reservation)
        except HTTPException as exc:
            errors.append(exc.detail)
    lines = db.scalars(select(SalesOrderLine).where(SalesOrderLine.order_id == order.id)).all()
    allocated_by_line = db.execute(select(
        StockReservation.order_line_id, func.coalesce(func.sum(StockReservation.quantity), 0),
    ).where(StockReservation.status == "RESERVED").group_by(StockReservation.order_line_id)).all()
    allocated_map = {line_id: int(quantity) for line_id, quantity in allocated_by_line}
    if not any(allocated_map.get(line.id, 0) for line in lines):
        errors.append("No stock was available to pick for this order")
    return {
        "eligible": not errors,
        "order_id": order.id,
        "order_version": order.version,
        "status": order.status,
        "required_quantity": sum(line.quantity for line in db.scalars(select(SalesOrderLine).where(
            SalesOrderLine.order_id == order.id,
        )).all()),
        "picked_quantity": sum(_read_pick_amount(db, item) for item in reservations),
        "errors": errors,
    }


@router.post("/api/v1/sales/orders/{order_id}/picks", status_code=201)
def pick_sales_allocation(
    order_id: int,
    payload: SalesPickInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    digest = _payload_hash(payload)
    existing = db.scalar(select(SalesPickEvent).where(
        SalesPickEvent.client_event_id == payload.client_event_id,
    ))
    if existing is not None:
        if existing.order_id != order_id or existing.payload_hash != digest:
            db.rollback()
            raise HTTPException(409, "Pick event key was already used with a different payload")
        db.rollback()
        return {"event_id": existing.id, "order": _order_detail(db, order_id), "replayed": True}
    order = _lock_order(db, order_id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before picking.")
    if order.status not in {"RESERVED", "PICKING"}:
        db.rollback()
        raise HTTPException(409, "This order is not accepting picks")
    reservation = db.get(StockReservation, payload.reservation_id)
    if reservation is None or reservation.status != "RESERVED":
        db.rollback()
        raise HTTPException(404, "Active allocation not found")
    line = db.get(SalesOrderLine, reservation.order_line_id)
    if line is None or line.order_id != order.id:
        db.rollback()
        raise HTTPException(404, "Allocation does not belong to this order")
    try:
        _validate_stock_reservation(db, reservation)
        picked = _read_pick_amount(db, reservation)
        remaining = reservation.quantity - picked
        if payload.quantity > remaining:
            raise HTTPException(409, f"Pick quantity exceeds the {remaining} units remaining on this allocation")
        if payload.quantity < remaining and not payload.reason.strip():
            raise HTTPException(422, "Enter a reason for a short or partial pick")
        if reservation.carton_id != payload.carton_id:
            raise HTTPException(409, "Picked carton does not match the reserved carton allocation")
        if payload.scanned_epc:
            resolved = _resolve_scan(db, order, reservation, payload.scanned_epc)
            if resolved["carton_id"] != reservation.carton_id:
                raise HTTPException(409, "Scanned EPC does not match the reserved carton")
        event = SalesPickEvent(
            order_id=order.id,
            reservation_id=reservation.id,
            quantity_delta=payload.quantity,
            action="PICK",
            carton_id=reservation.carton_id,
            client_event_id=payload.client_event_id,
            payload_hash=digest,
            source=payload.source,
            device_id=payload.device_id.strip(),
            actor_user_id=_actor(request).id,
            actor_name=_actor(request).username,
            reason=payload.reason.strip(),
        )
        db.add(event)
        db.flush()
        before = {"picked_quantity": picked, "remaining_quantity": remaining}
        _recalculate_order_status(db, order)
        order.version += 1
        order.updated_by = _actor(request).id
        order.updated_at = utcnow()
        _audit(
            db, order, request, "PICK_RECORDED", before=before,
            after={
                "picked_quantity": picked + payload.quantity,
                "remaining_quantity": remaining - payload.quantity,
                "status": order.status,
            },
            line_id=line.id,
            reservation_id=reservation.id,
            pick_event_id=event.id,
            carton_id=reservation.carton_id,
            quantity_delta=payload.quantity,
            reason=payload.reason.strip(),
            operation_id=payload.client_event_id,
            source=payload.source,
            device_id=payload.device_id.strip(),
        )
        if payload.quantity < remaining:
            _audit(
                db, order, request, "PICK_EXCEPTION", line_id=line.id,
                reservation_id=reservation.id, carton_id=reservation.carton_id,
                quantity_delta=-(remaining - payload.quantity),
                reason=payload.reason.strip(), operation_id=payload.client_event_id,
                source=payload.source, device_id=payload.device_id.strip(),
            )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Pick could not be saved because the order changed; refresh and retry.") from exc
    return {"event_id": event.id, "order": _order_detail(db, order_id), "replayed": False}


@router.post("/api/v1/handheld/orders/{order_id}/submit")
def submit_handheld_picks(
    order_id: int,
    payload: SalesHandheldPickInput,
    request: Request,
    db: Session = Depends(get_db),
):
    order = _lock_order(db, order_id)
    digest = _payload_hash(payload)
    replay = _operation(db, order.id, "HANDHELD_SUBMIT", payload.client_event_id, digest)
    if replay:
        db.rollback()
        return _order_detail(db, order.id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before submitting picks.")
    reservations = db.scalars(select(StockReservation).join(
        SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id,
    ).where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
      .order_by(StockReservation.id).with_for_update()).all()
    order_lines = db.scalars(select(SalesOrderLine).where(
        SalesOrderLine.order_id == order.id,
    )).all()
    allocated_line_ids = {item.order_line_id for item in reservations}
    expected_zero_stock_line_ids = {line.id for line in order_lines} - allocated_line_ids
    if set(payload.verified_zero_stock_line_ids) != expected_zero_stock_line_ids:
        db.rollback()
        raise HTTPException(422, "Verify each order line with no reserved stock before submitting")
    reserve_attempted = db.scalar(select(SalesOrderEvent.id).where(
        SalesOrderEvent.order_id == order.id,
        SalesOrderEvent.action == "STOCK_RESERVED",
    ).limit(1)) is not None
    if order.status == "DRAFT":
        if reservations or not reserve_attempted:
            db.rollback()
            raise HTTPException(409, "Reserve stock in Sales & dispatch before handheld picking")
    elif order.status not in {"RESERVED", "PICKING"}:
        db.rollback()
        raise HTTPException(409, "Only an open reserved order can be submitted from the handheld")
    submitted_ids = [item.reservation_id for item in payload.lines]
    if len(set(submitted_ids)) != len(submitted_ids) or set(submitted_ids) != {item.id for item in reservations}:
        db.rollback()
        raise HTTPException(422, "Submit exactly one verified quantity for every active carton allocation")
    by_id = {item.reservation_id: item for item in payload.lines}
    actor = _actor(request)
    picked_total = 0
    released_total = 0
    try:
        for reservation in reservations:
            item = by_id[reservation.id]
            if item.actual_quantity > reservation.quantity:
                raise HTTPException(422, f"Pick quantity exceeds allocated stock for allocation {reservation.id}")
            current = _read_pick_amount(db, reservation)
            line = db.get(SalesOrderLine, reservation.order_line_id)
            if item.scanned_epc:
                resolved = _resolve_scan(db, order, reservation, item.scanned_epc)
                if resolved["carton_id"] != reservation.carton_id:
                    raise HTTPException(409, "Scanned carton QR does not match this order allocation")
            delta = item.actual_quantity - current
            if delta:
                if delta > 0:
                    event_id = f"{payload.client_event_id}:{reservation.id}"[:120]
                    db.add(SalesPickEvent(
                        order_id=order.id, reservation_id=reservation.id,
                        quantity_delta=delta, action="PICK", carton_id=reservation.carton_id,
                        client_event_id=event_id,
                        payload_hash=hashlib.sha256(f"{digest}:{reservation.id}".encode()).hexdigest(),
                        source="HANDHELD", device_id=payload.device_id.strip(),
                        actor_user_id=actor.id, actor_name=actor.username,
                        reason="Handheld final count",
                    ))
                    db.flush()
                else:
                    to_reverse = -delta
                    events = db.scalars(select(SalesPickEvent).where(
                        SalesPickEvent.reservation_id == reservation.id,
                        SalesPickEvent.action == "PICK",
                    ).order_by(SalesPickEvent.id.desc())).all()
                    for original in events:
                        if to_reverse <= 0:
                            break
                        already_reversed = int(db.scalar(select(func.coalesce(func.sum(SalesPickEvent.quantity_delta), 0)).where(
                            SalesPickEvent.reverses_event_id == original.id,
                        )) or 0)
                        active_from_event = max(0, original.quantity_delta + already_reversed)
                        reverse_quantity = min(active_from_event, to_reverse)
                        if reverse_quantity <= 0:
                            continue
                        reverse_id = f"{payload.client_event_id}:{reservation.id}:undo:{original.id}"[:120]
                        db.add(SalesPickEvent(
                            order_id=order.id, reservation_id=reservation.id,
                            quantity_delta=-reverse_quantity, action="UNDO",
                            reverses_event_id=original.id, carton_id=reservation.carton_id,
                            client_event_id=reverse_id,
                            payload_hash=hashlib.sha256(f"{digest}:{reverse_id}".encode()).hexdigest(),
                            source="HANDHELD", device_id=payload.device_id.strip(),
                            actor_user_id=actor.id, actor_name=actor.username,
                            reason="Handheld cross-check correction",
                        ))
                        db.flush()
                        to_reverse -= reverse_quantity
                    if to_reverse:
                        raise HTTPException(409, "Could not reconcile previous pick events; contact a supervisor")
            before_quantity = reservation.quantity
            reservation.quantity = item.actual_quantity
            if item.actual_quantity == 0:
                reservation.status = "RELEASED"
            picked_total += item.actual_quantity
            released_total += before_quantity - item.actual_quantity
            db.add(SalesOrderEvent(
                order_id=order.id, action="HANDHELD_ALLOCATION_CONFIRMED",
                order_line_id=line.id if line else None, reservation_id=reservation.id,
                carton_id=reservation.carton_id, quantity_delta=item.actual_quantity,
                before_json=_json({"allocated": before_quantity, "picked": current}),
                after_json=_json({"picked": item.actual_quantity, "released": before_quantity - item.actual_quantity}),
                actor_user_id=actor.id, actor_name=actor.username, source="HANDHELD",
                device_id=payload.device_id.strip(),
                reason="Physical count submitted from handheld",
                operation_id=payload.client_event_id,
            ))
        for line_id in expected_zero_stock_line_ids:
            line = db.get(SalesOrderLine, line_id)
            db.add(SalesOrderEvent(
                order_id=order.id, action="HANDHELD_ZERO_STOCK_CONFIRMED",
                order_line_id=line_id, quantity_delta=0,
                before_json=_json({"requested": line.quantity if line else 0, "allocated": 0}),
                after_json=_json({"picked": 0, "shortage": line.quantity if line else 0}),
                actor_user_id=actor.id, actor_name=actor.username, source="HANDHELD",
                device_id=payload.device_id.strip(),
                reason="Picker verified no stock was allocated for this order line",
                operation_id=payload.client_event_id,
            ))
        before_status = order.status
        order.status = "PICKED"
        order.version += 1
        order.updated_by = actor.id
        order.updated_at = utcnow()
        _audit(db, order, request, "HANDHELD_PICK_SUBMITTED",
               before={"status": before_status, "version": payload.expected_order_version},
               after={"status": order.status, "picked_quantity": picked_total,
                      "shortage_quantity": sum(line.quantity for line in order_lines) - picked_total,
                      "released_unpicked_quantity": released_total},
               reason="Handheld verified all carton counts", operation_id=payload.client_event_id,
               source="HANDHELD", device_id=payload.device_id.strip())
        _save_operation(db, order, "HANDHELD_SUBMIT", payload.client_event_id, digest)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Pick submission conflicted with another device; refresh and retry.") from exc
    return _handheld_order_detail(db, order.id)


@router.post("/api/v1/sales/orders/{order_id}/picks/{pick_event_id}/undo", status_code=201)
def undo_sales_pick(
    order_id: int,
    pick_event_id: int,
    payload: SalesUndoPickInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    digest = _payload_hash({"pick_event_id": pick_event_id, "payload": payload.model_dump(mode="json")})
    existing = db.scalar(select(SalesPickEvent).where(
        SalesPickEvent.client_event_id == payload.client_event_id,
    ))
    if existing:
        if existing.order_id != order_id or existing.payload_hash != digest:
            db.rollback()
            raise HTTPException(409, "Correction key was already used with a different payload")
        db.rollback()
        return {"event_id": existing.id, "order": _order_detail(db, order_id), "replayed": True}
    order = _lock_order(db, order_id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before correcting a pick.")
    if order.status in {"DISPATCHED", "CANCELLED"}:
        db.rollback()
        raise HTTPException(409, "Dispatched or cancelled picks are immutable")
    original = db.get(SalesPickEvent, pick_event_id)
    if original is None or original.order_id != order.id or original.action != "PICK":
        db.rollback()
        raise HTTPException(404, "Original pick event not found")
    already_reversed = int(db.scalar(select(func.coalesce(func.sum(SalesPickEvent.quantity_delta), 0)).where(
        SalesPickEvent.reverses_event_id == original.id,
    )) or 0)
    active_original = original.quantity_delta + already_reversed
    if payload.quantity > active_original:
        db.rollback()
        raise HTTPException(409, f"Correction exceeds the {active_original} units still credited by this pick")
    reservation = db.get(StockReservation, original.reservation_id)
    picked_before = _read_pick_amount(db, reservation)
    correction = SalesPickEvent(
        order_id=order.id,
        reservation_id=original.reservation_id,
        quantity_delta=-payload.quantity,
        action="UNDO",
        reverses_event_id=original.id,
        carton_id=original.carton_id,
        client_event_id=payload.client_event_id,
        payload_hash=digest,
        source="WEB",
        actor_user_id=_actor(request).id,
        actor_name=_actor(request).username,
        reason=payload.reason.strip(),
    )
    db.add(correction)
    db.flush()
    before = {"status": order.status, "picked_quantity": picked_before}
    _recalculate_order_status(db, order)
    order.version += 1
    order.updated_by = _actor(request).id
    order.updated_at = utcnow()
    _audit(
        db, order, request, "PICK_UNDONE", before=before,
        after={"status": order.status, "picked_quantity": picked_before - payload.quantity},
        line_id=reservation.order_line_id,
        reservation_id=original.reservation_id,
        pick_event_id=correction.id,
        carton_id=original.carton_id,
        quantity_delta=-payload.quantity,
        reason=payload.reason.strip(),
        operation_id=payload.client_event_id,
    )
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Correction could not be saved; refresh and retry.") from exc
    return {"event_id": correction.id, "order": _order_detail(db, order_id), "replayed": False}


def _resolve_scan(
    db: Session,
    order: SalesOrder,
    reservation: StockReservation,
    epc: str,
) -> dict[str, Any]:
    tag = db.scalar(select(RfidTag).where(RfidTag.epc == epc.strip()))
    if tag is None or tag.status not in {"GENERATED", "ACTIVE"}:
        raise HTTPException(404, "Unknown or inactive RFID identity")
    if tag.product_id != db.get(SalesOrderLine, reservation.order_line_id).product_id:
        raise HTTPException(409, "Scanned RFID identity belongs to another product")
    if tag.batch_id != reservation.batch_id:
        raise HTTPException(409, "Scanned RFID identity belongs to another batch")
    if reservation.carton_id is None:
        raise HTTPException(409, "This legacy allocation has no provable carton identity")
    from app.models import GrnCarton
    carton = db.get(GrnCarton, reservation.carton_id)
    if carton is None or tag.carton_code != carton.carton_code:
        raise HTTPException(409, "Scanned RFID identity does not uniquely match the reserved carton")
    matches = db.scalars(select(GrnCarton.id).where(
        GrnCarton.carton_code == tag.carton_code,
        GrnCarton.id.in_(select(CartonStockBalance.carton_id).where(
            CartonStockBalance.batch_id == reservation.batch_id,
            CartonStockBalance.quantity > 0,
        )),
    ).limit(2)).all()
    if matches != [carton.id]:
        raise HTTPException(409, "Carton identity is ambiguous across received stock")
    return {
        "order_id": order.id,
        "reservation_id": reservation.id,
        "carton_id": carton.id,
        "carton_code": carton.carton_code,
        "batch_id": reservation.batch_id,
        "product_id": tag.product_id,
        "location_id": reservation.location_id,
        "quantity": reservation.quantity,
        "scan_only": True,
    }


@router.post("/api/v1/sales/orders/{order_id}/scan/resolve")
def resolve_sales_scan(
    order_id: int,
    payload: SalesScanResolveInput,
    db: Session = Depends(get_db),
):
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    if order.version != payload.expected_order_version:
        raise HTTPException(409, "Order changed since it was opened. Refresh before resolving a scan.")
    reservation = db.get(StockReservation, payload.reservation_id)
    if reservation is None:
        raise HTTPException(404, "Allocation not found")
    line = db.get(SalesOrderLine, reservation.order_line_id)
    if line is None or line.order_id != order.id:
        raise HTTPException(404, "Allocation does not belong to this order")
    return _resolve_scan(db, order, reservation, payload.epc)


@router.post("/api/v1/sales/orders/{order_id}/dispatch")
def dispatch_sales_order(
    order_id: int,
    request: Request,
    payload: SalesDispatchInput | None = None,
    db: Session = Depends(get_db),
):
    if payload is None:
        raise HTTPException(409, "Complete every required pick and confirm the final summary before dispatch")
    _begin_write(db)
    digest = _payload_hash(payload)
    replay = db.scalar(select(DispatchRecord).where(
        DispatchRecord.client_operation_id == payload.client_operation_id,
    ))
    if replay is not None:
        if replay.order_id != order_id or replay.payload_hash != digest:
            db.rollback()
            raise HTTPException(409, "Dispatch key was already used with a different payload")
        db.rollback()
        return {
            "order_id": replay.order_id,
            "dispatch_number": replay.dispatch_number,
            "status": "DISPATCHED",
            "label": "Dispatch to Party",
            "replayed": True,
        }
    order = _lock_order(db, order_id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before dispatch.")
    if not payload.operator_confirmation:
        db.rollback()
        raise HTTPException(422, "Confirm the final order and allocation summary before dispatch")
    if order.status != "PICKED":
        db.rollback()
        raise HTTPException(409, "Complete every required pick before dispatch")
    existing_dispatch = db.scalar(select(DispatchRecord).where(DispatchRecord.order_id == order.id))
    if existing_dispatch:
        db.rollback()
        raise HTTPException(409, "This order has already been dispatched")
    reservations = db.scalars(
        select(StockReservation)
        .join(SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id)
        .where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
        .order_by(StockReservation.batch_id, StockReservation.location_id, StockReservation.id)
        .with_for_update()
    ).all()
    if not reservations:
        db.rollback()
        raise HTTPException(409, "Sales order has no active stock reservations")
    try:
        prepared = []
        for reservation in reservations:
            line, batch, location = _validate_stock_reservation(db, reservation)
            if _read_pick_amount(db, reservation) != reservation.quantity:
                raise HTTPException(409, f"Allocation {reservation.id} is not fully picked")
            prepared.append((reservation, line, batch, location))
        for reservation, line, batch, location in prepared:
            changed_batch = db.execute(update(Batch).where(
                Batch.id == batch.id,
                Batch.quantity >= reservation.quantity,
                Batch.quality_status == "RELEASED",
                Batch.expiry_date >= _warehouse_today(),
            ).values(quantity=Batch.quantity - reservation.quantity))
            if changed_batch.rowcount != 1:
                raise HTTPException(409, "Batch quantity or eligibility changed before dispatch")
            if reservation.location_id is not None:
                changed_location = db.execute(update(InventoryLocationBalance).where(
                    InventoryLocationBalance.batch_id == batch.id,
                    InventoryLocationBalance.location_id == reservation.location_id,
                    InventoryLocationBalance.quantity >= reservation.quantity,
                ).values(quantity=InventoryLocationBalance.quantity - reservation.quantity))
                if changed_location.rowcount != 1:
                    raise HTTPException(409, "Reserved source location quantity changed before dispatch")
            if reservation.carton_id is not None:
                changed_carton = db.execute(update(CartonStockBalance).where(
                    CartonStockBalance.carton_id == reservation.carton_id,
                    CartonStockBalance.batch_id == batch.id,
                    CartonStockBalance.location_id == reservation.location_id,
                    CartonStockBalance.quantity >= reservation.quantity,
                ).values(quantity=CartonStockBalance.quantity - reservation.quantity))
                if changed_carton.rowcount != 1:
                    raise HTTPException(409, "Reserved carton remainder changed before dispatch")
            if location is not None:
                db.add(LocationMovement(
                    batch_id=batch.id,
                    from_location_id=location.id,
                    quantity=reservation.quantity,
                    movement_type="DISPATCH",
                    reference=order.order_number,
                    reason="Sales order dispatched from reserved source location",
                    created_by=_actor(request).username,
                ))
            db.add(LedgerMovement(
                transaction_id=f"DISP-{order.order_number}-{reservation.id}",
                product_id=line.product_id,
                batch_id=batch.id,
                quantity=-reservation.quantity,
                movement_type="DISPATCH",
                reference=order.document_number or order.order_number,
                reason=f"Sales order dispatched by {_actor(request).username}"[:240],
            ))
            reservation.status = "DISPATCHED"
        before = {"status": order.status, "version": order.version}
        order.status = "DISPATCHED"
        order.version += 1
        order.updated_by = _actor(request).id
        order.updated_at = utcnow()
        dispatch_number = f"DISP-{order.order_number}"
        dispatch = DispatchRecord(
            order_id=order.id,
            dispatch_number=dispatch_number,
            status="DISPATCHED",
            dispatched_by=_actor(request).username,
            client_operation_id=payload.client_operation_id,
            payload_hash=digest,
        )
        db.add(dispatch)
        db.flush()
        _audit(
            db, order, request, "DISPATCHED", before=before,
            after={"status": order.status, "dispatch_number": dispatch_number},
            reason="Operator confirmed final order summary",
            operation_id=payload.client_operation_id,
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Dispatch could not be committed because stock changed concurrently.") from exc
    return {
        "order_id": order.id,
        "dispatch_number": dispatch_number,
        "status": order.status,
        "label": "Dispatch to Party",
        "dispatched_by": _actor(request).username,
        "created_at": dispatch.created_at.isoformat(),
        "replayed": False,
    }


@router.post("/api/v1/sales/orders/{order_id}/cancel")
def cancel_sales_order(
    order_id: int,
    payload: SalesCancelInput,
    request: Request,
    db: Session = Depends(get_db),
):
    order = _lock_order(db, order_id)
    digest = _payload_hash(payload)
    replay = _operation(db, order.id, "CANCEL", payload.client_operation_id, digest)
    if replay:
        db.rollback()
        return _order_detail(db, order.id)
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened. Refresh before cancellation.")
    if order.status in {"DISPATCHED", "CANCELLED"}:
        db.rollback()
        raise HTTPException(409, "Dispatched orders cannot be cancelled or rewritten")
    reservations = db.scalars(
        select(StockReservation)
        .join(SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id)
        .where(SalesOrderLine.order_id == order.id, StockReservation.status == "RESERVED")
    ).all()
    active_pick_total = sum(_read_pick_amount(db, item) for item in reservations)
    if active_pick_total and not payload.physical_return_acknowledged:
        db.rollback()
        raise HTTPException(409, "Acknowledge the physical return/unpick process before cancelling picked stock")
    try:
        for reservation in reservations:
            active = _read_pick_amount(db, reservation)
            if active:
                pick_events = db.scalars(select(SalesPickEvent).where(
                    SalesPickEvent.reservation_id == reservation.id,
                    SalesPickEvent.action == "PICK",
                ).order_by(SalesPickEvent.id)).all()
                for pick_event in pick_events:
                    reversed_amount = int(db.scalar(select(func.coalesce(func.sum(SalesPickEvent.quantity_delta), 0)).where(
                        SalesPickEvent.reverses_event_id == pick_event.id,
                    )) or 0)
                    remaining_from_event = pick_event.quantity_delta + reversed_amount
                    if remaining_from_event <= 0:
                        continue
                    reverse_id = f"{payload.client_operation_id}:{pick_event.id}"
                    undo = SalesPickEvent(
                        order_id=order.id,
                        reservation_id=reservation.id,
                        quantity_delta=-remaining_from_event,
                        action="UNDO",
                        reverses_event_id=pick_event.id,
                        carton_id=reservation.carton_id,
                        client_event_id=reverse_id[:120],
                        payload_hash=hashlib.sha256(reverse_id.encode()).hexdigest(),
                        source="WEB",
                        actor_user_id=_actor(request).id,
                        actor_name=_actor(request).username,
                        reason=payload.reason.strip(),
                    )
                    db.add(undo)
                    db.flush()
                    _audit(
                        db, order, request, "PICK_UNDONE_FOR_CANCELLATION",
                        line_id=reservation.order_line_id,
                        reservation_id=reservation.id,
                        pick_event_id=undo.id,
                        carton_id=reservation.carton_id,
                        quantity_delta=-remaining_from_event,
                        reason=payload.reason.strip(),
                        operation_id=payload.client_operation_id,
                    )
            reservation.status = "CANCELLED"
        before = {"status": order.status, "version": order.version}
        order.status = "CANCELLED"
        order.version += 1
        order.updated_by = _actor(request).id
        order.updated_at = utcnow()
        _audit(
            db, order, request, "ORDER_CANCELLED", before=before,
            after={"status": order.status, "version": order.version},
            reason=payload.reason.strip(),
            operation_id=payload.client_operation_id,
        )
        _save_operation(db, order, "CANCEL", payload.client_operation_id, digest)
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Cancellation could not be saved; refresh and retry.") from exc
    return _order_detail(db, order.id)


@router.get("/api/v1/sales/orders/{order_id}/events")
def sales_order_events(order_id: int, db: Session = Depends(get_db)):
    if db.get(SalesOrder, order_id) is None:
        raise HTTPException(404, "Sales order not found")
    events = db.scalars(select(SalesOrderEvent).where(
        SalesOrderEvent.order_id == order_id,
    ).order_by(SalesOrderEvent.created_at.desc(), SalesOrderEvent.id.desc()).limit(500)).all()
    return [{
        "id": event.id,
        "action": event.action,
        "order_line_id": event.order_line_id,
        "reservation_id": event.reservation_id,
        "pick_event_id": event.pick_event_id,
        "carton_id": event.carton_id,
        "quantity_delta": event.quantity_delta,
        "before": json.loads(event.before_json),
        "after": json.loads(event.after_json),
        "actor": event.actor_name or None,
        "source": event.source,
        "device_id": event.device_id or None,
        "reason": event.reason,
        "operation_id": event.operation_id,
        "created_at": event.created_at.isoformat(),
    } for event in events]


def _match_products(db: Session, extraction: dict[str, Any]) -> dict[str, Any]:
    products = db.scalars(select(Product).where(Product.active.is_(True))).all()
    by_name: dict[str, list[Product]] = {}
    by_code: dict[str, list[Product]] = {}
    for product in products:
        by_name.setdefault(product.name.casefold().strip(), []).append(product)
        by_code.setdefault(product.code.casefold().strip(), []).append(product)
    result = dict(extraction)
    lines = []
    for raw in extraction.get("lines", []):
        candidates = by_code.get(str(raw.get("product_code") or "").casefold().strip(), [])
        if not candidates:
            candidates = by_name.get(str(raw.get("product_name") or "").casefold().strip(), [])
        line = dict(raw)
        line["product_candidates"] = [
            {"id": item.id, "code": item.code, "name": item.name, "pack": item.pack}
            for item in candidates
        ]
        line["suggested_product_id"] = candidates[0].id if len(candidates) == 1 else None
        line["match_status"] = (
            "EXACT" if len(candidates) == 1 else ("AMBIGUOUS" if candidates else "UNRESOLVED")
        )
        lines.append(line)
    result["lines"] = lines
    return result


@router.get("/api/v1/sales/product-matches")
def sales_product_matches(
    query: str = Query(min_length=2, max_length=120),
    db: Session = Depends(get_db),
):
    term = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    if len(term) < 2:
        raise HTTPException(422, "Enter at least two product-name or product-code characters")
    products = db.scalars(select(Product).where(
        Product.active.is_(True),
        or_(
            Product.name.ilike(f"%{term}%", escape="\\"),
            Product.code.ilike(f"%{term}%", escape="\\"),
        ),
    ).order_by(Product.name, Product.id).limit(20)).all()
    return [
        {"id": item.id, "code": item.code, "name": item.name, "pack": item.pack}
        for item in products
    ]


async def _extract_and_match_delivery_challan(data: bytes, filename: str, db: Session) -> dict[str, Any]:
    try:
        extraction = await run_in_threadpool(extract_delivery_challan, data, filename)
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, "Could not extract the delivery challan. Verify the file and enter the details manually.") from exc
    return _match_products(db, extraction)


def _safe_original_filename(filename: str) -> str:
    name = Path(filename).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:240] or "delivery-challan"


@router.post("/api/v1/sales/documents/extract", status_code=201)
async def extract_sales_document(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    filename = _safe_original_filename(file.filename or "")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise HTTPException(415, "Upload a PDF, PNG or JPEG delivery challan")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Delivery challan exceeds the 20 MB limit")
    content_hash = hashlib.sha256(data).hexdigest()
    existing = db.scalar(select(SalesDocumentIntake).where(
        SalesDocumentIntake.content_hash == content_hash,
    ))
    if existing:
        if (
            existing.status == "REVIEW_REQUIRED"
            and existing.order_id is None
            and existing.review_json in {"", "{}"}
            and existing.parser_version != PARSER_VERSION
        ):
            extraction = await _extract_and_match_delivery_challan(
                data,
                existing.original_filename,
                db,
            )
            db.execute(update(SalesDocumentIntake).where(
                SalesDocumentIntake.id == existing.id,
                SalesDocumentIntake.status == "REVIEW_REQUIRED",
                SalesDocumentIntake.order_id.is_(None),
                SalesDocumentIntake.review_json.in_(("", "{}")),
                SalesDocumentIntake.parser_version != PARSER_VERSION,
            ).values(
                parser_version=PARSER_VERSION,
                extracted_json=_json(extraction),
                updated_at=utcnow(),
            ))
            db.commit()
            db.refresh(existing)
        return {
            "intake_id": existing.id,
            "status": existing.status,
            "order_id": existing.order_id,
            "duplicate": True,
            "extraction": json.loads(existing.extracted_json),
        }
    extraction = await _extract_and_match_delivery_challan(data, filename, db)
    storage_name = f"{secrets.token_hex(20)}{suffix}"
    UPLOAD_DIRECTORY.mkdir(parents=True, exist_ok=True)
    destination = private_upload_path(storage_name)
    try:
        destination.write_bytes(data)
        intake = SalesDocumentIntake(
            original_filename=filename,
            storage_name=storage_name,
            content_hash=content_hash,
            mime_type=file.content_type or "application/octet-stream",
            byte_size=len(data),
            parser_version=PARSER_VERSION,
            status="REVIEW_REQUIRED",
            extracted_json=_json(extraction),
            uploaded_by=_actor(request).id,
        )
        db.add(intake)
        db.commit()
    except IntegrityError:
        db.rollback()
        destination.unlink(missing_ok=True)
        duplicate = db.scalar(select(SalesDocumentIntake).where(
            SalesDocumentIntake.content_hash == content_hash,
        ))
        if duplicate:
            return {
                "intake_id": duplicate.id,
                "status": duplicate.status,
                "order_id": duplicate.order_id,
                "duplicate": True,
                "extraction": json.loads(duplicate.extracted_json),
            }
        raise HTTPException(409, "Document was uploaded concurrently; retry the request")
    except OSError as exc:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise HTTPException(500, "Private document storage is unavailable") from exc
    return {
        "intake_id": intake.id,
        "status": intake.status,
        "order_id": None,
        "duplicate": False,
        "extraction": extraction,
    }


@router.post("/api/v1/sales/documents/{intake_id}/review", status_code=201)
def review_sales_document(
    intake_id: int,
    payload: SalesDocumentReview,
    request: Request,
    db: Session = Depends(get_db),
):
    intake = db.get(SalesDocumentIntake, intake_id)
    if intake is None:
        raise HTTPException(404, "Uploaded delivery challan not found")
    digest = _payload_hash(payload)
    replay = _operation(db, intake.order_id or 0, "REVIEW", payload.client_operation_id, digest) if intake.order_id else None
    if replay and intake.order_id:
        return _order_detail(db, intake.order_id)
    if intake.order_id:
        raise HTTPException(409, "This uploaded challan already has a canonical sales order")
    supporting_ids = payload.supporting_intake_ids
    if intake_id in supporting_ids or len(set(supporting_ids)) != len(supporting_ids):
        raise HTTPException(422, "Supporting uploads must be unique and cannot include the primary challan")
    supporting_intakes = []
    if supporting_ids:
        supporting_intakes = db.scalars(select(SalesDocumentIntake).where(
            SalesDocumentIntake.id.in_(supporting_ids),
        )).all()
        if len(supporting_intakes) != len(supporting_ids):
            raise HTTPException(404, "One or more supporting uploads could not be found")
        if any(
            item.status != "REVIEW_REQUIRED"
            or item.order_id is not None
            or item.review_json not in {"", "{}"}
            for item in supporting_intakes
        ):
            raise HTTPException(409, "A supporting upload has already been reviewed or linked to an order")
    all_intakes = [intake, *supporting_intakes]
    extracted_numbers = {
        str(json.loads(item.extracted_json).get("document_number") or "").strip().casefold()
        for item in all_intakes
    } - {""}
    if len(extracted_numbers) > 1:
        raise HTTPException(422, "Supporting uploads must belong to the same challan number")
    raw_extraction = json.loads(intake.extracted_json)
    order_payload = SalesOrderCreate(
        document_number=payload.document_number or raw_extraction.get("document_number") or None,
        order_number=payload.order_number,
        customer_id=payload.customer_id,
        customer_name=payload.party_name or raw_extraction.get("party_name") or "",
        document_date=payload.document_date,
        warehouse_id=payload.warehouse_id,
        allocation_strategy=payload.allocation_strategy,
        source_type="OCR",
        reference=payload.reference,
        remarks=payload.remarks,
        lines=[
            {
                "product_id": line.product_id,
                "quantity": line.quantity,
                "batch_constraint": line.batch_constraint,
                "hsn_snapshot": line.hsn_snapshot,
                "mrp_paise": line.mrp_paise,
                "rate_paise": line.rate_paise,
                "discount_bps": line.discount_bps,
                "cgst_bps": line.cgst_bps,
                "sgst_bps": line.sgst_bps,
                "hsn_snapshot": line.hsn_snapshot,
                "mrp_paise": line.mrp_paise,
                "rate_paise": line.rate_paise,
                "discount_bps": line.discount_bps,
                "cgst_bps": line.cgst_bps,
                "sgst_bps": line.sgst_bps,
            }
            for line in payload.lines
        ],
    )
    order = _write_draft(
        db, order_payload, request,
        source_document_id=intake.id,
        source_type="OCR",
        allow_document_party=True,
    )
    intake.order_id = order.id
    intake.status = "REVIEWED"
    intake.review_json = _json({
        "client_operation_id": payload.client_operation_id,
        "document_number": order.document_number,
        "document_date": payload.document_date,
        "customer_id": payload.customer_id,
        "party_name": order.customer_name,
        "lines": [line.model_dump(mode="json") for line in payload.lines],
    })
    for supporting in supporting_intakes:
        supporting.order_id = order.id
        supporting.status = "REVIEWED"
        supporting.review_json = _json({
            "client_operation_id": payload.client_operation_id,
            "linked_intake_id": intake.id,
            "document_number": order.document_number,
            "supporting_upload": True,
        })
    try:
        db.flush()
        _save_operation(db, order, "REVIEW", payload.client_operation_id, digest)
        _audit(
            db, order, request, "OCR_REVIEW_CONFIRMED",
            after={
                "intake_id": intake.id,
                "supporting_intake_ids": supporting_ids,
                "line_count": len(payload.lines),
            },
            operation_id=payload.client_operation_id, source="OCR",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This challan was reviewed concurrently; reload its draft") from exc
    return _order_detail(db, order.id)


@router.get("/api/v1/sales/documents/{intake_id}/file")
def download_sales_document(intake_id: int, db: Session = Depends(get_db)):
    intake = db.get(SalesDocumentIntake, intake_id)
    if intake is None:
        raise HTTPException(404, "Uploaded delivery challan not found")
    path = private_upload_path(intake.storage_name)
    if not path.is_file():
        raise HTTPException(404, "The private source document is unavailable")
    return FileResponse(
        path,
        media_type=intake.mime_type,
        filename=intake.original_filename,
        content_disposition_type="inline",
    )


@router.get("/api/v1/sales/orders/{order_id}/document.pdf")
def download_sales_order_pdf(order_id: int, db: Session = Depends(get_db)):
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    details = _order_detail(db, order_id)
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    y = 52
    page.insert_text((42, y), "CARE FORMULATION LABS PVT. LTD.", fontsize=16, fontname="helv")
    y += 24
    page.insert_text((42, y), "DELIVERY CHALLAN", fontsize=13, fontname="helv")
    y += 22
    header = [
        f"DC Number: {details['document_number']}",
        f"Order ID: {details['order_number']}",
        f"Date: {details['document_date'] or '—'}",
        f"Party: {details['customer_name']}",
        f"Address: {details['customer_address'] or '—'}",
    ]
    for text in header:
        page.insert_text((42, y), text[:140], fontsize=10, fontname="helv")
        y += 16
    y += 12
    page.insert_text((42, y), "No.  Product / SKU  Batch  Expiry  Required  Pack", fontsize=9, fontname="helv")
    y += 14
    for line in details["lines"]:
        for allocation in line["allocations"] or [None]:
            product = line["product"][:34]
            batch = allocation["batch"] if allocation else (line["batch_constraint"] or "—")
            expiry = allocation["expiry_date"] if allocation else "—"
            quantity = allocation["quantity"] if allocation else line["quantity"]
            values = f"{line['line_number']}. {product}  {batch}  {expiry}  {quantity}  {line['pack'] or '—'}"
            if y > 790:
                page = document.new_page(width=595, height=842)
                y = 52
            page.insert_text((42, y), values[:130], fontsize=8, fontname="helv")
            y += 14
    y += 20
    page.insert_text((42, y), f"Status: {details['status']}    Allocation: {details['allocation_strategy']}", fontsize=9, fontname="helv")
    output = document.tobytes()
    document.close()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", order.document_number or order.order_number).strip("-")
    return StreamingResponse(
        iter([output]),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name or "delivery-challan"}.pdf"'},
    )


def _build_invoice_snapshot(db: Session, order: SalesOrder) -> dict[str, Any]:
    lines = db.scalars(select(SalesOrderLine).where(
        SalesOrderLine.order_id == order.id,
    ).order_by(SalesOrderLine.line_number)).all()
    reservations = db.scalars(select(StockReservation).join(
        SalesOrderLine, SalesOrderLine.id == StockReservation.order_line_id,
    ).where(SalesOrderLine.order_id == order.id)).all()
    quantity_by_line: dict[int, int] = {}
    for reservation in reservations:
        quantity_by_line[reservation.order_line_id] = quantity_by_line.get(reservation.order_line_id, 0) + reservation.quantity
    invoice_lines = []
    subtotal = tax_total = grand_total = 0
    for line in lines:
        quantity = quantity_by_line.get(line.id, 0)
        if quantity and line.rate_paise <= 0:
            raise HTTPException(422, f"Challan rate is missing for {line.product_name_snapshot}; correct the uploaded challan review before billing")
        gross = quantity * line.rate_paise
        discount = (gross * line.discount_bps + 5000) // 10000
        taxable = gross - discount
        cgst = (taxable * line.cgst_bps + 5000) // 10000
        sgst = (taxable * line.sgst_bps + 5000) // 10000
        amount = taxable + cgst + sgst
        subtotal += taxable
        tax_total += cgst + sgst
        grand_total += amount
        invoice_lines.append({
            "order_line_id": line.id,
            "line_number": line.line_number,
            "product": line.product_name_snapshot,
            "pack": line.pack_snapshot,
            "hsn": line.hsn_snapshot,
            "batch": line.batch_constraint or "",
            "requested_quantity": line.quantity,
            "actual_quantity": quantity,
            "shortage_quantity": max(0, line.quantity - quantity),
            "mrp_paise": line.mrp_paise,
            "rate_paise": line.rate_paise,
            "discount_bps": line.discount_bps,
            "cgst_bps": line.cgst_bps,
            "sgst_bps": line.sgst_bps,
            "gross_paise": gross,
            "discount_paise": discount,
            "taxable_paise": taxable,
            "cgst_paise": cgst,
            "sgst_paise": sgst,
            "amount_paise": amount,
        })
    return {
        "document_number": order.document_number or order.order_number,
        "document_date": order.document_date.isoformat() if order.document_date else "",
        "customer": order.customer_name,
        "customer_address": order.customer_address_snapshot,
        "requested_quantity": sum(item.quantity for item in lines),
        "fulfilled_quantity": sum(item["actual_quantity"] for item in invoice_lines),
        "shortage_quantity": sum(item["shortage_quantity"] for item in invoice_lines),
        "subtotal_paise": subtotal,
        "tax_total_paise": tax_total,
        "grand_total_paise": grand_total,
        "lines": invoice_lines,
    }


@router.post("/api/v1/sales/orders/{order_id}/invoice")
def issue_sales_invoice(
    order_id: int,
    payload: SalesInvoiceIssueInput,
    request: Request,
    db: Session = Depends(get_db),
):
    order = _lock_order(db, order_id)
    digest = _payload_hash(payload)
    replay = _operation(db, order.id, "ISSUE_INVOICE", payload.client_operation_id, digest)
    if replay:
        db.rollback()
        return {"order": _order_detail(db, order.id), "invoice": json.loads(order.invoice_snapshot_json)}
    if order.version != payload.expected_order_version:
        db.rollback()
        raise HTTPException(409, "Order changed since it was opened; refresh before issuing the bill")
    if order.status not in {"PICKED", "DISPATCHED"}:
        db.rollback()
        raise HTTPException(409, "Handheld pick must be submitted before accounting can issue an invoice")
    if order.billing_status == "ISSUED":
        db.rollback()
        raise HTTPException(409, "An invoice has already been issued for this order")
    invoice_number = payload.invoice_number.strip()
    other = db.scalar(select(SalesOrder.id).where(
        SalesOrder.invoice_number == invoice_number,
        SalesOrder.id != order.id,
    ))
    if other:
        db.rollback()
        raise HTTPException(409, "Invoice number is already assigned to another order")
    invoice = _build_invoice_snapshot(db, order)
    invoice.update({"invoice_number": invoice_number, "issued_at": utcnow().isoformat()})
    before = {"billing_status": order.billing_status, "invoice_number": order.invoice_number}
    order.billing_status = "ISSUED"
    order.invoice_number = invoice_number
    order.invoice_snapshot_json = _json(invoice)
    order.billed_by = _actor(request).username
    order.billed_at = utcnow()
    order.version += 1
    order.updated_by = _actor(request).id
    order.updated_at = utcnow()
    _audit(db, order, request, "SALES_INVOICE_ISSUED", before=before,
           after={"billing_status": "ISSUED", "invoice_number": invoice_number,
                  "grand_total_paise": invoice["grand_total_paise"]},
           reason="Accountant issued invoice from challan values and handheld counts",
           operation_id=payload.client_operation_id)
    _save_operation(db, order, "ISSUE_INVOICE", payload.client_operation_id, digest)
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise HTTPException(409, "Invoice could not be saved; reload the order before retrying") from exc
    return {"order": _order_detail(db, order.id), "invoice": invoice}


@router.get("/api/v1/sales/orders/{order_id}/invoice.pdf")
def download_sales_invoice_pdf(order_id: int, db: Session = Depends(get_db)):
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "Sales order not found")
    if order.billing_status != "ISSUED" or order.invoice_snapshot_json == "{}":
        raise HTTPException(409, "Accountant has not issued this invoice yet")
    invoice = json.loads(order.invoice_snapshot_json)
    document = fitz.open()
    page = document.new_page(width=842, height=595)
    y = 34
    for value in (
        "CARE FORMULATION LABS PRIVATE LIMITED",
        "KHASRA NO.42/20/3,21/54/1, PLOT NO. 20/21/01, BLK-C, DHATURI INDUSTRIAL ESTATE, SONIPAT, HARYANA-131039",
        "CIN U24100DL2010PTC210765  |  Phone 011-47878729  |  GSTIN 06AAECC3106E1ZB",
        "PAN AAECC3106E  |  Email cfllabs@gmail.com  |  www.careformulationlabs.com",
        "D.L. WLF20B2024HR000545 & WLF21B2024HR000547",
        f"TAX INVOICE {invoice['invoice_number']}     Challan {invoice['document_number']}     Date {invoice['document_date']}",
        f"Party: {invoice['customer']}    {invoice['customer_address']}",
        "S.No Product / HSN / Batch                   Qty     MRP    Rate    Dis   CGST% CGSTamt   SGST% SGSTamt   Taxable    Amount",
    ):
        page.insert_text((28, y), value[:155], fontsize=9 if y < 100 else 8, fontname="helv")
        y += 16
    for line in invoice["lines"]:
        product = f"{line['line_number']}. {line['product'][:24]} / {line['hsn'][:10]} / {line['batch'][:10]}"
        values = (f"{product:<43} {line['actual_quantity']:>4} {line['mrp_paise']/100:>7.2f} "
                  f"{line['rate_paise']/100:>7.2f} {line['discount_paise']/100:>6.2f} "
                  f"{line['cgst_bps']/100:>5.2f} {line['cgst_paise']/100:>7.2f} "
                  f"{line['sgst_bps']/100:>5.2f} {line['sgst_paise']/100:>7.2f} "
                  f"{line['taxable_paise']/100:>9.2f} {line['amount_paise']/100:>9.2f}")
        if y > 535:
            page = document.new_page(width=842, height=595)
            y = 38
        page.insert_text((28, y), values[:155], fontsize=7.4, fontname="cour")
        y += 14
    y += 12
    for value in (
        f"Requested {invoice['requested_quantity']}    Supplied {invoice['fulfilled_quantity']}    Shortage {invoice['shortage_quantity']}",
        f"Taxable value INR {invoice['subtotal_paise']/100:.2f}    GST INR {invoice['tax_total_paise']/100:.2f}    GRAND TOTAL INR {invoice['grand_total_paise']/100:.2f}",
        "Bank: CENTRAL BANK OF INDIA, BHAGIRATH PLACE DELHI-6   A/c 3156435830   IFSC CBIN0280287",
        "Terms: Goods once sold will not be taken back. Interest @18% p.a. on overdue payments. Subject to Delhi jurisdiction.",
        f"Bill issued by {order.billed_by}    This invoice reflects the handheld confirmed quantity.",
    ):
        page.insert_text((28, y), value, fontsize=9, fontname="helv")
        y += 16
    output = document.tobytes()
    document.close()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", invoice["invoice_number"]).strip("-")
    return StreamingResponse(iter([output]), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{name or "sales-invoice"}.pdf"'})
