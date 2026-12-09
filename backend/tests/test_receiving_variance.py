from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from test_core_workflows import client, _create_location
from app.main import app
from app.database.session import Base
from app.database.legacy_schema import apply_additive_legacy_schema
from app.models import Batch, Document, GrnCarton, GrnLineItem, LedgerMovement, Product, ReceivingVariance
from app.api.v1.receiving import receive_verified_grn


def new_grn(client, count=1, **overrides):
    payload = {"invoice_number": "NEW-CARTON-FLOW", "party_name": "Receiving Test Supplier",
               "expected_cartons": 1,
               "lines": [{"product_name": f"BETA PRODUCT {index}", "batch": f"BATCH-{index}",
                          "expiry_date": "2029-12-31", "quantity": 30} for index in range(count)]}
    payload.update(overrides)
    response = client.post("/api/v1/grn", json=payload)
    assert response.status_code == 201, response.text
    return payload, client.get(f"/api/v1/grn/{response.json()['id']}").json()


def verify(client, grn, carton, quantity, **extra):
    return client.post(f"/api/v1/grn/{grn['id']}/cartons/{carton['id']}/verify", json={
        "actual_quantity": quantity, "acknowledge_variance": True, "reason": "Counted on receipt", **extra})


def test_twelve_lines_create_twelve_unverified_cartons_and_creation_retry_is_idempotent(client):
    payload, grn = new_grn(client, count=12)
    assert grn["expected_cartons"] == 12
    assert grn["verified_cartons"] == 0
    assert len(grn["cartons"]) == 12
    assert len({c["epc"] for c in grn["cartons"]}) == 12
    assert len({c["grn_line_id"] for c in grn["cartons"]}) == 12
    assert all(c["actual_quantity"] is None and not c["verified"] for c in grn["cartons"])
    again = client.post("/api/v1/grn", json=payload)
    assert again.json()["id"] == grn["id"]
    assert again.json()["replayed"] is True
    assert client.post(f"/api/v1/grn/{grn['id']}/receive").status_code == 409
    for carton in grn["cartons"]:
        checked = verify(client, grn, carton, 30)
        assert checked.status_code == 200
    assert client.get(f"/api/v1/grn/{grn['id']}").json()["can_receive"] is True


def test_bulk_carton_verification_is_atomic_and_posts_actual_quantities_once(client):
    _, grn = new_grn(client, count=3, invoice_number="BULK-VERIFY-ATOMIC")
    cartons = grn["cartons"]
    invalid = client.post(f"/api/v1/grn/{grn['id']}/cartons/bulk-verify", json={
        "items": [
            {"carton_id": cartons[0]["id"], "actual_quantity": 30},
            {"carton_id": cartons[1]["id"], "actual_quantity": 24},
            {"carton_id": cartons[2]["id"], "actual_quantity": 30},
        ],
    })
    assert invalid.status_code == 422
    assert client.get(f"/api/v1/grn/{grn['id']}").json()["verified_cartons"] == 0

    before = client.get("/api/v1/dashboard/summary").json()["physical_stock"]
    verified = client.post(f"/api/v1/grn/{grn['id']}/cartons/bulk-verify", json={
        "items": [
            {"carton_id": cartons[0]["id"], "actual_quantity": 30},
            {"carton_id": cartons[1]["id"], "actual_quantity": 24,
             "acknowledge_variance": True, "reason": "Counted short"},
            {"carton_id": cartons[2]["id"], "actual_quantity": 0, "physically_present": False,
             "acknowledge_variance": True, "reason": "Carton not delivered"},
        ],
    })
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified_count"] == 3
    result = client.get(f"/api/v1/grn/{grn['id']}").json()
    assert result["verified_cartons"] == 3
    assert [carton["verification_status"] for carton in result["cartons"]] == ["MATCHED", "SHORTAGE", "MISSING"]
    assert sum(bool(carton["printable"]) for carton in result["cartons"]) == 2
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before

    received = client.post(f"/api/v1/grn/{grn['id']}/receive")
    assert received.status_code == 200, received.text
    assert received.json()["received_quantity"] == 54
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before + 54
    assert client.post(f"/api/v1/grn/{grn['id']}/receive").status_code == 409


