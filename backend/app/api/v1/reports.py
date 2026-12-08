"""Read-only, database-backed warehouse reports."""
import csv
import io
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.database.session import get_db
from app.models import (
    Batch,
    CartonLocationMovement,
    DispatchRecord,
    Document,
    GrnCarton,
    GrnLineItem,
    LabelPrintEvent,
    LedgerMovement,
    LocationMovement,
    Product,
    ReceivingVariance,
    RfidTag,
    SalesOrder,
    SalesOrderLine,
    WarehouseLocation,
)


router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
PageFormat = Literal["json", "csv"]

# These are intentionally limited to facts represented by persisted fields. In
# particular, sales order lines contain no price/amount and RFID tags are not
# reader scans.
REPORT_CAPABILITIES = {
    "supported_reports": {
        "inventory": ["batch on-hand quantity", "quality status", "product and batch identifiers"],
        "expiry": ["stored batch expiry date", "batch on-hand quantity"],
        "low-stock": [
            "sum of batch quantities",
            "stored minimum-stock and reorder values; low-stock uses the reorder level",
        ],
        "inward": ["purchase invoice and GRN status", "expected and verified line quantities"],
        "dispatches": ["sales order status", "dispatch records", "ordered line quantities"],
        "stock-movements": ["stock ledger transaction quantity and movement type"],
        "location-movements": ["recorded location movement quantity and endpoints"],
        "carton-movements": ["recorded carton, reason, and locations"],
        "variances": ["recorded receiving expected, actual, and variance quantities"],
        "rfid-tags": ["persisted RFID tag identity and status"],
        "label-prints": ["persisted label print job status and request flags"],
    },
    "unsupported_metrics": {
        "sales_revenue_and_margin": "Sales order lines do not store sales prices or line amounts.",
        "live_rfid_reads": "The database stores RFID tag identities, not hardware reader scan events.",
        "cycle_count_variance": "No physical cycle-count records are stored; variance records are receiving variances.",
    },
}


def _validate_date_range(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Start date must not be after end date")


def _datetime_bounds(statement, column, date_from: date | None, date_to: date | None):
    _validate_date_range(date_from, date_to)
    if date_from:
        statement = statement.where(
            column >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        )
    if date_to:
        statement = statement.where(
            column < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=timezone.utc)
        )
    return statement


def _safe_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    # Spreadsheet applications may ignore leading whitespace/control
    # characters before interpreting a formula.
    candidate = text.lstrip(" \t\r\n")
    if text[:1] in {"\t", "\r"} or candidate[:1] in {"=", "+", "-", "@"}:
        return "'" + text
    return text


def _page(
    db: Session,
    statement,
    *,
    page: int,
    page_size: int,
    output_format: PageFormat,
    filename: str,
    columns: tuple[str, ...],
):
    total = int(
        db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    )
    rows = [
        dict(row)
        for row in db.execute(
            statement.offset((page - 1) * page_size).limit(page_size)
        ).mappings().all()
    ]
    if output_format == "csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(_safe_csv_cell(row.get(column)) for column in columns)
        return Response(
            content=stream.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Total-Count": str(total),
                "X-Page": str(page),
                "X-Page-Size": str(page_size),
            },
        )
    return {"items": rows, "total": total, "page": page, "page_size": page_size}


@router.get("/capabilities")
def report_capabilities():
    """Describe available database-backed reports and explicitly unavailable metrics."""
    return REPORT_CAPABILITIES


@router.get("/inventory")
def inventory_report(
    product_id: int | None = Query(default=None, ge=1),
    q: str = Query(default="", max_length=120),
    quality_status: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    statement = select(
        Batch.id.label("batch_id"),
        Product.id.label("product_id"),
        Product.code.label("product_code"),
        Product.name.label("product_name"),
        Batch.batch_number,
        Batch.expiry_date,
        Batch.quantity.label("on_hand_quantity"),
        Batch.quality_status,
        Batch.location,
    ).join(Product, Product.id == Batch.product_id)
    if product_id is not None:
        statement = statement.where(Product.id == product_id)
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(Product.code.ilike(term), Product.name.ilike(term), Batch.batch_number.ilike(term))
        )
    if quality_status:
        statement = statement.where(Batch.quality_status == quality_status.upper())
    statement = statement.order_by(Product.name, Batch.expiry_date, Batch.id)
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="inventory-report.csv",
        columns=("batch_id", "product_id", "product_code", "product_name", "batch_number",
                 "expiry_date", "on_hand_quantity", "quality_status", "location"),
    )


