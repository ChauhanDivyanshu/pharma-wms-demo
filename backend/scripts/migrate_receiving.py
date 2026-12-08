"""Backup-first SQLite migration; never resets stock or posted documents."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone


def _table_names(db):
    return {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _copy_legacy_variances(db, tables):
    if "grn_variances" not in tables:
        return 0

    required = {
        "id", "document_id", "carton_id", "grn_line_id", "expected_quantity",
        "actual_quantity", "variance_quantity", "variance_type", "reason",
        "status", "detected_by", "detected_at", "resolved_by", "resolved_at",
        "resolution_remarks",
    }
    columns = {row[1] for row in db.execute("PRAGMA table_info(grn_variances)")}
    if not required.issubset(columns):
        raise RuntimeError("Legacy GRN variance table has an unsupported schema; no variance history was migrated.")

    copied = 0
    for row in db.execute("""
        SELECT id, document_id, carton_id, grn_line_id, expected_quantity,
               actual_quantity, variance_quantity, variance_type, reason,
               status, detected_by, detected_at, resolved_by, resolved_at,
               resolution_remarks
        FROM grn_variances ORDER BY id
    """):
        identity_key = (
            f"carton:{row['carton_id']}:line:{row['grn_line_id']}"
            if row["carton_id"] is not None
            else f"line:{row['grn_line_id']}"
        )
        if db.execute(
            "SELECT 1 FROM receiving_variances WHERE identity_key = ?",
            (identity_key,),
        ).fetchone():
            continue

        values = (
            identity_key, row["document_id"], row["grn_line_id"], row["carton_id"],
            row["expected_quantity"], row["actual_quantity"], row["variance_quantity"],
            row["variance_type"], row["reason"] or "", row["status"],
            row["detected_by"] or "", row["detected_at"], row["resolved_by"] or "",
            row["resolved_at"], row["resolution_remarks"] or "",
        )
        if db.execute(
            "SELECT 1 FROM receiving_variances WHERE id = ?",
            (row["id"],),
        ).fetchone():
            db.execute("""
                INSERT INTO receiving_variances (
                    identity_key, document_id, grn_line_id, carton_id,
                    expected_quantity, actual_quantity, variance_quantity,
                    variance_type, reason, status, verified_by, detected_at,
                    resolved_by, resolved_at, resolution_remarks
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, values)
        else:
            db.execute("""
                INSERT INTO receiving_variances (
                    id, identity_key, document_id, grn_line_id, carton_id,
                    expected_quantity, actual_quantity, variance_quantity,
                    variance_type, reason, status, verified_by, detected_at,
                    resolved_by, resolved_at, resolution_remarks
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (row["id"], *values))
        copied += 1
    return copied


def _copy_legacy_audits(db, tables):
    copied = 0
    if "grn_variance_audits" in tables:
        for row in db.execute("""
            SELECT a.id, v.document_id, v.carton_id, a.action, a.details,
                   a.actor, a.created_at
            FROM grn_variance_audits a
            JOIN grn_variances v ON v.id = a.variance_id
            ORDER BY a.id
        """):
            try:
                details = json.loads(row["details"] or "{}")
            except json.JSONDecodeError:
                details = {"legacy_details": row["details"] or ""}
            before = details.get("before", {}) if isinstance(details, dict) else {}
            after = details.get("after", details) if isinstance(details, dict) else {"value": details}
            after_json = json.dumps(
                {"source": "grn_variance_audits", "source_id": row["id"], "details": after},
                separators=(",", ":"), sort_keys=True,
            )
            action = f"legacy.variance.{row['action']}"
            if db.execute(
                "SELECT 1 FROM receiving_audit WHERE action = ? AND after_json = ?",
                (action, after_json),
            ).fetchone():
                continue
            db.execute("""
                INSERT INTO receiving_audit (
                    document_id, carton_id, action, before_json, after_json,
                    operator, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                row["document_id"], row["carton_id"], action,
                json.dumps(before, separators=(",", ":"), sort_keys=True),
                after_json, row["actor"] or "", row["created_at"],
            ))
            copied += 1

    if "carton_label_events" in tables:
        for row in db.execute("""
            SELECT e.id, e.carton_id, c.document_id, e.event_type, e.actor,
                   e.details, e.created_at
            FROM carton_label_events e
            JOIN grn_cartons c ON c.id = e.carton_id
            ORDER BY e.id
        """):
            after_json = json.dumps({
                "source": "carton_label_events",
                "source_id": row["id"],
                "event_type": row["event_type"],
                "details": row["details"] or "",
            }, separators=(",", ":"), sort_keys=True)
            action = "legacy.carton_label_event"
            if db.execute(
                "SELECT 1 FROM receiving_audit WHERE action = ? AND after_json = ?",
                (action, after_json),
            ).fetchone():
                continue
            db.execute("""
                INSERT INTO receiving_audit (
                    document_id, carton_id, action, before_json, after_json,
                    operator, created_at
                ) VALUES (?, ?, ?, '{}', ?, ?, ?)
            """, (
                row["document_id"], row["carton_id"], action, after_json,
                row["actor"] or "", row["created_at"],
            ))
            copied += 1
    return copied


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="Existing SQLite database file")
    parser.add_argument("--backup", type=Path, help="New backup filename; must not exist")
    args = parser.parse_args()
    source = args.database.resolve()
    if not source.is_file():
        parser.error("Database does not exist. No empty database will be created by this migration.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = (args.backup or source.with_name(source.stem+f".before-cartons-{stamp}.db")).resolve()
    if source == backup or backup.exists():
        parser.error("Choose a new backup filename, different from the source database.")
    backup.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source) as db, sqlite3.connect(backup) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup verification failed; source has not been migrated")
    # Set the exact target before importing ORM modules that load environment files.
    os.environ["DATABASE_URL"] = f"sqlite:///{source.as_posix()}"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.database.session import Base, engine
    from app.database.legacy_schema import apply_additive_legacy_schema
    from app.models import entities  # noqa: F401 registers every model, no seed data
    apply_additive_legacy_schema(engine)
    Base.metadata.create_all(engine)
    with sqlite3.connect(source) as db:
        db.row_factory = sqlite3.Row
        tables = _table_names(db)
        migrated_variances = _copy_legacy_variances(db, tables)
        migrated_audits = _copy_legacy_audits(db, tables)
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"Post-migration integrity check failed. Restore the verified backup at {backup}")
        violations = db.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(f"Foreign key check found {len(violations)} violations. Keep the backup and review before starting.")
    engine.dispose()
    print(f"Backup: {backup}")
    print(
        "Receiving migration complete. Existing GRNs and inventory preserved; "
        f"migrated {migrated_variances} legacy variances and {migrated_audits} audit events. "
        "Legacy tables were retained. No demo records inserted."
    )


if __name__ == "__main__":
    main()
