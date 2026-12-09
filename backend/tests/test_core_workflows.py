import json
import asyncio
import re
import pytest
from datetime import date, datetime, timedelta, timezone
from fastapi.testclient import TestClient
import fitz
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.session import Base, get_db
from app.core.security import hash_password
from app.core.permission_catalogue import permission_for_route
from app.core.rbac import bootstrap_rbac, permissions_for_role
from app.main import app, seed_demo
from app.models import (
    AuditLog, Batch, Document, GrnLineItem, Permission, ReceivingAudit,
    Role, RoleNavigation, RolePermission, User,
)
from app.services.ocr_service import extract_invoice

TEST_ADMIN_PASSWORD = "TestOnly-Admin-Password-2026"


class ClientAddressApp:
    def __init__(self, application, address):
        self.application = application
        self.address = address

    def __getattr__(self, name):
        return getattr(self.application, name)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": self.address}
        await self.application(scope, receive, send)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WMS_ADMIN_PASSWORD", TEST_ADMIN_PASSWORD)
    monkeypatch.setenv("WMS_DEMO_MODE", "false")
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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
    with TestClient(ClientAddressApp(app, ("127.0.0.1", 50000))) as test_client:
        login = test_client.post("/api/v1/auth/login", json={"username": "admin", "password": TEST_ADMIN_PASSWORD})
        assert login.status_code == 200
        test_client.headers.update({"Authorization": f"Bearer {login.json()['access_token']}"})
        yield test_client
    app.dependency_overrides.clear()
    app.state.session_factory = None
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()



def _complete_line_grn(client, document_id, release=False):
    """Receiving is now explicit; sales fixtures additionally make an authorized quality release."""
    receipt = client.get(f"/api/v1/grn/{document_id}").json()
    if receipt["status"] == "RECEIVING":
        for carton in receipt["cartons"]:
            response = client.post(f"/api/v1/grn/{document_id}/cartons/{carton['id']}/verify", json={
                "actual_quantity": carton["expected_quantity"],
            })
            assert response.status_code == 200, response.text
        received = client.post(f"/api/v1/grn/{document_id}/receive")
        assert received.status_code == 200, received.text
    if release:
        batches = client.get("/api/v1/batches").json()
        for line in receipt["lines"]:
            batch = next(b for b in batches if b["batch_number"] == line["batch"])
            released = client.patch(f"/api/v1/batches/{batch['id']}", json={"quality_status": "RELEASED"})
            assert released.status_code == 200, released.text


def test_health_exposes_public_safe_readiness_contract(client):
    response = client.get(
        "/api/v1/health",
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "service": "careform-wms",
        "ok": True,
        "status": "healthy",
        "database": "connected",
    }


def test_health_returns_service_unavailable_when_database_probe_fails(client):
    original_override = app.dependency_overrides[get_db]

    class UnavailableSession:
        def execute(self, _query):
            raise SQLAlchemyError("sensitive connection detail")

    def unavailable_db():
        yield UnavailableSession()

    app.dependency_overrides[get_db] = unavailable_db
    try:
        response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides[get_db] = original_override

    assert response.status_code == 503
    assert response.json() == {
        "service": "careform-wms",
        "ok": False,
        "status": "not_ready",
        "database": "unavailable",
    }
    assert "sensitive connection detail" not in response.text


def test_activity_log_date_filters_accept_empty_values_and_use_kolkata_days(client):
    with app.state.session_factory() as db:
        rows = [
            ("before-start", datetime(2026, 6, 9, 18, 29, 59, tzinfo=timezone.utc)),
            ("at-start", datetime(2026, 6, 9, 18, 30, tzinfo=timezone.utc)),
            ("before-end", datetime(2026, 6, 10, 18, 29, 59, tzinfo=timezone.utc)),
            ("at-end", datetime(2026, 6, 10, 18, 30, tzinfo=timezone.utc)),
        ]
        db.add_all([
            AuditLog(
                actor_name="date-test",
                action="date-test",
                module="date-test",
                description=f"activity-date-boundary-{name}",
                created_at=timestamp,
            )
            for name, timestamp in rows
        ])
        db.commit()

    url = "/api/v1/admin/activity-logs"
    assert client.get(url).status_code == 200
    assert client.get(url, params={"from_date": "", "to_date": ""}).status_code == 200

    filtered = client.get(url, params={
        "from_date": "2026-06-10",
        "to_date": "2026-06-10",
        "search": "activity-date-boundary",
    })
    assert filtered.status_code == 200, filtered.text
    descriptions = {entry["description"] for entry in filtered.json()["items"]}
    assert descriptions == {
        "activity-date-boundary-at-start",
        "activity-date-boundary-before-end",
    }

    one_sided = client.get(url, params={
        "from_date": "2026-06-10",
        "search": "activity-date-boundary",
    })
    assert one_sided.status_code == 200, one_sided.text
    assert "activity-date-boundary-at-end" in {
        entry["description"] for entry in one_sided.json()["items"]
    }

    assert client.get(url, params={"from_date": "not-a-date"}).status_code == 422
    assert client.get(url, params={
        "from_date": "2026-06-11",
        "to_date": "2026-06-10",
    }).status_code == 422


def test_demo_credentials_are_only_disclosed_for_matching_local_demo_admin(client, monkeypatch):
    monkeypatch.setenv("WMS_ENV", "development")
    monkeypatch.setenv("WMS_DEMO_MODE", "true")
    monkeypatch.setenv("WMS_DEMO_PASSWORD", "Demo@12345")

    mismatched = client.get("/api/v1/auth/demo-accounts")
    assert mismatched.status_code == 200
    assert mismatched.json() == {"enabled": True, "setup_required": True, "accounts": []}

    with app.state.session_factory() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        original_hash = admin.password_hash
        seed_demo(db)
        assert admin.password_hash == original_hash
        admin.password_hash = hash_password("Demo@12345")
        store_manager_role = Role(name="Store Manager", permissions="[]")
        db.add(store_manager_role)
        db.flush()
        db.add(User(
            username="store-manager",
            password_hash=hash_password("Demo@12345"),
            display_name="Local Store Manager",
            role_id=store_manager_role.id,
        ))
        db.add(User(
            username="inactive-store-manager",
            password_hash=hash_password("Demo@12345"),
            display_name="Inactive Store Manager",
            role_id=store_manager_role.id,
            is_active=False,
        ))
        db.add(User(
            username="unconfigured-store-manager",
            password_hash=hash_password("Different-Local-Password"),
            display_name="Unconfigured Store Manager",
            role_id=store_manager_role.id,
        ))
        db.commit()

    configured = client.get("/api/v1/auth/demo-accounts")
    assert configured.status_code == 200
    assert configured.json()["accounts"] == [
        {
            "username": "admin",
            "password": "Demo@12345",
            "display_name": "Demo Administrator",
            "role": "Super Admin",
        },
        {
            "username": "store-manager",
            "password": "Demo@12345",
            "display_name": "Local Store Manager",
            "role": "Store Manager",
        },
    ]

    with TestClient(ClientAddressApp(app, ("198.51.100.1", 50001))) as remote_client:
        remote = remote_client.get("/api/v1/auth/demo-accounts")
    assert remote.json() == {"enabled": False, "setup_required": False, "accounts": []}

    monkeypatch.setenv("WMS_ENV", "production")
    production = client.get("/api/v1/auth/demo-accounts")
    assert production.json() == {"enabled": False, "setup_required": False, "accounts": []}


def test_demo_seed_is_skipped_when_disabled(monkeypatch):
    monkeypatch.setenv("WMS_SEED_DEMO_DATA", "false")
    seeded = []
    monkeypatch.setattr("app.main.seed_demo", lambda _db: seeded.append(True))

    async def run_lifespan():
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(run_lifespan())
    assert seeded == []


