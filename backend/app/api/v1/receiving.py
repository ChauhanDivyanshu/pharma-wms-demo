import hashlib
import json
import secrets
from pathlib import Path
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy import bindparam, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import (AuditLog, Batch, CartonLocationMovement, CartonStockBalance, Document, GrnCarton,
                        GrnCartonItem, GrnLineItem, InventoryLocationBalance, LedgerMovement,
                        LocationMovement, Product, PutawayTask, ReceivingAudit, RfidTag,
                        ReceivingVariance, SalesOrderEvent, SalesPickEvent, StockReservation,
                        Warehouse, WarehouseLocation)
from app.models.entities import LabelPrintEvent, utcnow
from app.core.rbac import is_super_admin
from app.services.ocr_service import extract_invoice, extract_text
from app.services.storage_service import product_storage_letter, suggested_locations
from app.services.receiving_service import (audit, carton_dict, lock_receiving,
    basement_location, new_expected_carton, reconcile_variance, verify_quantity)
from app.schemas.receiving import (PostGrn, CartonVerificationInput, CartonQuantityInput,
    BulkCartonQuantityInput, GrnLineVerificationInput, GrnCartonCountUpdate)

router = APIRouter()


def _default_receiving_location(db: Session, letter: str | None = None) -> WarehouseLocation:
    warehouse = db.scalar(select(Warehouse).where(Warehouse.active.is_(True)).order_by(Warehouse.id))
    if warehouse is None:
        raise HTTPException(409, "Create an active warehouse before receiving stock.")
    location = basement_location(db, warehouse, letter)
    if not location.active or location.level not in {"SECTION", "MIXED"}:
        raise HTTPException(409, "The Basement A–Z receiving location is inactive or misconfigured.")
    return location

@router.post("/api/v1/documents/extract")
async def extract_document(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename or Path(file.filename).suffix.lower() not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise HTTPException(415, "Upload a PDF, PNG, or JPEG document")
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "Document exceeds 20 MB limit")
    try:
        text = extract_text(data, file.filename)
        if not text.strip():
            raise HTTPException(422, "No readable text found. Verify the document and enter fields manually.")
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, f"Could not read document: {exc}") from exc
    fields = extract_invoice(text)
    document = db.scalar(select(Document).where(Document.invoice_number == fields["invoice_number"])) if fields["invoice_number"] else None
    if document and document.status == "POSTED":
        raise HTTPException(409, f"This invoice is already posted as GRN-{document.id:05d}. A Super Admin can remove test receipts from GRN history when their stock has not been moved or used.")
    if document and document.status == "RECEIVING":
        raise HTTPException(409, "This invoice is already in carton verification")
    if document is None:
        document = Document(document_type="PURCHASE_INVOICE")
        db.add(document)
    document.invoice_number = fields["invoice_number"]
    document.invoice_date = fields["invoice_date"]
    document.party_name = fields["party_name"]
    document.total_paise = fields["grand_total_paise"]
    document.expected_cartons = fields["expected_cartons"] or 0
    document.original_filename = Path(file.filename).name
    document.extracted_text = text
    db.commit()
    db.refresh(document)
    fields["document_id"] = document.id
    return fields



def _summary(db: Session, document: Document) -> dict:
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.document_id == document.id).order_by(GrnCarton.id)).all()
    if document.carton_mode == "LINE":
        verified = sum(c.quantity_verified_at is not None for c in cartons)
    else:
        verified = len(cartons)
    return {"id": document.id, "grn_number": f"GRN-{document.id:05d}",
            "invoice_number": document.invoice_number, "invoice_date": document.invoice_date,
            "party_name": document.party_name, "total": document.total_paise / 100,
            "status": document.status, "carton_mode": document.carton_mode,
            "expected_cartons": document.expected_cartons, "verified_cartons": verified,
            "pending_cartons": max(0, document.expected_cartons-verified),
            "variance_count": db.scalar(select(func.count(ReceivingVariance.id)).where(
                ReceivingVariance.document_id == document.id, ReceivingVariance.variance_quantity != 0)) or 0}