@pytest.mark.parametrize("actual,status,delta", [(30, "MATCHED", 0), (24, "SHORTAGE", -6), (36, "EXCESS", 6)])
def test_actual_receipt_and_variance_match_shortage_excess(client, actual, status, delta):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    before = client.get("/api/v1/dashboard/summary").json()["physical_stock"]
    response = verify(client, grn, carton, actual)
    assert response.status_code == 200, response.text
    assert response.json()["verification_status"] == status
    assert response.json()["variance_quantity"] == delta
    label = client.get(f"/api/v1/storage/cartons/{carton['id']}/label")
    assert label.status_code == 200
    assert len(label.json()["qr_payload"]) <= 287
    assert label.json()["actual_quantity"] == actual
    qr_data = json.loads(label.json()["qr_payload"])
    assert qr_data["code"] == carton["carton_code"]
    assert qr_data["epc"] == carton["epc"]
    assert qr_data["items"][0]["qty"] == 24
    assert qr_data["items"][0]["product"] == carton["product"]
    assert qr_data["items"][0]["code"] == carton["product_code"]
    assert label.json()["epc"] == carton["epc"]
    # Both print button retries and verification retries retain one identity/case.
    verify(client, grn, carton, actual)
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json() == label.json()
    variances = client.get("/api/v1/variances").json()
    assert variances["total"] == (1 if delta else 0)
    if delta:
        assert variances["items"][0]["variance_quantity"] == delta
    received = client.post(f"/api/v1/grn/{grn['id']}/receive")
    assert received.status_code == 200, received.text
    assert received.json()["received_quantity"] == actual
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before + actual
    assert client.post(f"/api/v1/grn/{grn['id']}/receive").status_code == 409
    assert verify(client, grn, carton, actual+1).status_code == 409
    rows = [r for r in client.get("/api/v1/stock-movements").json() if carton["carton_code"] in r["reference"]]
    assert len(rows) == 1 and rows[0]["quantity"] == actual


@pytest.mark.parametrize("present", [False, True])
def test_missing_or_zero_received_record_full_shortage_without_a_label(client, present):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    checked = verify(client, grn, carton, 0, physically_present=present)
    assert checked.status_code == 200
    assert checked.json()["verification_status"] == ("MISSING" if not present else "SHORTAGE")
    assert checked.json()["printable"] is False
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/label").status_code == 409
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/qr").status_code == 409
    assert client.post(f"/api/v1/grn/{grn['id']}/receive").json()["received_quantity"] == 0
    assert client.get("/api/v1/variances").json()["items"][0]["shortage_quantity"] == 30
    assert not any(t["document_id"] == grn["id"] for t in client.get("/api/v1/storage/putaway").json())


@pytest.mark.parametrize("bad", [-1, 2.5, True, "24", None])
def test_quantity_strict_validation(client, bad):
    _, grn = new_grn(client)
    assert verify(client, grn, grn["cartons"][0], bad).status_code == 422


def test_variance_acknowledgement_correction_and_resolution_history(client):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    assert verify(client, grn, carton, 24, acknowledge_variance=False).status_code == 422
    assert verify(client, grn, carton, 24, reason="  ").status_code == 422
    assert verify(client, grn, carton, 24).status_code == 200
    record = client.get("/api/v1/variances").json()["items"][0]
    reviewed = client.patch(f"/api/v1/variances/{record['id']}", json={"status": "UNDER_REVIEW", "remarks": "Supplier contacted"})
    assert reviewed.status_code == 200
    assert verify(client, grn, carton, 30, reason="Second operator recounted").status_code == 200
    latest = client.get(f"/api/v1/variances/{record['id']}").json()
    assert latest["status"] == "RESOLVED"
    assert latest["variance_quantity"] == 0
    assert len(latest["history"]) >= 3
    assert client.get("/api/v1/variances").json()["total"] == 1
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()["epc"] == carton["epc"]


