import importlib.util
import json
import sqlite3
from pathlib import Path

_MIGRATION_PATH = Path(__file__).resolve().parents[1] / "scripts" / "migrate_receiving.py"
_MIGRATION_SPEC = importlib.util.spec_from_file_location("migrate_receiving", _MIGRATION_PATH)
assert _MIGRATION_SPEC and _MIGRATION_SPEC.loader
_MIGRATION = importlib.util.module_from_spec(_MIGRATION_SPEC)
_MIGRATION_SPEC.loader.exec_module(_MIGRATION)
_copy_legacy_audits = _MIGRATION._copy_legacy_audits
_copy_legacy_variances = _MIGRATION._copy_legacy_variances


def test_legacy_receiving_history_migrates_once_without_relabeling_print_evidence():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE grn_variances (
            id INTEGER PRIMARY KEY, document_id INTEGER, carton_id INTEGER,
            grn_line_id INTEGER, expected_quantity INTEGER, actual_quantity INTEGER,
            variance_quantity INTEGER, variance_type TEXT, reason TEXT, status TEXT,
            detected_by TEXT, detected_at TEXT, resolved_by TEXT, resolved_at TEXT,
            resolution_remarks TEXT
        );
        CREATE TABLE grn_variance_audits (
            id INTEGER PRIMARY KEY, variance_id INTEGER, action TEXT, details TEXT,
            actor TEXT, created_at TEXT
        );
        CREATE TABLE carton_label_events (
            id INTEGER PRIMARY KEY, carton_id INTEGER, event_type TEXT,
            actor TEXT, details TEXT, created_at TEXT
        );
        CREATE TABLE grn_cartons (id INTEGER PRIMARY KEY, document_id INTEGER);
        CREATE TABLE receiving_variances (
            id INTEGER PRIMARY KEY, identity_key TEXT UNIQUE, document_id INTEGER,
            grn_line_id INTEGER, carton_id INTEGER, expected_quantity INTEGER,
            actual_quantity INTEGER, variance_quantity INTEGER, variance_type TEXT,
            reason TEXT, status TEXT, verified_by TEXT, detected_at TEXT,
            resolved_by TEXT, resolved_at TEXT, resolution_remarks TEXT
        );
        CREATE TABLE receiving_audit (
            id INTEGER PRIMARY KEY, document_id INTEGER, carton_id INTEGER,
            action TEXT, before_json TEXT, after_json TEXT, operator TEXT,
            created_at TEXT
        );
        INSERT INTO grn_cartons VALUES (44, 22);
        INSERT INTO grn_variances VALUES (
            7, 22, 44, 33, 10, 9, -1, 'SHORTAGE', 'counted short', 'OPEN',
            'operator', '2026-01-01T00:00:00+00:00', '', NULL, ''
        );
        INSERT INTO grn_variance_audits VALUES (
            9, 7, 'DETECTED', '{"actual_quantity":9}', 'operator',
            '2026-01-01T00:00:00+00:00'
        );
        INSERT INTO carton_label_events VALUES (
            11, 44, 'PHYSICAL_PRINT_CONFIRMED', 'operator', 'manually confirmed',
            '2026-01-01T00:00:00+00:00'
        );
    """)
    tables = {
        "grn_variances", "grn_variance_audits", "carton_label_events",
        "grn_cartons",
    }

    assert _copy_legacy_variances(db, tables) == 1
    assert _copy_legacy_audits(db, tables) == 2
    assert _copy_legacy_variances(db, tables) == 0
    assert _copy_legacy_audits(db, tables) == 0

    variance = db.execute("SELECT * FROM receiving_variances").fetchone()
    assert variance["identity_key"] == "carton:44:line:33"
    assert variance["variance_quantity"] == -1
    migrated_events = db.execute(
        "SELECT action, after_json FROM receiving_audit ORDER BY id"
    ).fetchall()
    label_event = next(row for row in migrated_events if row["action"] == "legacy.carton_label_event")
    history = json.loads(label_event["after_json"])
    assert history["event_type"] == "PHYSICAL_PRINT_CONFIRMED"
    assert history["source_id"] == 11
    assert len(migrated_events) == 2