@router.post("/api/v1/grn", status_code=201)
def create_grn(payload: PostGrn, request: Request, db: Session = Depends(get_db)):
    if any(not line.product_name.strip() for line in payload.lines):
        raise HTTPException(422, "Product names cannot be blank")
    if payload.carton_mode == "MANUAL" and payload.expected_cartons is None:
        raise HTTPException(422, "Manual carton mapping needs the physical carton count")
    canonical = payload.model_dump(mode="json", exclude={"document_id"})
    # OCR cases do not determine count in the warehouse's default line-per-carton mode.
    if payload.carton_mode == "LINE":
        canonical["expected_cartons"] = len(payload.lines)
    creation_key = hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()
    existing = db.scalar(select(Document).where(Document.creation_key == creation_key))
    if existing:
        return {**_summary(db, existing), "replayed": True}
    document = db.get(Document, payload.document_id) if payload.document_id else None
    if document is None and payload.invoice_number:
        document = db.scalar(select(Document).where(Document.invoice_number == payload.invoice_number.strip()))
    if document and document.status in {"POSTED", "RECEIVING"}:
        raise HTTPException(409, "This invoice already has a saved GRN; open it instead of recreating it")
    if document is not None:
        claimed = db.execute(update(Document).where(Document.id == document.id,
            ~Document.status.in_(("POSTED", "RECEIVING"))).values(status=Document.status).execution_options(synchronize_session=False))
        if claimed.rowcount != 1:
            raise HTTPException(409, "This invoice was received concurrently; reload its GRN")
        db.refresh(document)
    else:
        document = Document(document_type="GRN")
        db.add(document)
    document.invoice_identity = hashlib.sha256(json.dumps([
        payload.party_name.strip().casefold(), payload.invoice_number.strip().casefold(), payload.invoice_date.strip(),
    ], separators=(",", ":")).encode()).hexdigest()
    document.invoice_number = payload.invoice_number.strip()
    document.invoice_date = payload.invoice_date
    document.party_name = payload.party_name
    document.total_paise = payload.total_paise
    document.expected_cartons = len(payload.lines) if payload.carton_mode == "LINE" else payload.expected_cartons
    document.carton_mode = payload.carton_mode
    document.creation_key = creation_key
    document.status = "RECEIVING"
    try:
        db.flush()
        for index, value in enumerate(payload.lines, 1):
            product = db.scalar(select(Product).where(Product.name == value.product_name.strip()))
            if product is None:
                product = Product(code=f"GRN-{document.id}-{index}", name=value.product_name.strip(),
                                  hsn=value.hsn, pack=value.pack, manufacturer=value.manufacturer,
                                  mrp_paise=value.mrp_paise)
                db.add(product)
                db.flush()
            if value.manufacturing_date and value.manufacturing_date >= value.expiry_date:
                raise HTTPException(422, "Manufacturing date must be earlier than expiry date")
            batch_number = value.batch.strip() or f"UNB-{document.id}-{product.id}"
            batch = db.scalar(select(Batch).where(Batch.product_id == product.id, Batch.batch_number == batch_number))
            if batch is None:
                batch = Batch(product_id=product.id, batch_number=batch_number,
                              expiry_date=value.expiry_date, manufacturing_date=value.manufacturing_date,
                              quantity=0, quality_status="QUARANTINED", location="")
                db.add(batch)
                db.flush()
            elif batch.expiry_date != value.expiry_date:
                raise HTTPException(409, f"Expiry date conflicts with existing batch {batch_number}")
            elif value.manufacturing_date and batch.manufacturing_date and batch.manufacturing_date != value.manufacturing_date:
                raise HTTPException(409, f"Manufacturing date conflicts with existing batch {batch_number}")
            elif value.manufacturing_date and not batch.manufacturing_date:
                batch.manufacturing_date = value.manufacturing_date
            line = GrnLineItem(document_id=document.id, line_number=index, product_id=product.id,
                               batch_id=batch.id, expected_quantity=value.quantity)
            db.add(line)
            db.flush()
            if document.carton_mode == "LINE":
                new_expected_carton(db, document, line)
        audit(db, document.id, None, "grn.create", request.state.user.username, {},
              {"carton_mode": document.carton_mode, "expected_cartons": document.expected_cartons})
        db.commit()
    except IntegrityError:
        db.rollback()
        # A parallel retry may have committed the same deterministic creation key.
        existing = db.scalar(select(Document).where(Document.creation_key == creation_key))
        if existing:
            return {**_summary(db, existing), "replayed": True}
        raise HTTPException(409, "The receipt conflicts with another saved product, batch or invoice. Reload and review.")
    except Exception:
        db.rollback()
        raise
    return _summary(db, document)


@router.get("/api/v1/grn")
def list_grn(request: Request, db: Session = Depends(get_db)):
    can_delete = is_super_admin(db, request.state.user)
    return [{**_summary(db, doc), "can_delete_test_data": can_delete} for doc in db.scalars(select(Document).where(
        Document.status.in_(("REVIEW", "RECEIVING", "POSTED"))).order_by(Document.id.desc())).all()]