def test_dashboard_and_seeded_inventory_are_database_backed(client):
    with app.state.session_factory() as db:
        seed_demo(db)
    summary = client.get("/api/v1/dashboard/summary")
    assert summary.status_code == 200
    assert summary.json()["products"] == 14
    assert summary.json()["batches"] == 18
    assert summary.json()["physical_stock"] == 24183
    assert len(client.get("/api/v1/products").json()) == 14
    assert len(client.get("/api/v1/suppliers").json()) == 2
    assert len(client.get("/api/v1/customers").json()) == 2
    assert {batch["quality_status"] for batch in client.get("/api/v1/batches").json()} >= {"RELEASED", "QUARANTINED", "BLOCKED"}


def test_grn_post_creates_batch_stock_and_ledger_and_rejects_duplicate(client):
    payload = {
        "invoice_number": "TEST-INV-01",
        "invoice_date": "2026-12-04",
        "party_name": "Demo Supplier",
        "total_paise": 125000,
        "lines": [{
            "product_name": "BIVOGRID-100 TAB",
            "batch": "T262767",
            "quantity": 7,
            "expiry_date": "2028-06-30",
        }],
    }
    posted = client.post("/api/v1/grn", json=payload)
    assert posted.status_code == 201
    assert posted.json()["status"] == "RECEIVING"
    _complete_line_grn(client, posted.json()["id"])
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24190
    assert client.get("/api/v1/stock-movements").json()[0]["quantity"] == 7
    replay = client.post("/api/v1/grn", json=payload)
    assert replay.status_code == 201
    assert replay.json()["id"] == posted.json()["id"]
    assert replay.json()["replayed"] is True
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24190


def test_rfid_tag_qr_and_simulated_scan(client):
    created = client.post("/api/v1/rfid/tags", json={"product_id": 1, "batch_id": 1, "carton_code": "CARTON-01"})
    assert created.status_code == 201
    tag = created.json()
    assert tag["simulation"] is True
    assert client.get(f"/api/v1/rfid/tags/{tag['id']}/qr").headers["content-type"] == "image/png"
    scan = client.post("/api/v1/rfid/scans/simulate", json={"epc": tag["epc"]})
    assert scan.status_code == 200
    assert scan.json()["result"] == "TAG_FOUND"
    assert client.post("/api/v1/rfid/tags", json={"product_id": 1, "batch_id": 1, "epc": tag["epc"]}).status_code == 409


def test_invoice_parser_extracts_invoice_and_supplier_invoice_lines():
    fields = extract_invoice(
        "Invoice No CO2627/5211 Invoice Date 03-11-2026 Cases 1 Party Name SHREE SHYAM MEDICOS "
        "Grand Total 10994.00 BIVOGRID-100 TAB CATADOZE EYE DROP"
    )
    assert fields["invoice_number"] == "CO2627/5211"
    assert fields["grand_total_paise"] == 1_099_400
    assert fields["expected_cartons"] == 1
    assert len(fields["lines"]) == 2


def test_invoice_parser_keeps_cases_separate_from_large_line_quantity():
    fields = extract_invoice(
        "Invoice No PI-4800\nCases\n8\nS.N.\nHSN Code\nProduct Name\n"
        "1.\n4800\nPOLESTAR\n10/26\n10X1X10(ALU)\nSHOFI-OF TAB 200/200\n"
        "T260646G\n6/28\n30049039\n"
    )
    assert fields["expected_cartons"] == 8
    assert len(fields["lines"]) == 1
    assert fields["lines"][0]["quantity"] == 4800


def test_invoice_parser_does_not_read_a_later_table_value_as_carton_count():
    fields = extract_invoice(
        "Invoice No PI-EMPTY\nCases\nS.N.\nHSN Code\nProduct Name\n"
        "1.\n14\nPOLESTAR\n10/26\n10X1X10(ALU)\nSHOFI-OF TAB 200/200\n"
    )
    assert fields["expected_cartons"] is None


def test_invoice_parser_reads_batch_quantity_expiry_and_pack_from_line():
    fields = extract_invoice(
        "Invoice No CO2627/5211 Invoice Date 03-11-2026 Party Name SHREE SHYAM MEDICOS "
        "1. 30049039 BIVOGRID-100 TAB 480.00 10X1X10(BL) T262767 UNITED BIO "
        "7/26 6/28 30 450.00 60.00 0.00 2.50% 2.50%"
    )
    line = fields["lines"][0]
    assert line["hsn"] == "30049039"
    assert line["batch"] == "T262767"
    assert line["quantity"] == 30
    assert line["expiry_date"] == "2028-06-30"
    assert line["pack"] == "10X1X10(BL)"


def test_invoice_parser_handles_pdf_table_columns_read_out_of_order():
    fields = extract_invoice(
        "Invoice No CO2627/5211 Invoice Date 03-11-2026 Party Name SHREE SHYAM MEDICOS\n"
        "1.\n30\nUNITED BIO\n7/26\n10X1X10(BL)\nBIVOGRID-100 TAB\n480.00\n"
        "T262767\n6/28\n30049039\n450.00\n60.00\n2.\n25\nMMG HEALTH\n10/26\n"
        "25X1X10ML\nCATADOZE EYE DROP\n107.00\n26EJ05G\n9/28\n30044090\n100.00"
    )
    assert len(fields["lines"]) == 2
    assert fields["lines"][0]["batch"] == "T262767"
    assert fields["lines"][0]["quantity"] == 30
    assert fields["lines"][0]["manufacturer"] == "UNITED BIO"
    assert fields["lines"][1]["batch"] == "26EJ05G"
    assert fields["lines"][1]["pack"] == "25X1X10ML"
    assert fields["lines"][1]["quantity"] == 25


def test_searchable_pdf_is_extracted_without_posting_stock(client):
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((50, 50), "Invoice No CO2627/5211 Invoice Date 03-11-2026")
    page.insert_text((50, 80), "Party Name SHREE SHYAM MEDICOS Grand Total 10994.00")
    page.insert_text((50, 110), "BIVOGRID-100 TAB CATADOZE EYE DROP")
    contents = pdf.tobytes()
    response = client.post(
        "/api/v1/documents/extract",
        files={"file": ("sample.pdf", contents, "application/pdf")},
    )
    assert response.status_code == 200
    fields = response.json()
    assert fields["invoice_number"] == "CO2627/5211"
    assert fields["review_required"] is True
    assert len(fields["lines"]) == 2
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24183
    retry = client.post(
        "/api/v1/documents/extract",
        files={"file": ("sample-again.pdf", contents, "application/pdf")},
    )
    assert retry.status_code == 200
    assert retry.json()["document_id"] == fields["document_id"]