@router.get("/expiry")
def expiry_report(
    date_from: date | None = None,
    date_to: date | None = None,
    product_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    statement = select(
        Batch.id.label("batch_id"),
        Product.id.label("product_id"),
        Product.code.label("product_code"),
        Product.name.label("product_name"),
        Batch.batch_number,
        Batch.expiry_date,
        Batch.quantity.label("on_hand_quantity"),
        Batch.quality_status,
    ).join(Product, Product.id == Batch.product_id)
    if date_from:
        statement = statement.where(Batch.expiry_date >= date_from)
    if date_to:
        statement = statement.where(Batch.expiry_date <= date_to)
    if product_id is not None:
        statement = statement.where(Product.id == product_id)
    statement = statement.order_by(Batch.expiry_date, Product.name, Batch.id)
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="expiry-report.csv",
        columns=("batch_id", "product_id", "product_code", "product_name", "batch_number",
                 "expiry_date", "on_hand_quantity", "quality_status"),
    )


@router.get("/low-stock")
def low_stock_report(
    product_id: int | None = Query(default=None, ge=1),
    q: str = Query(default="", max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    on_hand = func.coalesce(func.sum(Batch.quantity), 0)
    threshold = Product.reorder_level
    statement = (
        select(
            Product.id.label("product_id"),
            Product.code.label("product_code"),
            Product.name.label("product_name"),
            Product.unit,
            Product.minimum_stock,
            Product.reorder_level,
            threshold.label("reorder_threshold"),
            on_hand.label("on_hand_quantity"),
        )
        .outerjoin(Batch, Batch.product_id == Product.id)
        .group_by(Product.id)
        .having(and_(threshold > 0, on_hand < threshold))
    )
    if product_id is not None:
        statement = statement.where(Product.id == product_id)
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(or_(Product.code.ilike(term), Product.name.ilike(term)))
    statement = statement.order_by(Product.name, Product.id)
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="low-stock-report.csv",
        columns=("product_id", "product_code", "product_name", "unit", "minimum_stock",
                 "reorder_level", "reorder_threshold", "on_hand_quantity"),
    )


@router.get("/inward")
def inward_report(
    q: str = Query(default="", max_length=120),
    status: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    line_totals = (
        select(
            GrnLineItem.document_id.label("document_id"),
            func.count(GrnLineItem.id).label("line_count"),
            func.sum(GrnLineItem.expected_quantity).label("expected_quantity"),
            func.count(GrnLineItem.verified_quantity).label("verified_line_count"),
            func.sum(GrnLineItem.verified_quantity).label("verified_quantity"),
        )
        .group_by(GrnLineItem.document_id)
        .subquery()
    )
    statement = (
        select(
            Document.id.label("document_id"),
            Document.document_type,
            Document.invoice_number,
            Document.invoice_date,
            Document.party_name,
            Document.status,
            Document.total_paise.label("invoice_total_paise"),
            Document.expected_cartons,
            line_totals.c.line_count,
            line_totals.c.expected_quantity,
            case(
                (line_totals.c.verified_line_count > 0, line_totals.c.verified_quantity),
                else_=None,
            ).label("verified_quantity"),
            Document.created_at,
        )
        .outerjoin(line_totals, line_totals.c.document_id == Document.id)
        .where(Document.document_type == "PURCHASE_INVOICE")
    )
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(Document.invoice_number.ilike(term), Document.party_name.ilike(term))
        )
    if status:
        statement = statement.where(Document.status == status.upper())
    statement = statement.order_by(Document.created_at.desc(), Document.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="inward-report.csv",
        columns=("document_id", "document_type", "invoice_number", "invoice_date", "party_name",
                 "status", "invoice_total_paise", "expected_cartons", "line_count",
                 "expected_quantity", "verified_quantity", "created_at"),
    )


@router.get("/dispatches")
def dispatch_report(
    q: str = Query(default="", max_length=120),
    status: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    line_totals = (
        select(
            SalesOrderLine.order_id.label("order_id"),
            func.count(SalesOrderLine.id).label("line_count"),
            func.sum(SalesOrderLine.quantity).label("ordered_quantity"),
        )
        .group_by(SalesOrderLine.order_id)
        .subquery()
    )
    statement = (
        select(
            SalesOrder.id.label("order_id"),
            SalesOrder.order_number,
            SalesOrder.document_number,
            SalesOrder.customer_name,
            SalesOrder.status.label("order_status"),
            SalesOrder.document_date,
            DispatchRecord.dispatch_number,
            DispatchRecord.status.label("dispatch_status"),
            DispatchRecord.dispatched_by,
            DispatchRecord.created_at.label("dispatched_at"),
            line_totals.c.line_count,
            line_totals.c.ordered_quantity,
        )
        .outerjoin(DispatchRecord, DispatchRecord.order_id == SalesOrder.id)
        .outerjoin(line_totals, line_totals.c.order_id == SalesOrder.id)
    )
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(SalesOrder.order_number.ilike(term),
                SalesOrder.document_number.ilike(term),
                SalesOrder.customer_name.ilike(term),
                DispatchRecord.dispatch_number.ilike(term))
        )
    if status:
        statement = statement.where(SalesOrder.status == status.upper())
    if date_from:
        statement = statement.where(
            DispatchRecord.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        )
    if date_to:
        statement = statement.where(
            DispatchRecord.created_at < datetime.combine(
                date_to + timedelta(days=1), time.min, tzinfo=timezone.utc
            )
        )
    statement = statement.order_by(SalesOrder.created_at.desc(), SalesOrder.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="dispatch-report.csv",
        columns=("order_id", "order_number", "document_number", "customer_name", "order_status",
                 "document_date", "dispatch_number", "dispatch_status", "dispatched_by",
                 "dispatched_at", "line_count", "ordered_quantity"),
    )


@router.get("/stock-movements")
def stock_movement_report(
    movement_type: str | None = Query(default=None, min_length=1, max_length=32, pattern="^[A-Za-z_]+$"),
    q: str = Query(default="", max_length=120),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    statement = (
        select(
            LedgerMovement.id,
            LedgerMovement.transaction_id,
            LedgerMovement.movement_type,
            LedgerMovement.quantity,
            LedgerMovement.reference,
            LedgerMovement.reason,
            Product.id.label("product_id"),
            Product.code.label("product_code"),
            Product.name.label("product_name"),
            Batch.id.label("batch_id"),
            Batch.batch_number,
            LedgerMovement.created_at,
        )
        .join(Product, Product.id == LedgerMovement.product_id)
        .join(Batch, Batch.id == LedgerMovement.batch_id)
    )
    if movement_type:
        statement = statement.where(LedgerMovement.movement_type == movement_type.upper())
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(LedgerMovement.transaction_id.ilike(term),
                LedgerMovement.reference.ilike(term),
                Product.code.ilike(term),
                Product.name.ilike(term),
                Batch.batch_number.ilike(term))
        )
    statement = _datetime_bounds(statement, LedgerMovement.created_at, date_from, date_to)
    statement = statement.order_by(LedgerMovement.created_at.desc(), LedgerMovement.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="stock-movements-report.csv",
        columns=("id", "transaction_id", "movement_type", "quantity", "reference", "reason",
                 "product_id", "product_code", "product_name", "batch_id", "batch_number",
                 "created_at"),
    )


@router.get("/location-movements")
def location_movement_report(
    movement_type: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    q: str = Query(default="", max_length=120),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    source_location = aliased(WarehouseLocation)
    destination_location = aliased(WarehouseLocation)
    statement = (
        select(
            LocationMovement.id,
            LocationMovement.movement_type,
            LocationMovement.quantity,
            LocationMovement.reference,
            LocationMovement.reason,
            LocationMovement.created_by,
            Product.id.label("product_id"),
            Product.code.label("product_code"),
            Product.name.label("product_name"),
            Batch.id.label("batch_id"),
            Batch.batch_number,
            source_location.code.label("from_location"),
            destination_location.code.label("to_location"),
            LocationMovement.created_at,
        )
        .join(Batch, Batch.id == LocationMovement.batch_id)
        .join(Product, Product.id == Batch.product_id)
        .outerjoin(source_location, source_location.id == LocationMovement.from_location_id)
        .outerjoin(destination_location, destination_location.id == LocationMovement.to_location_id)
    )
    if movement_type:
        statement = statement.where(LocationMovement.movement_type == movement_type.upper())
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(LocationMovement.reference.ilike(term), Product.code.ilike(term),
                Product.name.ilike(term), Batch.batch_number.ilike(term),
                source_location.code.ilike(term), destination_location.code.ilike(term))
        )
    statement = _datetime_bounds(statement, LocationMovement.created_at, date_from, date_to)
    statement = statement.order_by(LocationMovement.created_at.desc(), LocationMovement.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="location-movements-report.csv",
        columns=("id", "movement_type", "quantity", "reference", "reason", "created_by",
                 "product_id", "product_code", "product_name", "batch_id", "batch_number",
                 "from_location", "to_location", "created_at"),
    )


@router.get("/carton-movements")
def carton_movement_report(
    q: str = Query(default="", max_length=120),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    source_location = aliased(WarehouseLocation)
    destination_location = aliased(WarehouseLocation)
    statement = (
        select(
            CartonLocationMovement.id,
            GrnCarton.id.label("carton_id"),
            GrnCarton.carton_code,
            CartonLocationMovement.reason,
            CartonLocationMovement.created_by,
            source_location.code.label("from_location"),
            destination_location.code.label("to_location"),
            CartonLocationMovement.created_at,
        )
        .join(GrnCarton, GrnCarton.id == CartonLocationMovement.carton_id)
        .outerjoin(source_location, source_location.id == CartonLocationMovement.from_location_id)
        .join(destination_location, destination_location.id == CartonLocationMovement.to_location_id)
    )
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(GrnCarton.carton_code.ilike(term), CartonLocationMovement.reason.ilike(term),
                source_location.code.ilike(term), destination_location.code.ilike(term))
        )
    statement = _datetime_bounds(statement, CartonLocationMovement.created_at, date_from, date_to)
    statement = statement.order_by(
        CartonLocationMovement.created_at.desc(), CartonLocationMovement.id.desc()
    )
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="carton-movements-report.csv",
        columns=("id", "carton_id", "carton_code", "reason", "created_by",
                 "from_location", "to_location", "created_at"),
    )