@router.delete("/api/v1/grn/{document_id}")
def delete_test_grn(document_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_super_admin(db, request.state.user):
        raise HTTPException(403, "Only a Super Admin can delete invoice test data")
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(404, "Invoice or GRN not found")

    lines = db.scalars(select(GrnLineItem).where(GrnLineItem.document_id == document_id)).all()
    line_batch_ids = {line.batch_id for line in lines}
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.document_id == document_id)).all()
    carton_ids = [item.id for item in cartons]
    line_ids = [item.id for item in lines]
    items = db.scalars(select(GrnCartonItem).where(GrnCartonItem.carton_id.in_(carton_ids))).all() if carton_ids else []
    receipt_by_batch: dict[int, int] = {}

    if document.status == "POSTED":
        for item in items:
            line = db.get(GrnLineItem, item.grn_line_id)
            receipt_by_batch[line.batch_id] = receipt_by_batch.get(line.batch_id, 0) + item.quantity

        for batch_id, quantity in receipt_by_batch.items():
            batch = db.get(Batch, batch_id)
            if batch is None or batch.quantity != quantity:
                raise HTTPException(409, "This batch's on-hand quantity does not match this invoice. Keep it in history to protect stock from other receipts or previous use.")
            if db.scalar(select(StockReservation.id).where(
                StockReservation.batch_id == batch_id,
                StockReservation.status.in_(("RESERVED", "PARTIALLY_PICKED")),
            ).limit(1)):
                raise HTTPException(409, "This receipt's stock is reserved or partly picked for a sales order. Cancel the order before deleting the test invoice.")
            tags = db.scalars(select(RfidTag).where(RfidTag.batch_id == batch_id)).all()
            # Older loose-item tags may have no source carton. The batch-level
            # ownership checks below make those orphaned links safe to clean up;
            # a non-null link to a different carton remains protected.
            if any(tag.source_carton_id is not None and tag.source_carton_id not in carton_ids for tag in tags):
                raise HTTPException(409, "This batch has RFID/QR tags linked to another carton. Reconcile those tags before deleting the invoice.")
            movements = db.scalars(select(LocationMovement).where(LocationMovement.batch_id == batch_id)).all()
            internal_moves = {"PUTAWAY", "RELOCATION", "CARTON_RELOCATION", "BSMT_SECTION_SIMPLIFY",
                              "BSMT_SECTION_ASSIGN", "LOOSE_ITEM_PUTAWAY"}
            if any(not (
                movement.movement_type == "GRN_RECEIPT" and (
                    movement.reference.startswith(f"GRN-{document_id:05d}/")
                    or movement.reference.startswith(f"GRN-{document_id:05d}-TASK-")
                )
                or movement.movement_type in internal_moves
            ) for movement in movements):
                raise HTTPException(409, "This batch has a warehouse movement that cannot be safely reversed. Keep the invoice in history.")
            ledger = db.scalars(select(LedgerMovement).where(LedgerMovement.batch_id == batch_id)).all()
            if any(movement.movement_type != "GRN_RECEIPT" or not movement.reference.startswith(f"GRN-{document_id:05d}/") for movement in ledger):
                raise HTTPException(409, "This batch has sales or other stock-ledger activity. Keep the invoice in history.")
            location_total = db.scalar(select(func.coalesce(func.sum(InventoryLocationBalance.quantity), 0)).where(
                InventoryLocationBalance.batch_id == batch_id,
            )) or 0
            if location_total != batch.quantity:
                raise HTTPException(409, "This batch's warehouse balances do not match its on-hand quantity. Reconcile inventory before deleting the invoice.")
            other_carton_stock = db.scalar(select(CartonStockBalance.id).where(
                CartonStockBalance.batch_id == batch_id,
                CartonStockBalance.carton_id.not_in(carton_ids),
            ).limit(1)) if carton_ids else db.scalar(select(CartonStockBalance.id).where(
                CartonStockBalance.batch_id == batch_id,
            ).limit(1))
            if other_carton_stock:
                raise HTTPException(409, "This batch is also linked to another carton. Keep the invoice in history to protect that stock.")

        carton_tags = db.scalars(select(RfidTag).where(RfidTag.source_carton_id.in_(carton_ids))).all() if carton_ids else []
        if any(tag.batch_id not in receipt_by_batch for tag in carton_tags):
            raise HTTPException(409, "This invoice's carton has a tag for unrelated stock. Reconcile that tag before deleting the invoice.")
        if carton_ids and (
            db.scalar(select(StockReservation.id).where(StockReservation.carton_id.in_(carton_ids)).limit(1))
            or db.scalar(select(SalesPickEvent.id).where(SalesPickEvent.carton_id.in_(carton_ids)).limit(1))
            or db.scalar(select(SalesOrderEvent.id).where(SalesOrderEvent.carton_id.in_(carton_ids)).limit(1))
        ):
            raise HTTPException(409, "This receipt's cartons have sales-order history. Keep the invoice in history to preserve that record.")

        # The batch is exclusive to this receipt: active reservations, later
        # ledger use, external carton links and mismatched totals are rejected.
        if receipt_by_batch:
            batch_ids = list(receipt_by_batch)
            db.query(InventoryLocationBalance).filter(InventoryLocationBalance.batch_id.in_(batch_ids)).delete(synchronize_session=False)
            tag_ids = select(RfidTag.id).where(RfidTag.batch_id.in_(batch_ids))
            db.query(LabelPrintEvent).filter(LabelPrintEvent.rfid_tag_id.in_(tag_ids)).delete(synchronize_session=False)
            # Remove tags by their verified, exclusive batch ownership so legacy
            # tags with a missing source_carton_id do not leave an orphan batch.
            db.query(RfidTag).filter(RfidTag.batch_id.in_(batch_ids)).delete(synchronize_session=False)
            db.query(LocationMovement).filter(LocationMovement.batch_id.in_(batch_ids)).delete(synchronize_session=False)
            db.query(LedgerMovement).filter(LedgerMovement.batch_id.in_(batch_ids)).delete(synchronize_session=False)
            for batch_id in batch_ids:
                db.get(Batch, batch_id).quantity = 0

    db.add(AuditLog(user_id=request.state.user.id, actor_name=request.state.user.username,
        action="grn.test_data_delete", module="grn", entity_type="Document",
        entity_id=str(document.id), description="Superadmin removed invoice/GRN test data",
        before_json=json.dumps({"invoice_number": document.invoice_number, "status": document.status,
                                "receipt_quantities": receipt_by_batch}, sort_keys=True),
        after_json="{}", outcome="SUCCESS", source="APP"))

    legacy_tables = set(inspect(db.get_bind()).get_table_names())
    if carton_ids:
        db.query(LabelPrintEvent).filter(LabelPrintEvent.carton_id.in_(carton_ids)).delete(synchronize_session=False)
        db.query(CartonLocationMovement).filter(CartonLocationMovement.carton_id.in_(carton_ids)).delete(synchronize_session=False)
        db.query(PutawayTask).filter(PutawayTask.document_id == document_id).delete(synchronize_session=False)
        db.query(ReceivingVariance).filter(ReceivingVariance.document_id == document_id).delete(synchronize_session=False)
        db.query(ReceivingAudit).filter(ReceivingAudit.document_id == document_id).delete(synchronize_session=False)
        db.query(CartonStockBalance).filter(CartonStockBalance.carton_id.in_(carton_ids)).delete(synchronize_session=False)
        db.query(GrnCartonItem).filter(GrnCartonItem.carton_id.in_(carton_ids)).delete(synchronize_session=False)
        if "carton_label_events" in legacy_tables:
            statement = text("DELETE FROM carton_label_events WHERE carton_id IN :carton_ids").bindparams(
                bindparam("carton_ids", expanding=True))
            db.execute(statement, {"carton_ids": carton_ids})
        if "grn_variances" in legacy_tables:
            db.execute(text("DELETE FROM grn_variances WHERE document_id = :document_id"),
                       {"document_id": document_id})
        # Cartons reference their source line, so remove cartons before lines.
        db.query(GrnCarton).filter(GrnCarton.id.in_(carton_ids)).delete(synchronize_session=False)
    if line_ids:
        db.query(ReceivingVariance).filter(ReceivingVariance.grn_line_id.in_(line_ids)).delete(synchronize_session=False)
        db.query(PutawayTask).filter(PutawayTask.grn_line_id.in_(line_ids)).delete(synchronize_session=False)
        db.query(GrnCartonItem).filter(GrnCartonItem.grn_line_id.in_(line_ids)).delete(synchronize_session=False)
        if "grn_variances" in legacy_tables:
            statement = text("DELETE FROM grn_variances WHERE grn_line_id IN :line_ids").bindparams(
                bindparam("line_ids", expanding=True))
            db.execute(statement, {"line_ids": line_ids})
        db.query(GrnLineItem).filter(GrnLineItem.id.in_(line_ids)).delete(synchronize_session=False)
    for batch_id in receipt_by_batch:
        db.query(LocationMovement).filter(
            LocationMovement.batch_id == batch_id,
            (
                (LocationMovement.movement_type == "GRN_RECEIPT")
                & LocationMovement.reference.like(f"GRN-{document_id:05d}/%")
            ) | (
                (LocationMovement.movement_type == "BSMT_SECTION_SIMPLIFY")
                & (LocationMovement.reason == "Basement stock moved to its alphabetic section")
            ),
        ).delete(synchronize_session=False)
        db.query(LedgerMovement).filter(
            LedgerMovement.batch_id == batch_id,
            LedgerMovement.movement_type == "GRN_RECEIPT",
            LedgerMovement.reference.like(f"GRN-{document_id:05d}/%"),
        ).delete(synchronize_session=False)
    db.query(ReceivingAudit).filter(ReceivingAudit.document_id == document_id).delete(synchronize_session=False)
    db.query(ReceivingVariance).filter(ReceivingVariance.document_id == document_id).delete(synchronize_session=False)
    db.query(PutawayTask).filter(PutawayTask.document_id == document_id).delete(synchronize_session=False)
    db.delete(document)
    for batch_id in line_batch_ids:
        batch = db.get(Batch, batch_id)
        if batch is None or batch.quantity != 0:
            continue
        db.query(InventoryLocationBalance).filter(
            InventoryLocationBalance.batch_id == batch_id,
            InventoryLocationBalance.quantity == 0,
        ).delete(synchronize_session=False)
        references = (
            (GrnLineItem, GrnLineItem.batch_id),
            (InventoryLocationBalance, InventoryLocationBalance.batch_id),
            (LocationMovement, LocationMovement.batch_id),
            (LedgerMovement, LedgerMovement.batch_id),
            (PutawayTask, PutawayTask.batch_id),
            (RfidTag, RfidTag.batch_id),
            (StockReservation, StockReservation.batch_id),
        )
        if any(db.scalar(select(model.id).where(column == batch_id).limit(1)) for model, column in references):
            continue
        db.delete(batch)
    db.commit()
    return {"id": document_id, "deleted": True,
            "removed_batches": len(receipt_by_batch),
            "removed_stock_units": sum(receipt_by_batch.values()),
            "product_master_data_preserved": True}


