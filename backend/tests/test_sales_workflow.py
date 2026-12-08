from datetime import date, timedelta
import sqlite3

import fitz
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.database.session import Base, get_db
from app.main import app, seed_demo
from app.models import (
    Batch, CartonStockBalance, Customer, DispatchRecord, Document, GrnCarton,
    InventoryLocationBalance, LedgerMovement, Product, SalesOrder,
    SalesDocumentIntake, SalesOrderEvent, SalesOrderLine, SalesPickEvent, StockReservation,
    WarehouseLocation,
)


TEST_ADMIN_PASSWORD = "Sales-Workflow-Admin-2026"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("WMS_ADMIN_PASSWORD", TEST_ADMIN_PASSWORD)
    monkeypatch.setenv("WMS_DEMO_MODE", "false")
    monkeypatch.setenv("WMS_SEED_DEMO_DATA", "false")
    database_path = tmp_path / "sales-workflow.db"
    test_engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 20},
    )

    @event.listens_for(test_engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSession = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(test_engine)

    def override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.state.session_factory = TestingSession
    with TestingSession() as db:
        seed_demo(db)
    with TestClient(app) as test_client:
        login = test_client.post("/api/v1/auth/login", json={
            "username": "admin",
            "password": TEST_ADMIN_PASSWORD,
        })
        assert login.status_code == 200
        test_client.headers.update({
            "Authorization": f"Bearer {login.json()['access_token']}",
        })
        yield test_client
    app.dependency_overrides.clear()
    app.state.session_factory = None
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()


def create_test_stock(client, quantity=24, carton=True):
    factory = app.state.session_factory
    with factory() as db:
        product = db.scalar(select(Product).where(Product.active.is_(True)).order_by(Product.id))
        customer = db.scalar(select(Customer).where(Customer.active.is_(True)).order_by(Customer.id))
        location = db.scalar(select(WarehouseLocation).where(
            WarehouseLocation.active.is_(True),
            WarehouseLocation.level == "BIN",
        ).order_by(WarehouseLocation.id))
        assert product and customer and location
        batch = Batch(
            product_id=product.id,
            batch_number=f"OUT-{quantity}-{secrets_token()}",
            expiry_date=date.today() + timedelta(days=500),
            quantity=quantity,
            quality_status="RELEASED",
            location=location.code,
        )
        db.add(batch)
        db.flush()
        balance = InventoryLocationBalance(
            batch_id=batch.id,
            location_id=location.id,
            quantity=quantity,
        )
        db.add(balance)
        document_id = None
        carton_id = None
        if carton:
            document = Document(
                document_type="TEST_RECEIPT",
                invoice_number=f"TEST-{batch.batch_number}",
                status="POSTED",
            )
            db.add(document)
            db.flush()
            carton_row = GrnCarton(
                document_id=document.id,
                carton_code=f"CTN-{batch.batch_number}",
                status="STORED",
                location_id=location.id,
                actual_quantity=quantity,
                physically_present=True,
                verification_status="VERIFIED",
            )
            db.add(carton_row)
            db.flush()
            db.add(CartonStockBalance(
                carton_id=carton_row.id,
                batch_id=batch.id,
                location_id=location.id,
                quantity=quantity,
            ))
            document_id = document.id
            carton_id = carton_row.id
        db.add(LedgerMovement(
            transaction_id=f"TEST-RECEIPT-{batch.id}",
            product_id=product.id,
            batch_id=batch.id,
            quantity=quantity,
            movement_type="GRN_RECEIPT",
            reference=f"TEST-{batch.batch_number}",
            reason="Isolated outbound workflow test fixture",
        ))
        db.commit()
        return {
            "product_id": product.id,
            "customer_id": customer.id,
            "batch_id": batch.id,
            "location_id": location.id,
            "quantity": quantity,
            "carton_id": carton_id,
            "document_id": document_id,
        }


def secrets_token():
    import secrets

    return secrets.token_hex(4).upper()


def make_draft(client, stock, quantity=6):
    response = client.post("/api/v1/sales/orders", json={
        "document_number": f"DC-{secrets_token()}",
        "customer_id": stock["customer_id"],
        "allocation_strategy": "FEFO",
        "client_operation_id": f"create-{secrets_token()}",
        "lines": [{"product_id": stock["product_id"], "quantity": quantity}],
    })
    assert response.status_code == 201, response.text
    return response.json()


def reserve(client, order):
    response = client.post(f"/api/v1/sales/orders/{order['id']}/reserve", json={
        "client_operation_id": f"reserve-{secrets_token()}",
        "expected_order_version": order["version"],
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_draft_picks_hold_stock_and_dispatch_updates_each_balance_once(client):
    stock = create_test_stock(client)
    original_batch_quantity = stock["quantity"]
    draft = make_draft(client, stock)
    assert draft["status"] == "DRAFT"
    assert draft["document_number"].startswith("DC-")
    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == original_batch_quantity
        assert db.scalar(func_count_reservations()) == 0

    reserved = reserve(client, draft)
    allocation = reserved["lines"][0]["allocations"][0]
    assert reserved["status"] == "RESERVED"
    assert allocation["reservation_id"] > 0
    assert allocation["carton_id"] == stock["carton_id"]
    assert allocation["remaining_quantity"] == 6

    bypass = client.post(f"/api/v1/sales/orders/{draft['id']}/dispatch")
    assert bypass.status_code == 409
    first_pick_body = {
        "reservation_id": allocation["reservation_id"],
        "quantity": 4,
        "client_event_id": f"pick-{secrets_token()}",
        "expected_order_version": reserved["version"],
        "reason": "Physical count short; checking remaining units",
        "carton_id": allocation["carton_id"],
    }
    picked = client.post(f"/api/v1/sales/orders/{draft['id']}/picks", json=first_pick_body)
    assert picked.status_code == 201, picked.text
    assert picked.json()["order"]["status"] == "PICKING"
    assert picked.json()["order"]["picked_quantity"] == 4
    replay = client.post(f"/api/v1/sales/orders/{draft['id']}/picks", json=first_pick_body)
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    changed_replay = {**first_pick_body, "quantity": 5}
    assert client.post(
        f"/api/v1/sales/orders/{draft['id']}/picks",
        json=changed_replay,
    ).status_code == 409

    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == original_batch_quantity
        assert db.scalar(select(InventoryLocationBalance.quantity).where(
            InventoryLocationBalance.batch_id == stock["batch_id"],
            InventoryLocationBalance.location_id == stock["location_id"],
        )) == original_batch_quantity
        assert db.scalar(select(StockReservation).where(
            StockReservation.order_line_id == db.scalar(select(SalesOrderLine.id).where(
                SalesOrderLine.order_id == draft["id"],
            )),
        )).status == "RESERVED"

    refreshed = picked.json()["order"]
    second_pick = client.post(f"/api/v1/sales/orders/{draft['id']}/picks", json={
        "reservation_id": allocation["reservation_id"],
        "quantity": 2,
        "client_event_id": f"pick-{secrets_token()}",
        "expected_order_version": refreshed["version"],
        "carton_id": allocation["carton_id"],
    })
    assert second_pick.status_code == 201, second_pick.text
    ready = second_pick.json()["order"]
    assert ready["status"] == "PICKED"
    assert ready["remaining_quantity"] == 0
    assert client.post(
        f"/api/v1/sales/orders/{draft['id']}/validate?expected_order_version={ready['version']}",
    ).json()["eligible"] is True

    dispatch_payload = {
        "client_operation_id": f"dispatch-{secrets_token()}",
        "expected_order_version": ready["version"],
        "operator_confirmation": True,
    }
    dispatched = client.post(
        f"/api/v1/sales/orders/{draft['id']}/dispatch",
        json=dispatch_payload,
    )
    assert dispatched.status_code == 200, dispatched.text
    assert dispatched.json()["status"] == "DISPATCHED"
    assert dispatched.json()["label"] == "Dispatch to Party"
    assert client.post(
        f"/api/v1/sales/orders/{draft['id']}/dispatch",
        json=dispatch_payload,
    ).json()["replayed"] is True
    assert client.post(
        f"/api/v1/sales/orders/{draft['id']}/dispatch",
        json={**dispatch_payload, "client_operation_id": f"dispatch-{secrets_token()}"},
    ).status_code == 409

    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == 18
        assert db.scalar(select(InventoryLocationBalance.quantity).where(
            InventoryLocationBalance.batch_id == stock["batch_id"],
            InventoryLocationBalance.location_id == stock["location_id"],
        )) == 18
        assert db.scalar(select(CartonStockBalance.quantity).where(
            CartonStockBalance.carton_id == stock["carton_id"],
            CartonStockBalance.batch_id == stock["batch_id"],
        )) == 18
        assert db.scalar(func_count_dispatches()) == 1
        assert db.scalar(func_count_pick_events()) == 2
        assert db.scalar(select(SalesOrderEvent).where(
            SalesOrderEvent.order_id == draft["id"],
            SalesOrderEvent.action == "DISPATCHED",
        )) is not None
    register = client.get("/api/v1/sales/orders?status=DISPATCHED")
    assert register.status_code == 200
    assert register.json()["items"][0]["dispatch"]["dispatched_by"] == "admin"


def test_cancel_releases_only_reservation_and_preserves_audit(client):
    stock = create_test_stock(client, quantity=10, carton=False)
    draft = make_draft(client, stock, quantity=5)
    reserved = reserve(client, draft)
    cancelled = client.post(f"/api/v1/sales/orders/{draft['id']}/cancel", json={
        "client_operation_id": f"cancel-{secrets_token()}",
        "expected_order_version": reserved["version"],
        "reason": "Customer cancelled before picking",
    })
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"
    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == 10
        reservation = db.scalar(select(StockReservation).where(
            StockReservation.order_line_id == db.scalar(select(SalesOrderLine.id).where(
                SalesOrderLine.order_id == draft["id"],
            )),
        ))
        assert reservation.status == "CANCELLED"
    events = client.get(f"/api/v1/sales/orders/{draft['id']}/events").json()
    assert any(event["action"] == "STOCK_RESERVED" for event in events)
    assert any(event["action"] == "ORDER_CANCELLED" for event in events)


def test_pick_correction_records_accurate_audit_and_replays_idempotently(client):
    stock = create_test_stock(client, quantity=10)
    draft = make_draft(client, stock, quantity=5)
    reserved = reserve(client, draft)
    allocation = reserved["lines"][0]["allocations"][0]
    picked = client.post(f"/api/v1/sales/orders/{draft['id']}/picks", json={
        "reservation_id": allocation["reservation_id"],
        "quantity": 5,
        "client_event_id": f"pick-{secrets_token()}",
        "expected_order_version": reserved["version"],
        "carton_id": allocation["carton_id"],
    })
    assert picked.status_code == 201, picked.text
    pick_event_id = picked.json()["event_id"]
    order = picked.json()["order"]

    undo_payload = {
        "client_event_id": f"undo-{secrets_token()}",
        "expected_order_version": order["version"],
        "quantity": 2,
        "reason": "Two units were picked in error",
    }
    undone = client.post(
        f"/api/v1/sales/orders/{draft['id']}/picks/{pick_event_id}/undo",
        json=undo_payload,
    )
    assert undone.status_code == 201, undone.text
    assert undone.json()["order"]["picked_quantity"] == 3
    assert undone.json()["order"]["status"] == "PICKING"

    replay = client.post(
        f"/api/v1/sales/orders/{draft['id']}/picks/{pick_event_id}/undo",
        json=undo_payload,
    )
    assert replay.status_code == 201
    assert replay.json()["replayed"] is True
    audit = next(
        item for item in client.get(f"/api/v1/sales/orders/{draft['id']}/events").json()
        if item["action"] == "PICK_UNDONE"
    )
    assert audit["before"]["picked_quantity"] == 5
    assert audit["after"]["picked_quantity"] == 3


def test_pdf_intake_is_review_only_duplicate_safe_and_creates_canonical_draft(client):
    stock = create_test_stock(client, quantity=10, carton=False)
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((50, 60), "DELIVERY CHALLAN No DC-TEST-884 Date 12/12/2026")
    page.insert_text((50, 82), "Party: Aarogya Demo Pharmacy")
    page.insert_text((50, 130), "S No Product Name Batch Exp Qty")
    page.insert_text((50, 152), "1 BIVOGRID-100 TAB OUT-10-ABC 08/28 3")
    content = pdf.tobytes()
    pdf.close()

    uploaded = client.post(
        "/api/v1/sales/documents/extract",
        files={"file": ("sample-dc.pdf", content, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    intake = uploaded.json()
    assert intake["duplicate"] is False
    assert intake["extraction"]["document_number"] == "DC-TEST-884"
    assert intake["extraction"]["lines"][0]["quantity"] == 3
    assert intake["extraction"]["lines"][0]["match_status"] == "EXACT"
    with app.state.session_factory() as db:
        stored_intake = db.get(SalesDocumentIntake, intake["intake_id"])
        stored_intake.parser_version = "delivery-challan-1"
        stored_intake.extracted_json = '{"document_number":"","lines":[]}'
        db.commit()
    duplicate = client.post(
        "/api/v1/sales/documents/extract",
        files={"file": ("sample-dc.pdf", content, "application/pdf")},
    )
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["extraction"]["document_number"] == "DC-TEST-884"
    assert duplicate.json()["extraction"]["lines"][0]["quantity"] == 3

    packing_pdf = fitz.open()
    packing_page = packing_pdf.new_page()
    packing_page.insert_text((50, 60), "PACKING SLIP - CHALLAN No DC-TEST-884 Date 12/12/2026")
    packing_page.insert_text((50, 82), "Party: Aarogya Demo Pharmacy")
    packing_page.insert_text((50, 130), "S No Product Name Batch Exp Qty")
    packing_page.insert_text((50, 152), "1 BIVOGRID-100 TAB OUT-10-ABC 08/28 3")
    packing_content = packing_pdf.tobytes()
    packing_pdf.close()
    packing_upload = client.post(
        "/api/v1/sales/documents/extract",
        files={"file": ("sample-packing-slip.pdf", packing_content, "application/pdf")},
    )
    assert packing_upload.status_code == 201, packing_upload.text
    supporting_intake_id = packing_upload.json()["intake_id"]
    assert packing_upload.json()["extraction"]["document_number"] == "DC-TEST-884"
    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == 10
        assert db.scalar(func_count_reservations()) == 0

    product = next(item for item in client.get("/api/v1/products").json() if item["id"] == stock["product_id"])
    reviewed = client.post(f"/api/v1/sales/documents/{intake['intake_id']}/review", json={
        "client_operation_id": f"review-{secrets_token()}",
        "customer_id": stock["customer_id"],
        "document_date": "2026-12-12",
        "supporting_intake_ids": [supporting_intake_id],
        "lines": [{
            "product_id": stock["product_id"],
            "quantity": 3,
            "product_name_snapshot": product["name"],
            "pack_snapshot": product["pack"],
            "batch_constraint": None,
        }],
    })
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["status"] == "DRAFT"
    assert reviewed.json()["source_type"] == "OCR"
    assert reviewed.json()["document_number"] == "DC-TEST-884"
    assert {
        item["intake_id"] for item in reviewed.json()["source_documents"]
    } == {intake["intake_id"], supporting_intake_id}
    with app.state.session_factory() as db:
        primary_intake = db.get(SalesDocumentIntake, intake["intake_id"])
        supporting_intake = db.get(SalesDocumentIntake, supporting_intake_id)
        assert supporting_intake.order_id == primary_intake.order_id
        assert supporting_intake.status == "REVIEWED"
    with app.state.session_factory() as db:
        stored_intake = db.get(SalesDocumentIntake, intake["intake_id"])
        stored_intake.parser_version = "delivery-challan-1"
        db.commit()
    confirmed_duplicate = client.post(
        "/api/v1/sales/documents/extract",
        files={"file": ("sample-dc.pdf", content, "application/pdf")},
    )
    assert confirmed_duplicate.json()["status"] == "REVIEWED"
    assert confirmed_duplicate.json()["order_id"] == reviewed.json()["id"]
    with app.state.session_factory() as db:
        assert db.get(SalesDocumentIntake, intake["intake_id"]).parser_version == "delivery-challan-1"
    assert client.get(f"/api/v1/sales/documents/{intake['intake_id']}/file").status_code == 200
    exported = client.get(f"/api/v1/sales/orders/{reviewed.json()['id']}/document.pdf")
    assert exported.status_code == 200
    assert exported.content.startswith(b"%PDF-")


def test_document_party_snapshot_and_scoped_product_lookup(client):
    stock = create_test_stock(client, quantity=10, carton=False)
    with app.state.session_factory() as db:
        product = db.get(Product, stock["product_id"])
        product_name = product.name
        product_pack = product.pack

    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((50, 60), "DELIVERY CHALLAN No DC-UNMATCHED-1 Date 12/12/2026")
    page.insert_text((50, 82), "Party: New Wholesale Party")
    page.insert_text((50, 130), "S No Product Name Batch Exp Qty")
    page.insert_text((50, 152), f"1 {product_name} OUT-UNMATCHED-1 08/28 3")
    content = pdf.tobytes()
    pdf.close()

    uploaded = client.post(
        "/api/v1/sales/documents/extract",
        files={"file": ("unmatched-party.pdf", content, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    extraction = uploaded.json()["extraction"]
    assert extraction["lines"][0]["match_status"] == "EXACT"

    matches = client.get(
        "/api/v1/sales/product-matches",
        params={"query": product_name},
    )
    assert matches.status_code == 200
    assert any(item["id"] == stock["product_id"] for item in matches.json())

    reviewed = client.post(
        f"/api/v1/sales/documents/{uploaded.json()['intake_id']}/review",
        json={
            "client_operation_id": f"review-{secrets_token()}",
            "party_name": "New Wholesale Party",
            "document_date": "2026-12-12",
            "lines": [{
                "product_id": stock["product_id"],
                "quantity": 3,
                "product_name_snapshot": product_name,
                "pack_snapshot": product_pack,
                "batch_constraint": None,
            }],
        },
    )
    assert reviewed.status_code == 201, reviewed.text
    assert reviewed.json()["customer_id"] is None
    assert reviewed.json()["customer_name"] == "New Wholesale Party"
    with app.state.session_factory() as db:
        assert db.scalar(func_count_reservations()) == 0
    reserved = client.post(
        f"/api/v1/sales/orders/{reviewed.json()['id']}/reserve",
        json={
            "client_operation_id": f"reserve-{secrets_token()}",
            "expected_order_version": reviewed.json()["version"],
        },
    )
    assert reserved.status_code == 200, reserved.text
    assert reserved.json()["status"] == "RESERVED"
    assert reserved.json()["customer_name"] == "New Wholesale Party"
    with app.state.session_factory() as db:
        assert db.scalar(func_count_reservations()) == 1
    allocation = reserved.json()["lines"][0]["allocations"][0]
    picked = client.post(
        f"/api/v1/sales/orders/{reviewed.json()['id']}/picks",
        json={
            "reservation_id": allocation["reservation_id"],
            "quantity": 3,
            "client_event_id": f"pick-{secrets_token()}",
            "expected_order_version": reserved.json()["version"],
        },
    )
    assert picked.status_code == 201, picked.text
    picked_order = picked.json()["order"]
    assert picked_order["status"] == "PICKED"
    checked = client.post(
        f"/api/v1/sales/orders/{picked_order['id']}/validate",
        params={"expected_order_version": picked_order["version"]},
    )
    assert checked.status_code == 200
    assert checked.json()["eligible"] is True
    dispatched = client.post(
        f"/api/v1/sales/orders/{picked_order['id']}/dispatch",
        json={
            "client_operation_id": f"dispatch-{secrets_token()}",
            "expected_order_version": picked_order["version"],
            "operator_confirmation": True,
        },
    )
    assert dispatched.status_code == 200, dispatched.text
    assert dispatched.json()["status"] == "DISPATCHED"
    with app.state.session_factory() as db:
        assert db.get(Batch, stock["batch_id"]).quantity == 7

    role = client.post("/api/v1/admin/roles", json={
        "code": "sales_ocr_lookup_test",
        "display_name": "Sales OCR Lookup",
        "permission_codes": ["sales.ocr"],
        "visible_modules": ["outbound"],
    })
    assert role.status_code == 201, role.text
    user = client.post("/api/v1/admin/users", json={
        "full_name": "Sales OCR Lookup",
        "username": "sales.ocr.lookup",
        "password": "Sales-OCR-Lookup-2026",
        "role_ids": [role.json()["id"]],
        "must_change_password": False,
    })
    assert user.status_code == 201, user.text
    login = client.post("/api/v1/auth/login", json={
        "username": "sales.ocr.lookup",
        "password": "Sales-OCR-Lookup-2026",
    })
    assert login.status_code == 200
    lookup_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get(
        "/api/v1/sales/product-matches",
        params={"query": product_name},
        headers=lookup_headers,
    ).status_code == 200
    assert client.get("/api/v1/products", headers=lookup_headers).status_code == 403


def func_count_reservations():
    return select(func.count(StockReservation.id))


def func_count_dispatches():
    return select(func.count(DispatchRecord.id))


def func_count_pick_events():
    return select(func.count(SalesPickEvent.id))


def test_database_backup_is_integrity_checked_and_reset_preview_is_read_only(client, monkeypatch, tmp_path):
    backup_directory = tmp_path / "admin-backups"
    monkeypatch.setenv("WMS_BACKUP_DIR", str(backup_directory))
    before = client.get("/api/v1/admin/database/status")
    assert before.status_code == 200
    product_count = before.json()["counts"]["products"]

    warehouse_preview = client.post("/api/v1/admin/database/reset/preview?mode=warehouse")
    assert warehouse_preview.status_code == 200
    assert warehouse_preview.json()["requires_offline_cli"] is True
    assert warehouse_preview.json()["confirmation_phrase"] == "RESET WAREHOUSE DATA"
    assert "batches" in warehouse_preview.json()["will_delete"]
    factory_preview = client.post("/api/v1/admin/database/reset/preview?mode=factory")
    assert factory_preview.status_code == 200
    assert factory_preview.json()["confirmation_phrase"] == "FACTORY RESET"
    assert client.get("/api/v1/admin/database/status").json()["counts"]["products"] == product_count

    created = client.post("/api/v1/admin/database/backup")
    assert created.status_code == 201, created.text
    backup = created.json()
    assert backup["integrity_result"] == "ok"
    backup_path = backup_directory / backup["filename"]
    assert backup_path.is_file()
    with sqlite3.connect(backup_path) as database:
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    downloaded = client.get(f"/api/v1/admin/database/backups/{backup['filename']}/download")
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"SQLite format 3")
