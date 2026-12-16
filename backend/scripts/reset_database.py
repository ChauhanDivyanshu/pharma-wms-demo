import argparse
import getpass
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import inspect, select, text

from app.core.rbac import is_super_admin
from app.core.security import verify_password
from app.database.rbac_migration import RBAC_SCHEMA_VERSION
from app.database.session import SessionLocal, acquire_database_lock, engine
from app.models import RbacMigration, Role, User


WAREHOUSE_RESET_TABLES = (
    "label_print_events",
    "carton_label_events",
    "receiving_audit",
    "receiving_variances",
    "sales_order_events",
    "sales_pick_events",
    "sales_idempotency_records",
    "dispatches",
    "stock_reservations",
    "carton_stock_balances",
    "inventory_location_balances",
    "location_movements",
    "carton_location_movements",
    "stock_ledger",
    "putaway_tasks",
    "grn_variances",
    "grn_carton_items",
    "grn_cartons",
    "grn_line_items",
    "documents",
    "sales_order_lines",
    "sales_orders",
    "sales_document_intakes",
    "rfid_tags",
    "batches",
)

FACTORY_RESET_TABLES = (
    "products",
    "suppliers",
    "customers",
    "warehouse_locations",
    "warehouses",
)


def _backup(database_path: Path) -> tuple[Path, str]:
    directory = Path(os.getenv("WMS_BACKUP_DIR", "")).expanduser().resolve() if os.getenv("WMS_BACKUP_DIR") else database_path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError("Backup destination is not a trusted directory.")
    try:
        os.chmod(directory, 0o700)
    except OSError:
        if os.name != "nt":
            raise
    filename = f"care-formulation-wms-pre-reset-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}.sqlite"
    backup_path = directory / filename
    source = sqlite3.connect(str(database_path), timeout=10)
    destination = sqlite3.connect(str(backup_path), timeout=10)
    try:
        source.backup(destination)
        integrity = destination.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError("The pre-reset backup failed SQLite integrity_check.")
        destination.commit()
    except Exception:
        destination.close()
        source.close()
        backup_path.unlink(missing_ok=True)
        raise
    destination.close()
    source.close()
    digest = hashlib.sha256()
    with backup_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return backup_path, digest.hexdigest()


def _child_first_reset_order(table_names: tuple[str, ...], inspector) -> list[str]:
    """Delete referencing tables before the rows they reference."""
    ordered: list[str] = []
    remaining = set(table_names)
    while remaining:
        ready = {
            table_name
            for table_name in remaining
            if not any(
                other != table_name
                and any(
                    foreign_key.get("referred_table") == table_name
                    for foreign_key in inspector.get_foreign_keys(other)
                )
                for other in remaining
            )
        }
        if not ready:
            # Cyclic/self-referencing constraints are deferred in the reset transaction.
            ordered.extend(table for table in table_names if table in remaining)
            break
        ordered.extend(table for table in table_names if table in ready)
        remaining.difference_update(ready)
    return ordered