@router.get("/api/v1/grn/{document_id}")
def get_grn_receiving(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document:
        raise HTTPException(404, "GRN not found")
    if document.status == "REVIEW":
        # OCR drafts have not created GRN lines yet. Rebuild the editable review
        # form from the extracted source text so Continue review can resume it.
        review_fields = extract_invoice(document.extracted_text or "")
        review_fields.update({
            "document_id": document.id,
            "invoice_number": document.invoice_number or review_fields.get("invoice_number", ""),
            "invoice_date": document.invoice_date or review_fields.get("invoice_date", ""),
            "party_name": document.party_name or review_fields.get("party_name", ""),
            "grand_total_paise": document.total_paise or review_fields.get("grand_total_paise", 0),
            "expected_cartons": document.expected_cartons or review_fields.get("expected_cartons"),
            "extracted_text": document.extracted_text or "",
        })
        return {**_summary(db, document), "lines": [], "cartons": [], "review_fields": review_fields}
    lines = []
    for item in db.scalars(select(GrnLineItem).where(GrnLineItem.document_id == document.id).order_by(GrnLineItem.line_number)).all():
        product, batch = db.get(Product, item.product_id), db.get(Batch, item.batch_id)
        lines.append({"id": item.id, "line_number": item.line_number, "product": product.name,
            "product_code": product.code, "batch": batch.batch_number, "expiry_date": batch.expiry_date.isoformat(),
            "expected_quantity": item.expected_quantity, "verified_quantity": item.verified_quantity,
            "verified": item.verified_quantity is not None, "matched": item.verified_quantity == item.expected_quantity,
            "storage_section": product_storage_letter(product), "unit": product.unit})
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.document_id == document.id).order_by(GrnCarton.id)).all()
    carton_ids = [carton.id for carton in cartons]
    latest_print_events = {}
    if carton_ids:
        events = db.scalars(select(LabelPrintEvent).where(
            LabelPrintEvent.carton_id.in_(carton_ids),
        ).order_by(LabelPrintEvent.id.desc())).all()
        for event in events:
            latest_print_events.setdefault(event.carton_id, event)
    carton_payloads = []
    for carton in cartons:
        payload = carton_dict(db, carton)
        print_event = latest_print_events.get(carton.id)
        payload.update({
            "label_print_status": print_event.status if print_event else None,
            "label_print_detail": print_event.detail if print_event else None,
            "label_print_updated_at": print_event.updated_at.isoformat() if print_event and print_event.updated_at else None,
        })
        carton_payloads.append(payload)
    result = {**_summary(db, document), "lines": lines, "cartons": carton_payloads}
    result["can_receive"] = document.status == "RECEIVING" and bool(lines) and len(cartons) == document.expected_cartons and all(l["verified"] for l in lines) and (document.carton_mode != "LINE" or all(c.quantity_verified_at is not None for c in cartons))
    return result