@router.get("/variances")
def variance_report(
    variance_type: Literal["SHORTAGE", "EXCESS"] | None = None,
    status: Literal["OPEN", "UNDER_REVIEW", "RESOLVED"] | None = None,
    q: str = Query(default="", max_length=120),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    statement = (
        select(
            ReceivingVariance.id,
            ReceivingVariance.document_id,
            Document.invoice_number,
            Document.party_name,
            ReceivingVariance.grn_line_id,
            Product.id.label("product_id"),
            Product.code.label("product_code"),
            Product.name.label("product_name"),
            Batch.batch_number,
            GrnCarton.carton_code,
            ReceivingVariance.expected_quantity,
            ReceivingVariance.actual_quantity,
            ReceivingVariance.variance_quantity,
            ReceivingVariance.variance_type,
            ReceivingVariance.status,
            ReceivingVariance.reason,
            ReceivingVariance.verified_by,
            ReceivingVariance.detected_at,
            ReceivingVariance.resolved_by,
            ReceivingVariance.resolved_at,
            ReceivingVariance.resolution_remarks,
        )
        .join(Document, Document.id == ReceivingVariance.document_id)
        .join(GrnLineItem, GrnLineItem.id == ReceivingVariance.grn_line_id)
        .join(Product, Product.id == GrnLineItem.product_id)
        .join(Batch, Batch.id == GrnLineItem.batch_id)
        .outerjoin(GrnCarton, GrnCarton.id == ReceivingVariance.carton_id)
    )
    if variance_type:
        statement = statement.where(ReceivingVariance.variance_type == variance_type)
    if status:
        statement = statement.where(ReceivingVariance.status == status)
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(Document.invoice_number.ilike(term), Document.party_name.ilike(term),
                Product.code.ilike(term), Product.name.ilike(term),
                Batch.batch_number.ilike(term), GrnCarton.carton_code.ilike(term))
        )
    statement = _datetime_bounds(statement, ReceivingVariance.detected_at, date_from, date_to)
    statement = statement.order_by(ReceivingVariance.detected_at.desc(), ReceivingVariance.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="receiving-variance-report.csv",
        columns=("id", "document_id", "invoice_number", "party_name", "grn_line_id", "product_id",
                 "product_code", "product_name", "batch_number", "carton_code",
                 "expected_quantity", "actual_quantity", "variance_quantity", "variance_type",
                 "status", "reason", "verified_by", "detected_at", "resolved_by", "resolved_at",
                 "resolution_remarks"),
    )