def test_repair_only_unverified_legacy_grn_preserves_database_records(client):
    _, grn = new_grn(client, count=12, carton_mode="MANUAL")
    assert not grn["cartons"]
    fixed = client.post(f"/api/v1/grn/{grn['id']}/repair-cartons")
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["carton_mode"] == "LINE"
    assert len(fixed.json()["cartons"]) == 12
    repeated = client.post(f"/api/v1/grn/{grn['id']}/repair-cartons")
    assert [c["id"] for c in repeated.json()["cartons"]] == [c["id"] for c in fixed.json()["cartons"]]
    _, ambiguous = new_grn(client, count=2, carton_mode="MANUAL", invoice_number="KEEP-SCANNED")
    scanned = client.post(f"/api/v1/grn/{ambiguous['id']}/cartons/verify", json={"carton_code": "EXISTING-CARTON"})
    assert scanned.status_code == 201
    assert client.post(f"/api/v1/grn/{ambiguous['id']}/repair-cartons").status_code == 409
    assert client.get(f"/api/v1/grn/{ambiguous['id']}").json()["cartons"][0]["id"] == scanned.json()["id"]


def test_repair_verified_manual_line_preserves_variance_and_enables_qr_printing(client):
    _, grn = new_grn(client, count=12, carton_mode="MANUAL", invoice_number="VERIFIED-LINE-REPAIR")
    line = grn["lines"][0]
    stock_before = client.get("/api/v1/dashboard/summary").json()["physical_stock"]
    verified = client.post(f"/api/v1/grn/{grn['id']}/lines/{line['id']}/verify", json={
        "verified_quantity": 24, "acknowledge_variance": True, "reason": "Six units short",
    })
    assert verified.status_code == 200
    variance_before = client.get("/api/v1/variances").json()
    assert variance_before["total"] == 1
    variance_id = variance_before["items"][0]["id"]

    repaired = client.post(f"/api/v1/grn/{grn['id']}/repair-cartons")
    assert repaired.status_code == 200, repaired.text
    result = repaired.json()
    assert result["carton_mode"] == "LINE"
    assert result["expected_cartons"] == 12
    assert len(result["cartons"]) == 12
    carton = next(item for item in result["cartons"] if item["grn_line_id"] == line["id"])
    assert carton["verified"] is True
    assert carton["actual_quantity"] == 24
    assert carton["verification_status"] == "SHORTAGE"
    assert carton["printable"] is True
    label = client.get(f"/api/v1/storage/cartons/{carton['id']}/label")
    assert label.status_code == 200
    assert label.json()["actual_quantity"] == 24
    qr_data = json.loads(label.json()["qr_payload"])
    assert qr_data["epc"] == carton["epc"]
    assert qr_data["items"][0]["qty"] == 24
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == stock_before

    variance_after = client.get("/api/v1/variances").json()
    assert variance_after["total"] == 1
    assert variance_after["items"][0]["id"] == variance_id
    corrected = client.post(f"/api/v1/grn/{grn['id']}/lines/{line['id']}/verify", json={
        "verified_quantity": 30,
    })
    assert corrected.status_code == 200
    assert client.get(f"/api/v1/variances/{variance_id}").json()["status"] == "RESOLVED"