@router.get("/api/v1/grn/{document_id}/history")
def get_grn_history(document_id: int, db: Session = Depends(get_db)):
    if db.get(Document, document_id) is None:
        raise HTTPException(404, "GRN not found")
    events = db.scalars(select(ReceivingAudit).where(
        ReceivingAudit.document_id == document_id,
    ).order_by(ReceivingAudit.id.desc()).limit(200)).all()
    return [{
        "id": event.id,
        "carton_id": event.carton_id,
        "action": event.action,
        "operator": event.operator,
        "created_at": event.created_at.isoformat(),
        "before": json.loads(event.before_json),
        "after": json.loads(event.after_json),
    } for event in events]


@router.post("/api/v1/grn/{document_id}/repair-cartons")
def repair_cartons(document_id: int, request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    lines = db.scalars(select(GrnLineItem).where(GrnLineItem.document_id == document.id).order_by(GrnLineItem.line_number)).all()
    if not lines:
        raise HTTPException(409, "This GRN has no lines to map")
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.document_id == document.id).order_by(GrnCarton.id)).all()
    if document.carton_mode == "LINE":
        return get_grn_receiving(document.id, db)
    if db.scalar(select(GrnCartonItem.id).join(GrnCarton).where(GrnCarton.document_id == document.id).limit(1)):
        raise HTTPException(409, "Carton contents are already assigned. Keep manual mapping to preserve that work.")
    if cartons:
        raise HTTPException(409, "Scanned cartons already exist. Their line mapping is ambiguous; keep manual mapping.")
    verified_lines = [line for line in lines if line.verified_quantity is not None]
    before = {"expected_cartons": document.expected_cartons, "carton_mode": document.carton_mode,
              "verified_lines": len(verified_lines)}
    document.carton_mode = "LINE"
    document.expected_cartons = len(lines)
    for line in lines:
        carton = new_expected_carton(db, document, line)
        db.flush()
        if line.verified_quantity is None:
            continue
        verified_at = line.verified_at or utcnow()
        carton.actual_quantity = line.verified_quantity
        carton.physically_present = True
        carton.verification_status = (
            "MATCHED" if line.verified_quantity == line.expected_quantity
            else "SHORTAGE" if line.verified_quantity < line.expected_quantity
            else "EXCESS"
        )
        carton.quantity_verified_at = verified_at
        carton.verification_reason = ""
        carton.status = "VERIFIED"
        carton.verified_by = line.verified_by or request.state.user.username
        carton.verified_at = verified_at
        variance = db.scalar(select(ReceivingVariance).where(
            ReceivingVariance.identity_key == f"line:{line.id}",
        ))
        if variance:
            variance.identity_key = f"carton:{carton.id}:line:{line.id}"
            variance.carton_id = carton.id
            carton.verification_reason = variance.reason
        elif line.verified_quantity != line.expected_quantity:
            carton.verification_reason = "Preserved verified line quantity during carton mapping."
            reconcile_variance(db, line, carton, line.verified_quantity,
                               carton.verification_reason,
                               line.verified_by or request.state.user.username)
        if line.verified_quantity > 0:
            db.add(GrnCartonItem(carton_id=carton.id, grn_line_id=line.id,
                                 quantity=line.verified_quantity))
        audit(db, document.id, carton.id, "grn.line_verification_mapped",
              line.verified_by or request.state.user.username,
              {"line_id": line.id, "quantity": line.verified_quantity},
              {"carton_id": carton.id, "quantity": line.verified_quantity,
               "source": "preserved line verification"})
    audit(db, document.id, None, "grn.repair_cartons", request.state.user.username, before,
          {"expected_cartons": len(lines), "carton_mode": "LINE",
           "preserved_verified_lines": len(verified_lines)})
    db.commit()
    return get_grn_receiving(document.id, db)