def _reset(mode: str, username: str, password: str) -> Path:
    if engine.dialect.name != "sqlite" or not engine.url.database or engine.url.database == ":memory:":
        raise RuntimeError("Offline reset is supported only for a file-backed SQLite database.")
    database_path = Path(engine.url.database).expanduser().resolve()
    if not database_path.is_file():
        raise RuntimeError(f"Database file does not exist: {database_path}")
    acquire_database_lock()
    with SessionLocal() as db:
        migration = db.get(RbacMigration, RBAC_SCHEMA_VERSION)
        if migration is None:
            raise RuntimeError("RBAC schema migration is missing; start the WMS once before requesting reset.")
        user = db.scalar(select(User).where(User.username == username))
        if user is None or not user.is_active or user.archived_at is not None:
            raise RuntimeError("The selected account is not an active user.")
        if not is_super_admin(db, user):
            raise RuntimeError("Offline reset requires an active Super Admin account.")
        if not verify_password(password, user.password_hash):
            raise RuntimeError("Super Admin password verification failed.")
        super_role = db.scalar(select(Role).where(
            Role.code == "super_admin", Role.is_system_role.is_(True), Role.is_active.is_(True),
        ))
        if super_role is None:
            raise RuntimeError("Protected Super Admin role is not available.")
        admin_id = user.id
        admin_username = user.username
        super_role_id = super_role.id
        schema_version = migration.version

    backup_path, checksum = _backup(database_path)
    schema = inspect(engine)
    tables = set(schema.get_table_names())
    reset_tables = WAREHOUSE_RESET_TABLES
    if mode == "factory":
        reset_tables += FACTORY_RESET_TABLES
    reset_order = _child_first_reset_order(reset_tables, schema)
    with engine.begin() as connection:
        # Warehouse locations contain a self-reference, and some legacy schemas
        # contain cycles. All rows are cleared in this transaction, so validate
        # deferred references only at commit after the full reset is complete.
        connection.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
        if {"sales_document_intakes", "sales_orders"}.issubset(tables):
            connection.execute(text("UPDATE sales_orders SET source_document_id = NULL"))
            connection.execute(text("UPDATE sales_document_intakes SET order_id = NULL"))
        for table_name in reset_order:
            if table_name in tables:
                connection.execute(text(f'DELETE FROM "{table_name}"'))
        if mode == "factory":
            for table_name in ("refresh_tokens", "user_roles"):
                if table_name in tables:
                    connection.execute(text(f'DELETE FROM "{table_name}"'))
            connection.execute(
                text("UPDATE audit_logs SET user_id = NULL WHERE user_id != :user_id"),
                {"user_id": admin_id},
            )
            connection.execute(
                text("UPDATE role_permissions SET granted_by = NULL WHERE granted_by != :user_id"),
                {"user_id": admin_id},
            )
            connection.execute(
                text("UPDATE role_navigation SET updated_by = NULL WHERE updated_by != :user_id"),
                {"user_id": admin_id},
            )
            connection.execute(
                text("UPDATE roles SET created_by = NULL, updated_by = NULL "
                     "WHERE created_by != :user_id OR updated_by != :user_id"),
                {"user_id": admin_id},
            )
            connection.execute(
                text("UPDATE users SET created_by = NULL, updated_by = NULL WHERE id != :user_id"),
                {"user_id": admin_id},
            )
            connection.execute(
                text("UPDATE users SET role_id = :role_id, is_active = 1, is_system_user = 1, "
                     "authorization_version = authorization_version + 1, created_by = NULL, updated_by = NULL "
                     "WHERE id = :user_id"),
                {"role_id": super_role_id, "user_id": admin_id},
            )
            connection.execute(text("DELETE FROM users WHERE id != :user_id"), {"user_id": admin_id})
            connection.execute(
                text("INSERT INTO user_roles (user_id, role_id, assigned_by, created_at) "
                     "VALUES (:user_id, :role_id, :user_id, :created_at)"),
                {
                    "user_id": admin_id,
                    "role_id": super_role_id,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        else:
            connection.execute(
                text("UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE revoked_at IS NULL")
            )

        marker_json = connection.execute(
            text("SELECT report_json FROM rbac_migrations WHERE version = :version"),
            {"version": RBAC_SCHEMA_VERSION},
        ).scalar_one()
        report = json.loads(marker_json or "{}")
        report["last_reset"] = {
            "mode": mode,
            "at": datetime.now(timezone.utc).isoformat(),
            "by": admin_username,
            "demo_seed_disabled": True,
        }
        connection.execute(
            text("UPDATE rbac_migrations SET report_json = :report WHERE version = :version"),
            {"report": json.dumps(report, sort_keys=True), "version": RBAC_SCHEMA_VERSION},
        )
        connection.execute(
            text(
                "INSERT INTO database_backups "
                "(filename, database_identity, schema_version, created_by, created_at, checksum_sha256, integrity_result) "
                "VALUES (:filename, :identity, :version, :actor, :created_at, :checksum, 'ok')"
            ),
            {
                "filename": backup_path.name,
                "identity": f"sqlite:{database_path.name}",
                "version": schema_version,
                "actor": admin_username,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "checksum": checksum,
            },
        )
        connection.execute(
            text(
                "INSERT INTO audit_logs "
                "(user_id, actor_name, action, module, entity_type, entity_id, description, "
                "before_json, after_json, outcome, source, correlation_id, resource, remote_address, created_at) "
                "VALUES (:user_id, :actor, 'database.reset_completed', 'database', 'database', :mode, "
                "'Offline database reset completed after verified backup.', '{}', :after, 'SUCCESS', "
                "'SYSTEM', :correlation, :resource, '', :created_at)"
            ),
            {
                "user_id": admin_id,
                "actor": admin_username,
                "mode": mode,
                "after": json.dumps({"mode": mode, "backup": backup_path.name}, sort_keys=True),
                "correlation": uuid4().hex,
                "resource": f"database:{mode}",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    return backup_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Safely reset WMS data while preserving a verified backup.")
    parser.add_argument("--mode", choices=("warehouse", "factory"), required=True)
    parser.add_argument("--username", default=os.getenv("WMS_ADMIN_USERNAME", "admin"))
    parser.add_argument("--confirm", required=True, help="Exact phrase shown in the reset preview.")
    args = parser.parse_args()
    expected_phrase = "RESET WAREHOUSE DATA" if args.mode == "warehouse" else "FACTORY RESET"
    if args.confirm != expected_phrase:
        print(f"Confirmation mismatch. Required phrase: {expected_phrase}", file=sys.stderr)
        return 2
    print("WARNING: stop the WMS backend and Electron app before continuing.")
    if input("Type STOPPED to confirm the application is offline: ").strip() != "STOPPED":
        print("Reset cancelled.", file=sys.stderr)
        return 2
    if sys.stdin.isatty():
        password = getpass.getpass("Super Admin password: ")
    else:
        print("Super Admin password: ", end="", flush=True)
        password = sys.stdin.readline().rstrip("\r\n")
    try:
        backup_path = _reset(args.mode, args.username, password)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Reset failed safely: {exc}", file=sys.stderr)
        return 1
    print(f"{args.mode.title()} reset complete. Verified backup: {backup_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