def test_label_identity_scan_and_print_audit_are_not_physical_confirmation(client):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    assert client.get(f"/api/v1/storage/cartons/{carton['id']}/label").status_code == 409
    verify(client, grn, carton, 30)
    label_payload = client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()["qr_payload"]
    for scan in [f"WMS:CARTON:{carton['id']}", label_payload, json.dumps({"type": "CARTON", "carton_id": carton["id"]}), carton["epc"]]:
        lookup = client.get("/api/v1/storage/search", params={"q": scan})
        assert lookup.status_code == 200
        assert lookup.json()[0]["id"] == carton["id"]
    submitted = client.post(f"/api/v1/storage/cartons/{carton['id']}/print-events", json={
        "job_id": "job-01", "status": "SUBMITTED", "detail": "Vendor service accepted job",
        "expected_version": client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()["label_version"]})
    assert submitted.status_code == 200
    assert submitted.json()["evidence_source"] == "CLIENT_REPORTED_PRINTER_SERVICE"
    assert submitted.json()["status"] == "SUBMITTED"
    assert client.get(f"/api/v1/grn/{grn['id']}").json()["status"] == "RECEIVING"


def test_carton_putaway_updates_location_and_not_total_stock_twice(client):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    verify(client, grn, carton, 24)
    assert client.post(f"/api/v1/grn/{grn['id']}/receive").status_code == 200
    before = client.get("/api/v1/dashboard/summary").json()["physical_stock"]
    stored_carton = client.get(f"/api/v1/storage/cartons/{carton['id']}").json()
    assert stored_carton["location"]["name"] == "Basement"
    inventory_product = next(item for item in client.get("/api/v1/products").json() if item["code"] == carton["product_code"])
    assert inventory_product["available_stock"] == 24
    assert any(location["name"] == "Basement" and location["quantity"] == 24
               for location in inventory_product["stock_locations"])
    warehouse = client.get("/api/v1/warehouses").json()[0]
    locations = client.get(f"/api/v1/warehouses/{warehouse['id']}/locations").json()
    section = next(i for i in locations if i["level"] == "SECTION" and i["storage_letter"] == "B")
    rack = _create_location(client, warehouse["id"], "RACK", "VAR-B-R", "Rack B", section["id"])
    shelf = _create_location(client, warehouse["id"], "SHELF", "VAR-B-S", "Shelf B", rack["id"])
    storage = _create_location(client, warehouse["id"], "BIN", "VAR-B-B", "Bin B", shelf["id"])
    assert not any(t["carton_id"] == carton["id"] for t in client.get("/api/v1/storage/putaway").json())
    putaway = client.post(f"/api/v1/storage/cartons/{carton['id']}/move", json={
        "location_id": storage["id"], "reason": "Move carton from Basement to ground floor",
    })
    assert putaway.status_code == 200, putaway.text
    row = client.get(f"/api/v1/storage/cartons/{carton['id']}").json()
    assert row["location"]["id"] == storage["id"] and row["status"] == "STORED"
    assert client.get("/api/v1/dashboard/summary").json()["physical_stock"] == before


def test_concurrent_receipt_posting_changes_stock_once(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'concurrent.db'}", connect_args={"check_same_thread": False, "timeout": 20})
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, autoflush=False, expire_on_commit=False)
    with factory() as db:
        product = Product(code="C-ONE", name="Beta concurrent")
        db.add(product); db.flush()
        from datetime import date
        batch = Batch(product_id=product.id, batch_number="C-BATCH", expiry_date=date(2029,12,31), quantity=0)
        doc = Document(invoice_number="C-INV", carton_mode="LINE", expected_cartons=1, status="RECEIVING")
        db.add_all([batch, doc]); db.flush()
        line = GrnLineItem(document_id=doc.id, line_number=1, product_id=product.id, batch_id=batch.id, expected_quantity=30, verified_quantity=24)
        db.add(line); db.flush()
        from app.models.entities import utcnow
        carton = GrnCarton(document_id=doc.id, grn_line_id=line.id, carton_code="C-CTN", expected_quantity=30, actual_quantity=24, physically_present=True, quantity_verified_at=utcnow(), verification_status="SHORTAGE")
        db.add(carton); db.flush()
        from app.models import GrnCartonItem
        db.add(GrnCartonItem(carton_id=carton.id, grn_line_id=line.id, quantity=24)); db.commit()
        document_id, batch_id = doc.id, batch.id
    def complete():
        with factory() as db:
            try:
                receive_verified_grn(document_id, SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(username="test"))), db)
                return 200
            except HTTPException as error:
                db.rollback()
                return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: complete(), range(2)))
    assert sorted(results) == [200, 409]
    with factory() as db:
        assert db.get(Batch, batch_id).quantity == 24
        assert db.scalar(select(func.count(LedgerMovement.id))) == 1
    engine.dispose()