@router.get("/rfid-tags")
def rfid_tag_report(
    product_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    q: str = Query(default="", max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    statement = (
        select(
            RfidTag.id,
            RfidTag.epc,
            RfidTag.carton_code,
            RfidTag.qr_payload,
            RfidTag.status,
            Product.id.label("product_id"),
            Product.code.label("product_code"),
            Product.name.label("product_name"),
            Batch.id.label("batch_id"),
            Batch.batch_number,
            RfidTag.created_at,
        )
        .join(Product, Product.id == RfidTag.product_id)
        .join(Batch, Batch.id == RfidTag.batch_id)
    )
    if product_id is not None:
        statement = statement.where(Product.id == product_id)
    if status:
        statement = statement.where(RfidTag.status == status.upper())
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(RfidTag.epc.ilike(term), RfidTag.carton_code.ilike(term),
                Product.code.ilike(term), Product.name.ilike(term), Batch.batch_number.ilike(term))
        )
    statement = statement.order_by(RfidTag.created_at.desc(), RfidTag.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="rfid-tag-report.csv",
        columns=("id", "epc", "carton_code", "qr_payload", "status", "product_id",
                 "product_code", "product_name", "batch_id", "batch_number", "created_at"),
    )


@router.get("/label-prints")
def label_print_report(
    status: str | None = Query(default=None, min_length=1, max_length=24, pattern="^[A-Za-z_]+$"),
    q: str = Query(default="", max_length=120),
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    output_format: PageFormat = Query(default="json", alias="format"),
    db: Session = Depends(get_db),
):
    _validate_date_range(date_from, date_to)
    statement = (
        select(
            LabelPrintEvent.id,
            LabelPrintEvent.job_id,
            LabelPrintEvent.status,
            LabelPrintEvent.detail,
            LabelPrintEvent.rfid_encoding_requested,
            LabelPrintEvent.reprint_requested,
            LabelPrintEvent.operator,
            LabelPrintEvent.created_at,
            GrnCarton.carton_code,
            RfidTag.epc,
        )
        .outerjoin(GrnCarton, GrnCarton.id == LabelPrintEvent.carton_id)
        .outerjoin(RfidTag, RfidTag.id == LabelPrintEvent.rfid_tag_id)
    )
    if status:
        statement = statement.where(LabelPrintEvent.status == status.upper())
    if q.strip():
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(LabelPrintEvent.job_id.ilike(term), LabelPrintEvent.operator.ilike(term),
                GrnCarton.carton_code.ilike(term), RfidTag.epc.ilike(term))
        )
    statement = _datetime_bounds(statement, LabelPrintEvent.created_at, date_from, date_to)
    statement = statement.order_by(LabelPrintEvent.created_at.desc(), LabelPrintEvent.id.desc())
    return _page(
        db, statement, page=page, page_size=page_size, output_format=output_format,
        filename="label-print-report.csv",
        columns=("id", "job_id", "status", "detail", "rfid_encoding_requested",
                 "reprint_requested", "operator", "created_at", "carton_code", "epc"),
    )