def test_grn_carton_and_item_verification_gate_stock_posting(client):
    before = client.get("/api/v1/dashboard/summary").json()["physical_stock"]
    staged = client.post("/api/v1/grn", json={
        "carton_mode": "MANUAL",
        "invoice_number": "CARTON-VERIFY-01",
        "party_name": "Verification Supplier",
        "expected_cartons": 2,
        "lines": [{
            "product_name": "BIVOGRID-100 TAB",
            "batch": "VERIFY-BATCH-01",
            "expiry_date": "2028-06-30",
            "quantity": 12,
        }],
    })
    assert staged.status_code == 201
    assert staged.json()["status"] == "RECEIVING"
    document_id = staged.json()["id"]
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before
    assert client.post("/api/v1/grn", json={
        "carton_mode": "MANUAL",
        "invoice_number": "CARTON-VERIFY-01",
        "expected_cartons": 2,
        "lines": [{
            "product_name": "BIVOGRID-100 TAB",
            "batch": "VERIFY-BATCH-01",
            "expiry_date": "2028-06-30",
            "quantity": 12,
        }],
    }).status_code == 409
    assert client.post(f"/api/v1/grn/{document_id}/cartons/verify", json={
        "carton_code": "   ",
    }).status_code == 422

    details = client.get(f"/api/v1/grn/{document_id}").json()
    line_id = details["lines"][0]["id"]
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    mismatch = client.post(f"/api/v1/grn/{document_id}/lines/{line_id}/verify", json={
        "verified_quantity": 11,
    })
    assert mismatch.status_code == 422  # A mismatch now requires explicit acknowledgement and reason.
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    correct = client.post(f"/api/v1/grn/{document_id}/lines/{line_id}/verify", json={
        "verified_quantity": 12,
    })
    assert correct.json()["verified"] is True
    assert client.post(f"/api/v1/grn/{document_id}/cartons/verify", json={
        "carton_code": "INBOUND-CARTON-001",
    }).status_code == 201
    assert client.post(f"/api/v1/grn/{document_id}/cartons/verify", json={
        "carton_code": "INBOUND-CARTON-001",
    }).status_code == 409
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    assert client.post(f"/api/v1/grn/{document_id}/cartons/verify", json={
        "carton_code": "INBOUND-CARTON-002",
    }).status_code == 201
    assert client.post(f"/api/v1/grn/{document_id}/cartons/verify", json={
        "carton_code": "INBOUND-CARTON-003",
    }).status_code == 409

    carton_rows = client.get(f"/api/v1/grn/{document_id}").json()["cartons"]
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    first_contents = client.put(f"/api/v1/storage/cartons/{carton_rows[0]['id']}/contents", json={
        "items": [{"grn_line_id": line_id, "quantity": 6}],
    })
    assert first_contents.status_code == 200
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    incomplete_total = client.put(f"/api/v1/storage/cartons/{carton_rows[1]['id']}/contents", json={
        "items": [{"grn_line_id": line_id, "quantity": 5}],
    })
    assert incomplete_total.status_code == 200
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    assert client.get(f"/api/v1/grn/{document_id}").json()["status"] == "RECEIVING"
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before
    complete_total = client.put(f"/api/v1/storage/cartons/{carton_rows[1]['id']}/contents", json={
        "items": [{"grn_line_id": line_id, "quantity": 6}],
    })
    assert complete_total.status_code == 200
    received = client.post(f"/api/v1/grn/{document_id}/receive")
    assert received.status_code == 200
    assert received.json()["status"] == "POSTED"
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before + 12
    assert client.post(f"/api/v1/grn/{document_id}/receive").status_code == 409
    received_batch = next(batch for batch in client.get("/api/v1/batches").json() if batch["batch_number"] == "VERIFY-BATCH-01")
    assert received_batch["quantity"] == 12
    assert received_batch["quality_status"] == "QUARANTINED"


def test_receiving_carton_count_can_be_corrected_but_not_below_scanned_cartons(client):
    payload = {
        "carton_mode": "MANUAL",
        "party_name": "Carton Count Supplier",
        "lines": [{
            "product_name": "SHOFI-OF TAB 200/200",
            "batch": "CARTON-COUNT-01",
            "expiry_date": "2028-06-30",
            "quantity": 4800,
        }],
    }
    staged = client.post("/api/v1/grn", json={
        **payload,
        "invoice_number": "CARTON-COUNT-CORRECTION-01",
        "expected_cartons": 8,
    })
    assert staged.status_code == 201
    document_id = staged.json()["id"]
    corrected = client.patch(f"/api/v1/grn/{document_id}/carton-count", json={
        "expected_cartons": 1,
    })
    assert corrected.status_code == 200
    assert corrected.json()["expected_cartons"] == 1
    assert client.get(f"/api/v1/grn/{document_id}").json()["expected_cartons"] == 1

    second = client.post("/api/v1/grn", json={
        **payload,
        "invoice_number": "CARTON-COUNT-CORRECTION-02",
        "expected_cartons": 2,
    })
    second_id = second.json()["id"]
    for code in ("COUNT-CARTON-01", "COUNT-CARTON-02"):
        assert client.post(f"/api/v1/grn/{second_id}/cartons/verify", json={
            "carton_code": code,
        }).status_code == 201
    rejected = client.patch(f"/api/v1/grn/{second_id}/carton-count", json={
        "expected_cartons": 1,
    })
    assert rejected.status_code == 409
    assert client.get(f"/api/v1/grn/{second_id}").json()["expected_cartons"] == 2