@router.post("/api/v1/grn/{document_id}/cartons/{carton_id}/verify")
def verify_carton_quantity(document_id: int, carton_id: int, payload: CartonQuantityInput,
                          request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    carton = db.scalar(select(GrnCarton).where(GrnCarton.id == carton_id, GrnCarton.document_id == document_id))
    if not carton:
        raise HTTPException(404, "Carton does not belong to this GRN")
    result = verify_quantity(db, document, carton, payload.actual_quantity, payload.physically_present,
                            payload.acknowledge_variance, payload.reason, request.state.user.username)
    db.commit()
    return result


@router.post("/api/v1/grn/{document_id}/cartons/bulk-verify")
def bulk_verify_carton_quantities(document_id: int, payload: BulkCartonQuantityInput,
                                  request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    if document.carton_mode != "LINE":
        raise HTTPException(409, "Bulk quantity verification is available for line-per-carton receipts only")

    cartons = db.scalars(select(GrnCarton).where(
        GrnCarton.document_id == document_id,
    ).order_by(GrnCarton.id)).all()
    pending = {carton.id: carton for carton in cartons if carton.quantity_verified_at is None}
    submitted_ids = [item.carton_id for item in payload.items]
    if len(submitted_ids) != len(set(submitted_ids)):
        raise HTTPException(422, "Each carton can appear only once in a bulk verification")
    if set(submitted_ids) != set(pending):
        raise HTTPException(409, "Bulk verification must include every pending carton exactly once. Reload the GRN and try again.")

    # Validate the full batch before mutating any carton. A single bad variance
    # must never leave a partial bulk verification behind.
    for item in payload.items:
        carton = pending[item.carton_id]
        if not item.physically_present and item.actual_quantity != 0:
            raise HTTPException(422, f"{carton.carton_code}: a missing carton must have zero received quantity")
        delta = item.actual_quantity - carton.expected_quantity
        if (delta or not item.physically_present) and (
            not item.acknowledge_variance or len(item.reason.strip()) < 3
        ):
            raise HTTPException(422, f"{carton.carton_code}: acknowledge the variance and enter a reason of at least 3 characters")

    results = [
        verify_quantity(
            db, document, pending[item.carton_id], item.actual_quantity,
            item.physically_present, item.acknowledge_variance, item.reason,
            request.state.user.username,
        )
        for item in payload.items
    ]
    db.commit()
    return {"verified_count": len(results), "cartons": results}


@router.patch("/api/v1/grn/{document_id}/carton-count")
def update_grn_carton_count(document_id: int, payload: GrnCartonCountUpdate, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    if document.carton_mode == "LINE":
        raise HTTPException(409, "Line-per-carton receipts have one expected carton per invoice line. Use manual mapping for split/mixed deliveries.")
    count = db.scalar(select(func.count(GrnCarton.id)).where(GrnCarton.document_id == document.id)) or 0
    if payload.expected_cartons < count:
        raise HTTPException(409, f"Carton count cannot be lower than the {count} cartons already scanned")
    document.expected_cartons = payload.expected_cartons
    db.commit()
    return _summary(db, document)


@router.post("/api/v1/grn/{document_id}/cartons/verify", status_code=201)
def verify_grn_carton(document_id: int, payload: CartonVerificationInput, request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    if document.carton_mode == "LINE":
        raise HTTPException(409, "Expected cartons already exist. Select a carton and verify its actual quantity.")
    code = payload.carton_code.strip()
    if not code:
        raise HTTPException(422, "Carton code cannot be blank")
    if db.scalar(select(GrnCarton.id).where(GrnCarton.document_id == document_id, GrnCarton.carton_code == code)):
        raise HTTPException(409, "This carton has already been scanned")
    count = db.scalar(select(func.count(GrnCarton.id)).where(GrnCarton.document_id == document_id)) or 0
    if count >= document.expected_cartons:
        raise HTTPException(409, "Expected carton count has already been scanned")
    carton = GrnCarton(document_id=document_id, carton_code=code, status="IN_PROGRESS",
                       physically_present=True, epc=secrets.token_hex(12).upper(), verified_by=request.state.user.username)
    db.add(carton)
    db.commit()
    return {**carton_dict(db, carton), "verified_cartons": count+1, "expected_cartons": document.expected_cartons}


@router.post("/api/v1/grn/{document_id}/lines/{line_id}/verify")
def verify_grn_line(document_id: int, line_id: int, payload: GrnLineVerificationInput, request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    line = db.scalar(select(GrnLineItem).where(GrnLineItem.id == line_id, GrnLineItem.document_id == document_id))
    if not line:
        raise HTTPException(404, "GRN line not found")
    if document.carton_mode == "LINE":
        carton = db.scalar(select(GrnCarton).where(GrnCarton.grn_line_id == line.id, GrnCarton.document_id == document_id))
        result = verify_quantity(db, document, carton, payload.verified_quantity, True,
                                 payload.acknowledge_variance, payload.reason, request.state.user.username)
        db.commit()
        return {"id": line.id, "expected_quantity": line.expected_quantity,
                "verified_quantity": payload.verified_quantity, "verified": True, "carton": result}
    if payload.verified_quantity != line.expected_quantity and (not payload.acknowledge_variance or len(payload.reason.strip()) < 3):
        raise HTTPException(422, "Acknowledge the quantity variance and enter a reason")
    before = {"quantity": line.verified_quantity}
    line.verified_quantity = payload.verified_quantity
    line.verified_by = request.state.user.username
    line.verified_at = utcnow()
    reconcile_variance(db, line, None, payload.verified_quantity, payload.reason.strip(), request.state.user.username)
    audit(db, document_id, None, "line.verify", request.state.user.username, before,
          {"line_id": line.id, "quantity": line.verified_quantity, "reason": payload.reason})
    db.commit()
    return {"id": line.id, "expected_quantity": line.expected_quantity,
            "verified_quantity": line.verified_quantity, "verified": True}


@router.post("/api/v1/grn/{document_id}/receive")
def receive_verified_grn(document_id: int, request: Request, db: Session = Depends(get_db)):
    document = lock_receiving(db, document_id)
    lines = db.scalars(select(GrnLineItem).where(GrnLineItem.document_id == document_id)).all()
    cartons = db.scalars(select(GrnCarton).where(GrnCarton.document_id == document_id).order_by(GrnCarton.id)).all()
    if not lines or len(cartons) != document.expected_cartons:
        raise HTTPException(409, "Account for all expected cartons before posting")
    if any(line.verified_quantity is None for line in lines):
        raise HTTPException(409, "Verify actual quantities for all invoice lines")
    if document.carton_mode == "LINE" and any(c.quantity_verified_at is None for c in cartons):
        raise HTTPException(409, "Verify each carton, including explicitly missing cartons")
    items = db.scalars(select(GrnCartonItem).join(GrnCarton).where(GrnCarton.document_id == document_id)).all()
    by_line = {}
    for item in items:
        by_line[item.grn_line_id] = by_line.get(item.grn_line_id, 0)+item.quantity
    if any(by_line.get(line.id, 0) != line.verified_quantity for line in lines):
        raise HTTPException(409, "Carton content totals must equal the actual verified line quantities")
    if document.carton_mode == "MANUAL" and any(not any(i.carton_id == c.id for i in items) for c in cartons):
        raise HTTPException(409, "Assign verified contents to every scanned carton first")
    operator = request.state.user.username
    carton_locations_recorded: set[int] = set()
    try:
        for line in lines:
            if line.verified_quantity:
                changes = {"quantity": Batch.quantity + line.verified_quantity}
                if line.verified_quantity > line.expected_quantity:
                    # Batch-level quality model cannot isolate excess units; hold
                    # the complete batch until an authorized quality decision.
                    changes["quality_status"] = "QUARANTINED"
                db.execute(update(Batch).where(Batch.id == line.batch_id).values(**changes))
        # Receipt stock is immediately available at the default Basement location.
        for item in items:
            if item.quantity <= 0:
                continue
            line = db.get(GrnLineItem, item.grn_line_id)
            product = db.get(Product, line.product_id)
            carton = db.get(GrnCarton, item.carton_id)
            basement = _default_receiving_location(
                db, None if carton.mixed else product_storage_letter(product),
            )
            batch = db.get(Batch, line.batch_id)
            if batch:
                batch.location = basement.code
            carton_balance = db.scalar(select(CartonStockBalance).where(
                CartonStockBalance.carton_id == carton.id,
                CartonStockBalance.batch_id == line.batch_id,
            ))
            if carton_balance is None:
                db.add(CartonStockBalance(
                    carton_id=carton.id,
                    batch_id=line.batch_id,
                    location_id=basement.id,
                    quantity=item.quantity,
                ))
                db.flush()
            else:
                if carton_balance.location_id not in (None, basement.id):
                    raise HTTPException(409, "Received carton stock already has a different storage location")
                carton_balance.location_id = basement.id
                carton_balance.quantity += item.quantity
            location_balance = db.scalar(select(InventoryLocationBalance).where(
                InventoryLocationBalance.batch_id == line.batch_id,
                InventoryLocationBalance.location_id == basement.id,
            ))
            if location_balance is None:
                db.add(InventoryLocationBalance(batch_id=line.batch_id, location_id=basement.id,
                                                quantity=item.quantity))
            else:
                location_balance.quantity += item.quantity
            db.add(LocationMovement(batch_id=line.batch_id, to_location_id=basement.id,
                quantity=item.quantity, movement_type="GRN_RECEIPT",
                reference=f"GRN-{document_id:05d}/{carton.carton_code}",
                reason="Automatically received into Basement storage",
                created_by=operator))
            recommendation = suggested_locations(db, product.name, product.storage_section)
            db.add(PutawayTask(document_id=document_id, grn_line_id=line.id, batch_id=line.batch_id,
                               carton_id=carton.id, quantity=item.quantity, suggested_section=product_storage_letter(product),
                               suggested_location_id=(recommendation["suggested_location"] or {}).get("id"),
                               destination_location_id=basement.id, status="COMPLETED",
                               confirmed_by=operator, completed_at=utcnow()))
            carton.location_id = basement.id
            carton.status = "STORED"
            if carton.id not in carton_locations_recorded:
                db.add(CartonLocationMovement(carton_id=carton.id, to_location_id=basement.id,
                    reason="Automatically placed in Basement during GRN receipt", created_by=operator))
                carton_locations_recorded.add(carton.id)
            db.add(LedgerMovement(transaction_id=f"GRN-{document_id}-CTN-{carton.id}-LINE-{line.id}",
                product_id=line.product_id, batch_id=line.batch_id, quantity=item.quantity,
                movement_type="GRN_RECEIPT", reference=f"GRN-{document_id:05d}/{carton.carton_code}",
                reason=f"Actual receipt; operator {operator}; invoice {document.invoice_number}"[:240]))
        for carton in cartons:
            if carton.physically_present is not False and carton.location_id is None:
                carton.status = "RECEIVED"
            if document.carton_mode == "MANUAL":
                carton.quantity_verified_at = utcnow()
                carton.actual_quantity = sum(i.quantity for i in items if i.carton_id == carton.id)
                carton.verification_status = "VERIFIED"
                carton.physically_present = True
        document.status = "POSTED"
        audit(db, document_id, None, "grn.receive", operator, {"status": "RECEIVING"},
              {"status": "POSTED", "actual_quantity": sum(l.verified_quantity for l in lines)})
        db.commit()
    except (IntegrityError, OperationalError):
        db.rollback()
        raise HTTPException(409, "Receipt was already posted or is being updated. Reload before retrying.")
    except Exception:
        db.rollback()
        raise
    return {**_summary(db, document), "posted_lines": len(lines),
            "received_quantity": sum(l.verified_quantity for l in lines)}