def test_additive_migration_preserves_legacy_rows_and_is_repeatable(tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as db:
        db.executescript("""
        CREATE TABLE documents (id INTEGER PRIMARY KEY, invoice_number TEXT, status TEXT, expected_cartons INTEGER);
        CREATE TABLE grn_cartons (id INTEGER PRIMARY KEY, document_id INTEGER, carton_code TEXT, verified_at TEXT);
        CREATE TABLE putaway_tasks (id INTEGER PRIMARY KEY, quantity INTEGER);
        INSERT INTO documents VALUES (1,'ORIGINAL','POSTED',1);
        INSERT INTO grn_cartons VALUES (8,1,'ORIGINAL-CARTON','2026-12-01');
        INSERT INTO putaway_tasks VALUES (9,24);
        """)
    engine = create_engine(f"sqlite:///{database}")
    apply_additive_legacy_schema(engine)
    apply_additive_legacy_schema(engine)
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT invoice_number,status,carton_mode FROM documents").fetchone() == ("ORIGINAL", "POSTED", "MANUAL")
        assert db.execute("SELECT carton_code,verified_at,actual_quantity FROM grn_cartons").fetchone() == ("ORIGINAL-CARTON", "2026-12-01", None)
        assert db.execute("SELECT quantity,carton_id FROM putaway_tasks").fetchone() == (24, None)
    engine.dispose()


def test_variance_permissions_and_report_export(client):
    _, grn = new_grn(client, party_name="=UNSAFEFORMULA()")
    verify(client, grn, grn["cartons"][0], 24)
    export = client.get("/api/v1/variances/export")
    assert export.status_code == 200
    assert "'=UNSAFEFORMULA()" in export.text
    auth = client.headers.pop("Authorization")
    assert client.get("/api/v1/variances").status_code == 401
    client.headers["Authorization"] = auth
    role = client.post("/api/v1/roles", json={"name": "ReportOnly", "permissions": ["reports:read"]}).json()
    client.post("/api/v1/users", json={"username": "reportuser", "password": "Report-Only-Password-2026", "display_name": "Reporter", "role": role["name"]})
    login = client.post("/api/v1/auth/login", json={"username": "reportuser", "password": "Report-Only-Password-2026"}).json()
    client.headers["Authorization"] = f"Bearer {login['access_token']}"
    report = client.get("/api/v1/variances")
    assert report.status_code == 200
    assert client.patch(f"/api/v1/variances/{report.json()['items'][0]['id']}", json={"status": "RESOLVED", "remarks": "Not authorized"}).status_code == 403


def test_carton_label_printing_and_rfid_encoding_have_separate_permissions(client):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    verify(client, grn, carton, 24)
    label = client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()

    role = client.post("/api/v1/admin/roles", json={
        "code": "qr_only_receiver",
        "display_name": "QR-only Receiver",
        "permission_codes": ["grn.read", "grn.print_qr"],
        "visible_modules": ["grn"],
    })
    assert role.status_code == 201, role.text
    user = client.post("/api/v1/admin/users", json={
        "full_name": "QR-only Operator",
        "username": "qr.only",
        "password": "Qr-Only-Operator-Password-2026",
        "role_ids": [role.json()["id"]],
        "must_change_password": False,
    })
    assert user.status_code == 201, user.text
    login = client.post("/api/v1/auth/login", json={
        "username": "qr.only",
        "password": "Qr-Only-Operator-Password-2026",
    })
    assert login.status_code == 200
    client.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
    event_url = f"/api/v1/storage/cartons/{carton['id']}/print-events"
    base = {
        "job_id": "qr-only-print",
        "status": "SUBMITTED",
        "expected_version": label["label_version"],
    }
    encoded = client.post(event_url, json={**base, "rfid_encoding_requested": True})
    assert encoded.status_code == 403
    plain = client.post(event_url, json={**base, "rfid_encoding_requested": False})
    assert plain.status_code == 200
    request_id = "request-qr-only"
    job_id = f"{request_id}:carton-{carton['id']}"
    authorized_job = {
        "id": f"carton-{carton['id']}",
        "labelVersion": label["label_version"],
        "qrData": label["qr_payload"],
        "epc": label["epc"],
        "productName": label["product_name"],
        "batchNumber": label["batch_number"],
        "expiryDate": label["expiry_date"],
        "quantity": label["actual_quantity"],
        "unit": label["unit"],
        "cartonCode": label["carton_code"],
        "grnNumber": label["grn_number"],
        "section": label["storage_section"],
    }
    submitted = client.post(event_url, json={
        "job_id": job_id,
        "status": "SUBMITTED",
        "expected_version": label["label_version"],
        "rfid_encoding_requested": False,
        "reprint_requested": False,
    })
    assert submitted.status_code == 200
    authorization = client.post("/api/v1/printer/authorize", json={
        "request_id": request_id,
        "job": authorized_job,
        "roll_type": "PLAIN",
        "reprint_requested": False,
    })
    assert authorization.status_code == 200, authorization.text
    assert authorization.json()["authorized"] is True
    assert authorization.json()["label_version"] == label["label_version"]
    denied_encoding = client.post("/api/v1/printer/authorize", json={
        "request_id": request_id,
        "job": authorized_job,
        "roll_type": "RFID",
        "reprint_requested": False,
    })
    assert denied_encoding.status_code == 403
    stale_job = {**authorized_job, "quantity": authorized_job["quantity"] + 1}
    stale = client.post("/api/v1/printer/authorize", json={
        "request_id": request_id,
        "job": stale_job,
        "roll_type": "PLAIN",
        "reprint_requested": False,
    })
    assert stale.status_code == 409
    reprint = client.post(event_url, json={
        **base, "job_id": "qr-reprint", "reprint_requested": True,
    })
    assert reprint.status_code == 403


def test_stale_print_snapshot_is_rejected_but_final_printer_evidence_survives_corrections(client):
    _, grn = new_grn(client)
    carton = grn["cartons"][0]
    verify(client, grn, carton, 30)
    first_label = client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()
    event_url = f"/api/v1/storage/cartons/{carton['id']}/print-events"
    assert client.post(event_url, json={"job_id": "physical-job-1", "status": "SUBMITTED",
        "expected_version": first_label["label_version"]}).status_code == 200
    verify(client, grn, carton, 24)
    assert client.post(event_url, json={"job_id": "physical-job-2", "status": "SUBMITTED",
        "expected_version": first_label["label_version"]}).status_code == 409
    current = client.get(f"/api/v1/storage/cartons/{carton['id']}/label").json()
    assert current["label_version"] != first_label["label_version"]
    # A late printer result belongs to the historical submitted job and must be
    # recorded even if the operator subsequently marks the carton missing.
    verify(client, grn, carton, 0, physically_present=False)
    final = client.post(event_url, json={"job_id": "physical-job-1", "status": "UNKNOWN",
        "detail": "Connection ended before physical output confirmation"})
    assert final.status_code == 200
    assert final.json()["status"] == "UNKNOWN"


def test_manual_carton_printability_tracks_verified_allocation_and_corrections(client):
    _, grn = new_grn(client, carton_mode="MANUAL", invoice_number="MANUAL-LABEL-CORRECTION")
    line = grn["lines"][0]
    scanned = client.post(f"/api/v1/grn/{grn['id']}/cartons/verify", json={"carton_code": "MANUAL-LABEL-01"})
    assert scanned.status_code == 201
    carton_id = scanned.json()["id"]
    verify_url = f"/api/v1/grn/{grn['id']}/lines/{line['id']}/verify"
    contents_url = f"/api/v1/storage/cartons/{carton_id}/contents"
    label_url = f"/api/v1/storage/cartons/{carton_id}/label"
    assert client.post(verify_url, json={"verified_quantity": 24, "acknowledge_variance": True,
        "reason": "Six packets short"}).status_code == 200
    assert client.put(contents_url, json={"items": [{"grn_line_id": line["id"], "quantity": 24}]}).status_code == 200
    initial = client.get(label_url)
    assert initial.status_code == 200
    assert initial.json()["quantity"] == 24
    carton = client.get(f"/api/v1/grn/{grn['id']}").json()["cartons"][0]
    assert carton["printable"] is True
    assert carton["verified_at"] is None  # Label eligibility does not invent a carton verification event.
    assert client.get(f"/api/v1/storage/cartons/{carton_id}").json()["label_available"] is True
    # The operator corrects the line; stale carton allocations must not print.
    assert client.post(verify_url, json={"verified_quantity": 20, "acknowledge_variance": True,
        "reason": "Recount found ten missing"}).status_code == 200
    assert client.get(label_url).status_code == 409
    assert client.get(f"/api/v1/grn/{grn['id']}").json()["cartons"][0]["printable"] is False
    assert client.get(f"/api/v1/storage/cartons/{carton_id}").json()["label_available"] is False
    assert client.put(contents_url, json={"items": [{"grn_line_id": line["id"], "quantity": 20}]}).status_code == 200
    revised = client.get(label_url)
    assert revised.status_code == 200 and revised.json()["quantity"] == 20
    assert revised.json()["epc"] == initial.json()["epc"]
    assert revised.json()["label_version"] != initial.json()["label_version"]
    assert client.get(f"/api/v1/grn/{grn['id']}").json()["cartons"][0]["printable"] is True


def test_manual_split_carton_label_waits_for_complete_line_allocation(client):
    _, grn = new_grn(client, carton_mode="MANUAL", expected_cartons=2, invoice_number="MANUAL-SPLIT-LABEL")
    line = grn["lines"][0]
    cartons = []
    for code in ["SPLIT-LABEL-1", "SPLIT-LABEL-2"]:
        cartons.append(client.post(f"/api/v1/grn/{grn['id']}/cartons/verify", json={"carton_code": code}).json())
    assert client.post(f"/api/v1/grn/{grn['id']}/lines/{line['id']}/verify", json={
        "verified_quantity": 24, "acknowledge_variance": True, "reason": "Six missing across cartons"}).status_code == 200
    for carton in cartons:
        assert client.put(f"/api/v1/storage/cartons/{carton['id']}/contents", json={"items": [
            {"grn_line_id": line["id"], "quantity": 10}]}).status_code == 200
    assert client.get(f"/api/v1/storage/cartons/{cartons[0]['id']}/label").status_code == 409
    assert client.put(f"/api/v1/storage/cartons/{cartons[1]['id']}/contents", json={"items": [
        {"grn_line_id": line["id"], "quantity": 14}]}).status_code == 200
    assert all(c["printable"] for c in client.get(f"/api/v1/grn/{grn['id']}").json()["cartons"])
    assert client.get(f"/api/v1/storage/cartons/{cartons[0]['id']}/label").json()["quantity"] == 10
    assert client.get(f"/api/v1/storage/cartons/{cartons[1]['id']}/label").json()["quantity"] == 14