def _create_location(client, warehouse_id, level, code, name, parent_id=None, storage_letter=None):
    response = client.post(
        f"/api/v1/warehouses/{warehouse_id}/locations",
        json={
            "level": level,
            "code": code,
            "name": name,
            "parent_id": parent_id,
            "storage_letter": storage_letter,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _putaway_direct_grn(client, document_id, letter):
    _complete_line_grn(client, document_id, release=True)
    carton = client.get(f"/api/v1/grn/{document_id}").json()["cartons"][0]
    warehouse = client.get("/api/v1/warehouses").json()[0]
    locations = client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json()
    section = next(item for item in locations if item["level"] == "SECTION" and item["storage_letter"] == letter)
    code = f"TEST-{document_id}-{letter}"
    rack = _create_location(client, warehouse["id"], "RACK", f"{code}-R", "Putaway rack", section["id"])
    shelf = _create_location(client, warehouse["id"], "SHELF", f"{code}-S", "Putaway shelf", rack["id"])
    storage_bin = _create_location(client, warehouse["id"], "BIN", f"{code}-B", "Putaway bin", shelf["id"])
    result = client.post(f"/api/v1/storage/cartons/{carton['id']}/move", json={
        "location_id": storage_bin["id"], "reason": "Move from Basement to alphabetical bin",
    })
    assert result.status_code == 200, result.text
    return storage_bin


def test_alphabetical_suggestion_and_configurable_multiple_racks(client):
    created_a = client.post("/api/v1/products", json={"code": "TEST-A-01", "name": "ABIRITE 250"})
    created_b = client.post("/api/v1/products", json={"code": "TEST-B-01", "name": "B-Complex"})
    assert created_a.status_code == 201
    assert created_a.json()["suggested_section"] == "A"
    assert created_b.status_code == 201
    assert created_b.json()["suggested_section"] == "B"
    warehouse = client.get("/api/v1/warehouses").json()[0]
    ground = next(item for item in client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json() if item["level"] == "FLOOR")
    section_a = next(item for item in client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json() if item["storage_letter"] == "A")
    first_rack = _create_location(client, warehouse["id"], "RACK", "TEST-A-R01", "Rack A-01", section_a["id"])
    second_rack = _create_location(client, warehouse["id"], "RACK", "TEST-A-R02", "Rack A-02", section_a["id"])
    assert first_rack["parent_id"] == section_a["id"]
    assert second_rack["parent_id"] == section_a["id"]
    assert ground["level"] == "FLOOR"
    suggestion = client.get("/api/v1/storage/suggestions", params={"product_id": created_a.json()["id"]})
    assert suggestion.status_code == 200
    assert suggestion.json()["suggested_section"] == "A"
    assert suggestion.json()["suggested_location"] is None


def test_verified_grn_putaway_scan_search_and_location_movement(client):
    staged = client.post("/api/v1/grn", json={
        "carton_mode": "MANUAL",
        "invoice_number": "PUTAWAY-SCAN-01",
        "party_name": "Storage Test Supplier",
        "expected_cartons": 1,
        "lines": [{
            "product_name": "ABIRITE 250 PUTAWAY TEST",
            "batch": "PUTAWAY-BATCH-01",
            "expiry_date": "2028-06-30",
            "quantity": 8,
        }],
    })
    assert staged.status_code == 201
    grn_id = staged.json()["id"]
    receiving = client.get(f"/api/v1/grn/{grn_id}").json()
    line = receiving["lines"][0]
    client.post(f"/api/v1/grn/{grn_id}/cartons/verify", json={"carton_code": "PUTAWAY-CARTON-01"})
    carton = client.get(f"/api/v1/grn/{grn_id}").json()["cartons"][0]
    assert client.post(
        f"/api/v1/grn/{grn_id}/lines/{line['id']}/verify",
        json={"verified_quantity": 8},
    ).status_code == 200
    assert client.put(f"/api/v1/storage/cartons/{carton['id']}/contents", json={
        "items": [{"grn_line_id": line["id"], "quantity": 8}],
    }).status_code == 200
    assert client.post(f"/api/v1/grn/{grn_id}/receive").status_code == 200

    warehouse = client.get("/api/v1/warehouses").json()[0]
    locations = client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json()
    section_a = next(item for item in locations if item["storage_letter"] == "A")
    rack = _create_location(client, warehouse["id"], "RACK", "PUT-A-R01", "Rack A", section_a["id"])
    shelf = _create_location(client, warehouse["id"], "SHELF", "PUT-A-R01-S01", "Shelf A", rack["id"])
    bin_a = _create_location(client, warehouse["id"], "BIN", "PUT-A-R01-S01-B01", "Bin A", shelf["id"])
    assert not any(item["document_id"] == grn_id for item in client.get("/api/v1/storage/putaway").json())
    basement = client.get(f"/api/v1/storage/cartons/{carton['id']}").json()["location"]
    assert basement["name"] == "Basement"
    moved_to_section = client.post(f"/api/v1/storage/cartons/{carton['id']}/move", json={
        "location_id": bin_a["id"], "reason": "Move Basement carton to ground floor bin",
    })
    assert moved_to_section.status_code == 200, moved_to_section.text
    assert moved_to_section.json()["location"]["storage_letter"] == "A"
    search = client.get("/api/v1/storage/search", params={"q": "PUTAWAY-BATCH-01"})
    assert search.status_code == 200
    assert search.json()[0]["locations"][0]["code"] == bin_a["code"]

    rack_two = _create_location(client, warehouse["id"], "RACK", "PUT-A-R02", "Rack A-02", section_a["id"])
    shelf_two = _create_location(client, warehouse["id"], "SHELF", "PUT-A-R02-S01", "Shelf A-02", rack_two["id"])
    bin_two = _create_location(client, warehouse["id"], "BIN", "PUT-A-R02-S01-B01", "Bin A-02", shelf_two["id"])
    batch = next(item for item in client.get("/api/v1/batches").json() if item["batch_number"] == "PUTAWAY-BATCH-01")
    split_move = client.post("/api/v1/storage/move", json={
        "batch_id": batch["id"],
        "from_location_id": bin_a["id"],
        "to_location_id": bin_two["id"],
        "quantity": 3,
        "reason": "Aisle reorganization",
    })
    assert split_move.status_code == 409, split_move.text
    moved = client.post(f"/api/v1/storage/cartons/{carton['id']}/move", json={
        "location_id": bin_two["id"],
        "reason": "Aisle reorganization",
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["location"]["code"] == bin_two["code"]
    history = client.get("/api/v1/storage/movements").json()
    assert history[0]["movement_type"] == "CARTON_RELOCATION"
    assert history[0]["from_location"]["code"] == bin_a["code"]
    assert history[0]["to_location"]["code"] == bin_two["code"]
    tag = client.post("/api/v1/rfid/tags", json={
        "product_id": batch["product_id"],
        "batch_id": batch["id"],
    }).json()
    scan = client.post("/api/v1/rfid/scans/simulate", json={"epc": tag["epc"]})
    assert scan.status_code == 200
    assert bin_two["code"] in scan.json()["location"]


def test_mixed_carton_requires_designated_mixed_storage(client):
    staged = client.post("/api/v1/grn", json={
        "carton_mode": "MANUAL",
        "invoice_number": "MIXED-CARTON-01",
        "party_name": "Mixed Carton Supplier",
        "expected_cartons": 1,
        "lines": [
            {"product_name": "ALPHA MEDICINE MIXED", "batch": "MIX-A-01", "expiry_date": "2028-06-30", "quantity": 2},
            {"product_name": "BETA MEDICINE MIXED", "batch": "MIX-B-01", "expiry_date": "2028-06-30", "quantity": 3},
        ],
    })
    grn_id = staged.json()["id"]
    carton = client.post(f"/api/v1/grn/{grn_id}/cartons/verify", json={"carton_code": "MIXED-01"}).json()
    lines = client.get(f"/api/v1/grn/{grn_id}").json()["lines"]
    assigned = client.put(f"/api/v1/storage/cartons/{carton['id']}/contents", json={
        "items": [
            {"grn_line_id": lines[0]["id"], "quantity": 2},
            {"grn_line_id": lines[1]["id"], "quantity": 3},
        ],
    })
    assert assigned.status_code == 200
    assert assigned.json()["mixed"] is True
    for line in lines:
        checked = client.post(f"/api/v1/grn/{grn_id}/lines/{line['id']}/verify", json={"verified_quantity": line["expected_quantity"]})
        assert checked.status_code == 200
    warehouse = client.get("/api/v1/warehouses").json()[0]
    floor = next(item for item in client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json() if item["level"] == "FLOOR")
    mixed_location = _create_location(client, warehouse["id"], "MIXED", "WH01-GF-MIXED", "Mixed cartons", floor["id"])
    rejected = client.post(
        f"/api/v1/storage/cartons/{carton['id']}/location",
        json={"location_id": mixed_location["id"]},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["mixed"] is True
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}").json()["items"][1]["section"] == "B"
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/qr").headers["content-type"] == "image/png"
    carton_history = client.get(f"/api/v1/storage/cartons/{carton['id']}/movements").json()
    assert carton_history[0]["to_location"]["code"] == mixed_location["code"]


def test_grn_carton_verification_requires_purchase_write_permission(client):
    role = client.post("/api/v1/roles", json={
        "name": "GRN Read Only",
        "permissions": ["dashboard:read", "purchase:read"],
    })
    assert role.status_code == 201
    user = client.post("/api/v1/users", json={
        "username": "grn.viewer",
        "password": "Viewer-Password-2026",
        "display_name": "GRN Viewer",
        "role": "GRN Read Only",
    })
    assert user.status_code == 201
    login = client.post("/api/v1/auth/login", json={
        "username": "grn.viewer",
        "password": "Viewer-Password-2026",
    })
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    assert client.post("/api/v1/grn/1/cartons/verify", json={
        "carton_code": "NO-AUTH",
    }).status_code == 403


def test_manually_reviewed_document_posts_existing_document_and_inventory(client):
    pdf = fitz.open()
    pdf.new_page().insert_text((50, 50), "Invoice No MANUAL-REVIEW")
    response = client.post(
        "/api/v1/documents/extract",
        files={"file": ("unrecognized.pdf", pdf.tobytes(), "application/pdf")},
    )
    document = response.json()
    assert response.status_code == 200
    assert document["lines"] == []
    posted = client.post("/api/v1/grn", json={
        "document_id": document["document_id"],
        "invoice_number": "MANUAL-REVIEW",
        "party_name": "Reviewed Supplier",
        "lines": [{
            "product_name": "Manually Captured Medicine",
            "hsn": "30049099",
            "batch": "MANUAL-B1",
            "pack": "10X10",
            "expiry_date": "2028-12-31",
            "quantity": 12,
        }],
    })
    assert posted.status_code == 201
    assert posted.json()["id"] == document["document_id"]
    _complete_line_grn(client, posted.json()["id"])
    assert client.get("/api/v1/dashboard/summary").json()["pending_documents"] == 0
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24195


def test_sales_order_reserves_fefo_stock_then_dispatches_once(client):
    received = client.post("/api/v1/grn", json={
        "invoice_number": "FEFO-RECEIPT-01",
        "lines": [{
            "product_name": "BIVOGRID-100 TAB",
            "batch": "EARLY-1",
            "expiry_date": "2027-06-30",
            "quantity": 4,
        }],
    })
    assert received.status_code == 201
    putaway_location = _putaway_direct_grn(client, received.json()["id"], "B")
    payload = {
        "document_number": "DC-FEFO-01",
        "customer_id": client.get("/api/v1/customers").json()[0]["id"],
        "lines": [{"product_id": 1, "quantity": 6}],
    }
    created = client.post("/api/v1/sales/orders", json=payload)
    assert created.status_code == 201
    order_id = created.json()["id"]
    reserved = client.post(f"/api/v1/sales/orders/{order_id}/reserve", json={
        "client_operation_id": "reserve-core-fefo-01",
        "expected_order_version": created.json()["version"],
    })
    assert reserved.status_code == 200, reserved.text
    order = reserved.json()
    assert [item["batch"] for item in order["lines"][0]["allocations"]] == ["EARLY-1", "T262767"]
    assert [item["quantity"] for item in order["lines"][0]["allocations"]] == [4, 2]
    assert order["lines"][0]["allocations"][0]["location"]["code"] == putaway_location["code"]
    assert order["lines"][0]["allocations"][0]["location"]["section"] == "B"
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24187

    insufficient = client.post("/api/v1/sales/orders", json={
        "document_number": "DC-SHORT-01",
        "customer_id": client.get("/api/v1/customers").json()[0]["id"],
        "lines": [{"product_id": 1, "quantity": 29}],
    })
    assert insufficient.status_code == 201
    reservation_failure = client.post(f"/api/v1/sales/orders/{insufficient.json()['id']}/reserve", json={
        "client_operation_id": "reserve-core-short-01",
        "expected_order_version": insufficient.json()["version"],
    })
    assert reservation_failure.status_code == 409
    assert client.get("/api/v1/sales/orders").json()["total"] == 2

    assert client.post(f"/api/v1/sales/orders/{order_id}/dispatch").status_code == 409
    current = order
    for allocation in order["lines"][0]["allocations"]:
        picked = client.post(f"/api/v1/sales/orders/{order_id}/picks", json={
            "reservation_id": allocation["reservation_id"],
            "quantity": allocation["quantity"],
            "client_event_id": f"pick-core-{allocation['reservation_id']}-01",
            "expected_order_version": current["version"],
            "carton_id": allocation["carton_id"],
        })
        assert picked.status_code == 201, picked.text
        current = picked.json()["order"]
    assert current["status"] == "PICKED"
    dispatched = client.post(f"/api/v1/sales/orders/{order_id}/dispatch", json={
        "client_operation_id": "dispatch-core-fefo-01",
        "expected_order_version": current["version"],
        "operator_confirmation": True,
    })
    assert dispatched.status_code == 200
    assert dispatched.json()["status"] == "DISPATCHED"
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == 24181
    dispatch_movements = [
        movement for movement in client.get("/api/v1/stock-movements").json()
        if movement["movement_type"] == "DISPATCH"
    ]
    assert sorted(movement["quantity"] for movement in dispatch_movements) == [-4, -2]
    assert client.post(f"/api/v1/sales/orders/{order_id}/dispatch", json={
        "client_operation_id": "dispatch-core-fefo-second",
        "expected_order_version": current["version"],
        "operator_confirmation": True,
    }).status_code == 409


def test_sales_order_supports_fifo_by_receipt_time_and_fefo_by_expiry(client):
    base_expiry = date.today() + timedelta(days=1500)
    earlier_expiry = date.today() + timedelta(days=500)
    first_receipt = client.post("/api/v1/grn", json={
        "invoice_number": "FIFO-RECEIPT-01",
        "lines": [{
            "product_name": "FIFO Test Medicine",
            "batch": "FIFO-RECEIVED-FIRST",
            "expiry_date": base_expiry.isoformat(),
            "quantity": 5,
        }],
    })
    assert first_receipt.status_code == 201
    _putaway_direct_grn(client, first_receipt.json()["id"], "F")
    second_receipt = client.post("/api/v1/grn", json={
        "invoice_number": "FIFO-RECEIPT-02",
        "lines": [{
            "product_name": "FIFO Test Medicine",
            "batch": "FIFO-RECEIVED-SECOND",
            "expiry_date": earlier_expiry.isoformat(),
            "quantity": 5,
        }],
    })
    assert second_receipt.status_code == 201
    _putaway_direct_grn(client, second_receipt.json()["id"], "F")
    product = next(item for item in client.get("/api/v1/products").json() if item["name"] == "FIFO Test Medicine")

    fefo = client.post("/api/v1/sales/orders", json={
        "document_number": "DC-TEST-FEFO",
        "customer_id": client.get("/api/v1/customers").json()[0]["id"],
        "allocation_strategy": "FEFO",
        "lines": [{"product_id": product["id"], "quantity": 2}],
    })
    fifo = client.post("/api/v1/sales/orders", json={
        "document_number": "DC-TEST-FIFO",
        "customer_id": client.get("/api/v1/customers").json()[0]["id"],
        "allocation_strategy": "FIFO",
        "lines": [{"product_id": product["id"], "quantity": 2}],
    })
    assert fefo.status_code == 201
    assert fifo.status_code == 201
    fefo_reserved = client.post(f"/api/v1/sales/orders/{fefo.json()['id']}/reserve", json={
        "client_operation_id": "reserve-core-fefo-02",
        "expected_order_version": fefo.json()["version"],
    })
    fifo_reserved = client.post(f"/api/v1/sales/orders/{fifo.json()['id']}/reserve", json={
        "client_operation_id": "reserve-core-fifo-02",
        "expected_order_version": fifo.json()["version"],
    })
    assert fefo_reserved.status_code == 200
    assert fifo_reserved.status_code == 200
    assert fefo_reserved.json()["allocation_strategy"] == "FEFO"
    assert fifo_reserved.json()["allocation_strategy"] == "FIFO"
    assert fefo_reserved.json()["lines"][0]["allocations"][0]["batch"] == "FIFO-RECEIVED-SECOND"
    assert fifo_reserved.json()["lines"][0]["allocations"][0]["batch"] == "FIFO-RECEIVED-FIRST"
    invalid = client.post("/api/v1/sales/orders", json={
        "document_number": "DC-TEST-INVALID-STRATEGY",
        "customer_id": client.get("/api/v1/customers").json()[0]["id"],
        "allocation_strategy": "LIFO",
        "lines": [{"product_id": product["id"], "quantity": 1}],
    })
    assert invalid.status_code == 422


def test_packaged_desktop_origin_is_allowed_by_api_cors(client):
    response = client.options("/api/v1/health", headers={
        "Origin": "wms://app",
        "Access-Control-Request-Method": "GET",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "wms://app"


def test_login_is_required_and_role_permissions_are_enforced(client):
    client.headers.pop("Authorization")
    assert client.get("/api/v1/dashboard/summary").status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "incorrect"}).status_code == 401

    client.headers["Authorization"] = f"Bearer {client.post('/api/v1/auth/login', json={'username':'admin','password':TEST_ADMIN_PASSWORD}).json()['access_token']}"
    created_role = client.post("/api/v1/roles", json={"name": "Read Only QA", "permissions": ["dashboard:read"]})
    assert created_role.status_code == 201
    created_user = client.post("/api/v1/users", json={
        "username": "qa.viewer",
        "password": "QAViewer-Password-2026",
        "display_name": "QA Viewer",
        "role": "Read Only QA",
    })
    assert created_user.status_code == 201
    viewer_login = client.post("/api/v1/auth/login", json={
        "username": "qa.viewer",
        "password": "QAViewer-Password-2026",
    })
    assert viewer_login.status_code == 200
    client.headers["Authorization"] = f"Bearer {viewer_login.json()['access_token']}"
    assert client.get("/api/v1/dashboard/summary").status_code == 200
    assert client.post("/api/v1/products", json={"code": "DENIED", "name": "Denied Product"}).status_code == 403


def test_refresh_tokens_rotate_and_logout_revokes_them(client):
    client.headers.pop("Authorization")
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": TEST_ADMIN_PASSWORD})
    assert login.status_code == 200
    original_refresh = login.json()["refresh_token"]
    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": original_refresh})
    assert refreshed.status_code == 200
    assert refreshed.json()["refresh_token"] != original_refresh
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": original_refresh}).status_code == 401
    client.headers["Authorization"] = f"Bearer {refreshed.json()['access_token']}"
    assert client.post("/api/v1/auth/logout", json={"refresh_token": refreshed.json()["refresh_token"]}).status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refreshed.json()["refresh_token"]}).status_code == 401


def test_warehouse_hierarchy_product_batch_and_contacts_are_validated(client):
    warehouse_response = client.post("/api/v1/warehouses", json={
        "code": "WH02",
        "name": "Second Demo Warehouse",
        "address": "Fictional demo address",
    })
    assert warehouse_response.status_code == 201
    warehouse_id = warehouse_response.json()["id"]
    assert client.post("/api/v1/warehouses", json={
        "code": "WH02", "name": "Duplicate Warehouse",
    }).status_code == 409
    assert client.post(f"/api/v1/warehouses/{warehouse_id}/locations", json={
        "code": "ZONE-01", "name": "Zone 1", "level": "ZONE",
    }).status_code == 422

    floor = client.post(f"/api/v1/warehouses/{warehouse_id}/locations", json={
        "code": "GF", "name": "Ground Floor", "level": "FLOOR",
    })
    assert floor.status_code == 201
    zone = client.post(f"/api/v1/warehouses/{warehouse_id}/locations", json={
        "code": "GF-Z01", "name": "Loose Medicines", "level": "ZONE",
        "parent_id": floor.json()["id"],
    })
    assert zone.status_code == 201
    assert client.get(f"/api/v1/warehouses/{warehouse_id}/locations").json()[1]["parent_id"] == floor.json()["id"]

    created_product = client.post("/api/v1/products", json={
        "code": "CF-TEST-01", "name": "Test Medicine", "hsn": "30049099",
        "category": "Tablet", "unit": "strip", "purchase_price_paise": 1250,
        "selling_price_paise": 1500, "tax_rate_bps": 1200, "minimum_stock": 4,
        "reorder_level": 8, "mrp_paise": 1800,
    })
    assert created_product.status_code == 201
    product_id = created_product.json()["id"]
    assert client.get(f"/api/v1/products/{product_id}").json()["purchase_price_paise"] == 1250
    assert client.patch(f"/api/v1/products/{product_id}", json={"tax_rate_bps": 10001}).status_code == 422
    updated = client.patch(f"/api/v1/products/{product_id}", json={"manufacturer": "Demo Manufacturer"})
    assert updated.status_code == 200
    assert updated.json()["manufacturer"] == "Demo Manufacturer"

    batch = client.post("/api/v1/batches", json={
        "product_id": product_id, "batch_number": "TEST-B-01",
        "manufacturing_date": "2026-01-01", "expiry_date": "2027-01-01",
        "location": "GF-Z01",
    })
    assert batch.status_code == 201
    assert batch.json()["quantity"] == 0
    assert batch.json()["quality_status"] == "QUARANTINED"
    assert client.post("/api/v1/batches", json={
        "product_id": product_id, "batch_number": "EXPIRED",
        "expiry_date": "2020-01-01",
    }).status_code == 422

    supplier = client.post("/api/v1/suppliers", json={
        "code": "SUP-TEST-01", "name": "Demo Supplier",
        "email": "supplier@example.invalid",
    })
    assert supplier.status_code == 201
    assert client.patch(f"/api/v1/suppliers/{supplier.json()['id']}", json={"active": False}).json()["active"] is False
    customer = client.post("/api/v1/customers", json={
        "code": "CUS-TEST-01", "name": "Demo Customer",
    })
    assert customer.status_code == 201
    assert "CUS-TEST-01" in [item["code"] for item in client.get("/api/v1/customers").json()]


def test_password_change_requires_current_password_and_revokes_refresh_sessions(client):
    session = client.post("/api/v1/auth/login", json={
        "username": "admin", "password": TEST_ADMIN_PASSWORD,
    })
    old_refresh_token = session.json()["refresh_token"]
    assert client.post("/api/v1/auth/change-password", json={
        "current_password": "wrong-current-password",
        "new_password": "Changed-Password-2026",
    }).status_code == 400
    changed = client.post("/api/v1/auth/change-password", json={
        "current_password": TEST_ADMIN_PASSWORD,
        "new_password": "Changed-Password-2026",
    })
    assert changed.status_code == 200
    assert client.post("/api/v1/auth/login", json={
        "username": "admin", "password": TEST_ADMIN_PASSWORD,
    }).status_code == 401
    login = client.post("/api/v1/auth/login", json={
        "username": "admin", "password": "Changed-Password-2026",
    })
    assert login.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={
        "refresh_token": old_refresh_token,
    }).status_code == 401


def test_unused_product_and_zero_stock_batch_can_be_deleted(client):
    created = client.post("/api/v1/products", json={
        "code": "DELETE-TEST", "name": "Unused Test Product",
    })
    assert created.status_code == 201
    product_id = created.json()["id"]
    batch = client.post("/api/v1/batches", json={
        "product_id": product_id,
        "batch_number": "DELETE-BATCH",
        "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
    })
    assert batch.status_code == 201
    batch_id = batch.json()["id"]

    deleted_batch = client.delete(f"/api/v1/batches/{batch_id}")
    assert deleted_batch.status_code == 200
    assert deleted_batch.json() == {"id": batch_id, "deleted": True}
    deleted_product = client.delete(f"/api/v1/products/{product_id}")
    assert deleted_product.status_code == 200
    assert deleted_product.json() == {"id": product_id, "deleted": True}


def test_product_or_batch_with_stock_history_cannot_be_deleted(client):
    created = client.post("/api/v1/products", json={
        "code": "KEEP-TEST", "name": "Historical Test Product",
    })
    assert created.status_code == 201
    product_id = created.json()["id"]
    batch = client.post("/api/v1/batches", json={
        "product_id": product_id,
        "batch_number": "KEEP-BATCH",
        "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
    })
    assert batch.status_code == 201
    batch_id = batch.json()["id"]

    assert client.delete(f"/api/v1/products/{product_id}").status_code == 409
    with app.state.session_factory() as db:
        db.get(Batch, batch_id).quantity = 1
        db.commit()
    stocked = client.delete(f"/api/v1/batches/{batch_id}")
    assert stocked.status_code == 409
    assert "on-hand stock" in stocked.json()["detail"]
    with app.state.session_factory() as db:
        db.get(Batch, batch_id).quantity = 0
        db.commit()
    with app.state.session_factory() as db:
        document = Document(invoice_number="KEEP-HISTORY", status="REVIEW")
        db.add(document)
        db.flush()
        db.add(GrnLineItem(
            document_id=document.id,
            line_number=1,
            product_id=product_id,
            batch_id=batch_id,
            expected_quantity=1,
        ))
        db.commit()

    blocked = client.delete(f"/api/v1/batches/{batch_id}")
    assert blocked.status_code == 409
    assert "receiving history" in blocked.json()["detail"]
    assert batch_id in [item["id"] for item in client.get("/api/v1/batches").json()]


def test_grn_history_exposes_legacy_label_events_as_historical_only(client):
    with app.state.session_factory() as db:
        document = Document(invoice_number="LEGACY-LABEL-HISTORY", status="POSTED")
        db.add(document)
        db.flush()
        db.add(ReceivingAudit(
            document_id=document.id,
            action="legacy.carton_label_event",
            operator="legacy-operator",
            before_json="{}",
            after_json=json.dumps({
                "source": "carton_label_events",
                "source_id": 11,
                "event_type": "PHYSICAL_PRINT_CONFIRMED",
                "details": "Historical operator confirmation",
            }),
        ))
        db.commit()
        document_id = document.id

    response = client.get(f"/api/v1/grn/{document_id}/history")
    assert response.status_code == 200
    event = response.json()[0]
    assert event["action"] == "legacy.carton_label_event"
    assert event["after"]["event_type"] == "PHYSICAL_PRINT_CONFIRMED"
    assert "evidence_source" not in event


def test_rbac_routes_are_fail_closed_and_password_change_revokes_session(client):
    role_response = client.post("/api/v1/admin/roles", json={
        "code": "limited_dashboard",
        "display_name": "Limited Dashboard",
        "permission_codes": ["dashboard.read", "inventory.read"],
        "visible_modules": ["dashboard"],
    })
    assert role_response.status_code == 201, role_response.text
    role_id = role_response.json()["id"]
    permission_update = client.put(
        f"/api/v1/admin/roles/{role_id}/permissions",
        json={"permission_codes": ["dashboard.read", "inventory.read"]},
    )
    assert permission_update.status_code == 200, permission_update.text
    persisted_role = next(
        role for role in client.get("/api/v1/admin/roles").json()["items"]
        if role["id"] == role_id
    )
    assert set(persisted_role["permission_codes"]) == {"dashboard.read", "inventory.read"}

    user_response = client.post("/api/v1/admin/users", json={
        "full_name": "Limited Operator",
        "username": "limited.operator",
        "password": "Limited-Operator-Password-2026",
        "role_ids": [role_id],
        "must_change_password": True,
    })
    assert user_response.status_code == 201, user_response.text
    listed_user = next(
        user for user in client.get("/api/v1/admin/users", params={"search": "limited.operator"}).json()["items"]
        if user["id"] == user_response.json()["id"]
    )
    assert [role["id"] for role in listed_user["roles"]] == [role_id]

    login = client.post("/api/v1/auth/login", json={
        "username": "limited.operator",
        "password": "Limited-Operator-Password-2026",
    })
    assert login.status_code == 200
    token = login.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"

    current_user = client.get("/api/v1/auth/me")
    assert current_user.status_code == 200
    assert current_user.json()["permissions"] == ["dashboard.read", "inventory.read"]
    assert current_user.json()["navigation"]["dashboard"] is True
    assert current_user.json()["navigation"]["admin-users"] is False
    assert client.get("/api/v1/dashboard/summary").status_code == 403
    assert client.get("/api/v1/not-a-registered-route").status_code == 403

    changed = client.post("/api/v1/auth/change-password", json={
        "current_password": "Limited-Operator-Password-2026",
        "new_password": "Limited-Operator-Password-2027",
    })
    assert changed.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    renewed = client.post("/api/v1/auth/login", json={
        "username": "limited.operator",
        "password": "Limited-Operator-Password-2027",
    })
    assert renewed.status_code == 200
    client.headers["Authorization"] = f"Bearer {renewed.json()['access_token']}"
    assert client.get("/api/v1/dashboard/summary").status_code == 200
    assert client.get("/api/v1/admin/users").status_code == 403
    assert client.post("/api/v1/products", json={"name": "Unauthorized"}).status_code == 403


def test_reports_navigation_is_available_for_domain_report_readers(client):
    role_response = client.post("/api/v1/admin/roles", json={
        "code": "sales_report_reader",
        "display_name": "Sales Report Reader",
        "permission_codes": ["sales.read"],
        "visible_modules": ["reports"],
    })
    assert role_response.status_code == 201, role_response.text
    user_response = client.post("/api/v1/admin/users", json={
        "full_name": "Sales Report Reader",
        "username": "sales.report.reader",
        "password": "Sales-Report-Reader-2026",
        "role_ids": [role_response.json()["id"]],
        "must_change_password": False,
    })
    assert user_response.status_code == 201, user_response.text

    login = client.post("/api/v1/auth/login", json={
        "username": "sales.report.reader",
        "password": "Sales-Report-Reader-2026",
    })
    assert login.status_code == 200
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"

    current_user = client.get("/api/v1/auth/me")
    assert current_user.status_code == 200
    assert current_user.json()["navigation"]["reports"] is True
    assert client.get("/api/v1/reports/dispatches").status_code == 200
    assert client.get("/api/v1/reports/inventory").status_code == 403


def test_last_active_super_admin_cannot_be_archived(client):
    roles = client.get("/api/v1/admin/roles").json()["items"]
    super_role_id = next(role["id"] for role in roles if role["code"] == "super_admin")
    created = client.post("/api/v1/admin/users", json={
        "full_name": "Second Administrator",
        "username": "second.admin",
        "password": "Second-Administrator-Password-2026",
        "role_ids": [super_role_id],
        "must_change_password": False,
    })
    assert created.status_code == 201, created.text
    assert client.post(f"/api/v1/admin/users/{created.json()['id']}/deactivate").status_code == 200
    assert client.delete(f"/api/v1/admin/users/{created.json()['id']}").status_code == 409


def test_every_registered_api_route_has_an_explicit_permission_policy():
    public = {
        ("GET", "/api/v1/health"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/refresh"),
        ("GET", "/api/v1/auth/demo-accounts"),
    }
    unmapped = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1/"):
            continue
        concrete_path = re.sub(r"\{[^}]+\}", "1", path)
        for method in getattr(route, "methods", set()):
            if (method, concrete_path) in public:
                continue
            if permission_for_route(concrete_path, method) is None:
                unmapped.append(f"{method} {path}")
    assert unmapped == []


def test_database_reports_filter_and_paginate_stock_and_escape_csv_formulas(client):
    from app.models import Product

    with app.state.session_factory() as db:
        product = Product(
            code="REPORT-LOW-01",
            name="  =HYPERLINK(\"https://example.invalid\",\"unsafe\")",
            unit="pack",
            minimum_stock=8,
            reorder_level=5,
        )
        db.add(product)
        db.flush()
        db.add(Batch(
            product_id=product.id,
            batch_number="REPORT-BATCH-01",
            expiry_date=date(2027, 1, 15),
            quantity=3,
            quality_status="RELEASED",
        ))
        db.commit()
        product_id = product.id

    inventory = client.get("/api/v1/reports/inventory", params={
        "product_id": product_id, "page": 1, "page_size": 1,
    })
    assert inventory.status_code == 200, inventory.text
    assert inventory.json()["total"] == 1
    assert inventory.json()["items"][0]["on_hand_quantity"] == 3

    low_stock = client.get("/api/v1/reports/low-stock", params={"product_id": product_id})
    assert low_stock.status_code == 200, low_stock.text
    assert low_stock.json()["items"] == [{
        "product_id": product_id,
        "product_code": "REPORT-LOW-01",
        "product_name": '  =HYPERLINK("https://example.invalid","unsafe")',
        "unit": "pack",
        "minimum_stock": 8,
        "reorder_level": 5,
        "reorder_threshold": 5,
        "on_hand_quantity": 3,
    }]

    expiry = client.get("/api/v1/reports/expiry", params={
        "date_from": "2027-01-01", "date_to": "2027-01-31", "product_id": product_id,
    })
    assert expiry.status_code == 200, expiry.text
    assert expiry.json()["items"][0]["expiry_date"] == "2027-01-15"
    assert client.get("/api/v1/reports/expiry", params={
        "date_from": "2027-02-01", "date_to": "2027-01-01",
    }).status_code == 422
    assert client.get("/api/v1/reports/inventory", params={"page_size": 201}).status_code == 422

    exported = client.get("/api/v1/reports/inventory", params={
        "product_id": product_id, "format": "csv",
    })
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "'  =HYPERLINK" in exported.text
    assert "\n  =HYPERLINK" not in exported.text
    assert exported.headers["x-total-count"] == "1"


def test_database_reports_read_supported_operational_records_and_explain_gaps(client):
    from sqlalchemy import select

    from app.models import (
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

    with app.state.session_factory() as db:
        product = Product(code="REPORT-DATA-01", name="Report Data Product")
        db.add(product)
        db.flush()
        batch = Batch(
            product_id=product.id,
            batch_number="REPORT-DATA-BATCH",
            expiry_date=date(2028, 1, 1),
            quantity=12,
        )
        document = Document(
            document_type="PURCHASE_INVOICE",
            invoice_number="REPORT-INV-01",
            invoice_date="2026-01-02",
            party_name="Report Supplier",
            total_paise=4200,
            expected_cartons=3,
            status="RECEIVED",
        )
        db.add_all([batch, document])
        db.flush()
        carton = GrnCarton(document_id=document.id, carton_code="REPORT-CARTON-MOVE")
        db.add(carton)
        db.flush()
        destination = db.scalar(select(WarehouseLocation).order_by(WarehouseLocation.id))
        line = GrnLineItem(
            document_id=document.id,
            line_number=1,
            product_id=product.id,
            batch_id=batch.id,
            expected_quantity=9,
            verified_quantity=7,
            verified_by="report-test",
        )
        db.add(line)
        db.flush()
        order = SalesOrder(
            order_number="REPORT-ORDER-01",
            document_number="REPORT-CHALLAN-01",
            customer_name="Report Customer",
            status="DISPATCHED",
        )
        db.add(order)
        db.flush()
        db.add_all([
            SalesOrderLine(order_id=order.id, product_id=product.id, quantity=6),
            DispatchRecord(
                order_id=order.id,
                dispatch_number="REPORT-DISPATCH-01",
                status="DISPATCHED",
                dispatched_by="report-test",
            ),
            LedgerMovement(
                transaction_id="REPORT-TXN-01",
                product_id=product.id,
                batch_id=batch.id,
                quantity=12,
                movement_type="OPENING_BALANCE",
            ),
            LocationMovement(
                batch_id=batch.id,
                quantity=12,
                movement_type="REPORT_IMPORT",
                reference="REPORT-LOC-01",
            ),
            CartonLocationMovement(
                carton_id=carton.id,
                to_location_id=destination.id,
                reason="REPORT-CARTON-MOVE-REASON",
                created_by="report-test",
            ),
            ReceivingVariance(
                identity_key="report-variance-01",
                document_id=document.id,
                grn_line_id=line.id,
                expected_quantity=9,
                actual_quantity=7,
                variance_quantity=-2,
                variance_type="SHORTAGE",
                verified_by="report-test",
            ),
            RfidTag(
                epc="REPORT-EPC-0001",
                product_id=product.id,
                batch_id=batch.id,
                carton_code="REPORT-CARTON-01",
                status="GENERATED",
            ),
            LabelPrintEvent(
                job_id="REPORT-LABEL-01",
                status="FAILED",
                operator="report-test",
                detail="Printer unavailable",
                rfid_encoding_requested=True,
            ),
        ])
        db.commit()

    inward = client.get("/api/v1/reports/inward", params={"q": "REPORT-INV-01"})
    assert inward.status_code == 200, inward.text
    assert inward.json()["items"][0]["expected_quantity"] == 9
    assert inward.json()["items"][0]["verified_quantity"] == 7

    dispatches = client.get("/api/v1/reports/dispatches", params={"q": "REPORT-ORDER-01"})
    assert dispatches.status_code == 200, dispatches.text
    assert dispatches.json()["items"][0]["dispatch_number"] == "REPORT-DISPATCH-01"
    assert dispatches.json()["items"][0]["ordered_quantity"] == 6

    stock_moves = client.get("/api/v1/reports/stock-movements", params={
        "movement_type": "OPENING_BALANCE",
    })
    assert stock_moves.status_code == 200, stock_moves.text
    assert any(item["transaction_id"] == "REPORT-TXN-01" for item in stock_moves.json()["items"])

    location_moves = client.get("/api/v1/reports/location-movements", params={"q": "REPORT-LOC-01"})
    assert location_moves.status_code == 200, location_moves.text
    assert location_moves.json()["items"][0]["reference"] == "REPORT-LOC-01"

    carton_moves = client.get("/api/v1/reports/carton-movements", params={
        "q": "REPORT-CARTON-MOVE-REASON",
    })
    assert carton_moves.status_code == 200, carton_moves.text
    assert carton_moves.json()["items"][0]["carton_code"] == "REPORT-CARTON-MOVE"

    variances = client.get("/api/v1/reports/variances", params={
        "variance_type": "SHORTAGE", "status": "OPEN", "q": "REPORT-INV-01",
    })
    assert variances.status_code == 200, variances.text
    assert variances.json()["items"][0]["variance_quantity"] == -2

    tags = client.get("/api/v1/reports/rfid-tags", params={"q": "REPORT-EPC-0001"})
    assert tags.status_code == 200, tags.text
    assert tags.json()["items"][0]["epc"] == "REPORT-EPC-0001"

    labels = client.get("/api/v1/reports/label-prints", params={"status": "FAILED"})
    assert labels.status_code == 200, labels.text
    assert any(item["job_id"] == "REPORT-LABEL-01" for item in labels.json()["items"])

    capabilities = client.get("/api/v1/reports/capabilities")
    assert capabilities.status_code == 200, capabilities.text
    assert "sales_revenue_and_margin" in capabilities.json()["unsupported_metrics"]
    assert "live_rfid_reads" in capabilities.json()["unsupported_metrics"]


def test_report_routes_have_explicit_domain_read_permissions():
    expected = {
        "/api/v1/reports/capabilities": "inventory.read",
        "/api/v1/reports/inventory": "inventory.read",
        "/api/v1/reports/expiry": "inventory.read",
        "/api/v1/reports/low-stock": "inventory.read",
        "/api/v1/reports/inward": "grn.read",
        "/api/v1/reports/dispatches": "sales.read",
        "/api/v1/reports/stock-movements": "inventory.read",
        "/api/v1/reports/location-movements": "storage.read",
        "/api/v1/reports/carton-movements": "storage.read",
        "/api/v1/reports/variances": "variances.read",
        "/api/v1/reports/rfid-tags": "rfid.read",
        "/api/v1/reports/label-prints": "printer.read",
    }
    assert {
        path: permission_for_route(path, "GET")
        for path in expected
    } == expected


def test_super_admin_bootstrap_restores_all_permissions_and_navigation(client):
    with app.state.session_factory() as db:
        role = db.scalar(select(Role).where(Role.code == "super_admin"))
        assert role is not None
        permission_link = db.scalar(
            select(RolePermission).where(RolePermission.role_id == role.id).limit(1)
        )
        navigation = db.scalar(
            select(RoleNavigation).where(RoleNavigation.role_id == role.id).limit(1)
        )
        assert permission_link is not None
        assert navigation is not None
        db.delete(permission_link)
        navigation.sidebar_visible = False
        db.commit()

        bootstrap_rbac(db)
        db.commit()

        active_codes = set(db.scalars(
            select(Permission.code).where(Permission.is_active.is_(True))
        ).all())
        assert permissions_for_role(db, role.id) == active_codes
        assert all(
            row.sidebar_visible
            for row in db.scalars(
                select(RoleNavigation).where(RoleNavigation.role_id == role.id)
            ).all()
        )

    super_admin = next(
        role for role in client.get("/api/v1/admin/roles").json()["items"]
        if role["code"] == "super_admin"
    )
    assert set(super_admin["permission_codes"]) == active_codes
    assert all(super_admin["navigation"].values())
    assert client.get("/api/v1/reports/inventory").status_code == 200
