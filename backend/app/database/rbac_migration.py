import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.rbac import bootstrap_rbac
from app.database.session import Base
from app.models import DatabaseBackup, RbacMigration


RBAC_SCHEMA_VERSION = "rbac-v2"

_ADDITIVE_COLUMNS = {
    "roles": {
        "code": "VARCHAR(60)",
        "display_name": "VARCHAR(120) NOT NULL DEFAULT ''",
        "description": "VARCHAR(500) NOT NULL DEFAULT ''",
        "is_system_role": "BOOLEAN NOT NULL DEFAULT 0",
        "is_active": "BOOLEAN NOT NULL DEFAULT 1",
        "created_by": "INTEGER",
        "updated_by": "INTEGER",
        "updated_at": "TIMESTAMP",
    },
    "users": {
        "full_name": "VARCHAR(160) NOT NULL DEFAULT ''",
        "email": "VARCHAR(254) NOT NULL DEFAULT ''",
        "phone": "VARCHAR(32) NOT NULL DEFAULT ''",
        "is_system_user": "BOOLEAN NOT NULL DEFAULT 0",
        "must_change_password": "BOOLEAN NOT NULL DEFAULT 0",
        "authorization_version": "INTEGER NOT NULL DEFAULT 1",
        "archived_at": "TIMESTAMP",
        "created_by": "INTEGER",
        "updated_by": "INTEGER",
        "updated_at": "TIMESTAMP",
        "last_login_at": "TIMESTAMP",
        "password_changed_at": "TIMESTAMP",
    },
    "refresh_tokens": {
        "session_id": "VARCHAR(80)",
        "authorization_version": "INTEGER NOT NULL DEFAULT 1",
    },
    "audit_logs": {
        "actor_name": "VARCHAR(160) NOT NULL DEFAULT ''",
        "module": "VARCHAR(60) NOT NULL DEFAULT ''",
        "entity_type": "VARCHAR(80) NOT NULL DEFAULT ''",
        "entity_id": "VARCHAR(120) NOT NULL DEFAULT ''",
        "description": "VARCHAR(500) NOT NULL DEFAULT ''",
        "before_json": "TEXT NOT NULL DEFAULT '{}'",
        "after_json": "TEXT NOT NULL DEFAULT '{}'",
        "outcome": "VARCHAR(16) NOT NULL DEFAULT 'SUCCESS'",
        "source": "VARCHAR(16) NOT NULL DEFAULT 'APP'",
        "correlation_id": "VARCHAR(80) NOT NULL DEFAULT ''",
    },
    "label_print_events": {
        "rfid_encoding_requested": "BOOLEAN NOT NULL DEFAULT 0",
        "reprint_requested": "BOOLEAN NOT NULL DEFAULT 0",
    },
}


def _sqlite_path(engine: Engine) -> Path | None:
    if engine.dialect.name != "sqlite":
        return None
    raw_path = engine.url.database
    if not raw_path or raw_path == ":memory:":
        return None
    return Path(raw_path).expanduser().resolve()


def _identity(engine: Engine) -> str:
    if engine.dialect.name == "sqlite":
        path = _sqlite_path(engine)
        return f"sqlite:{path.name if path else 'in-memory'}"
    return f"{engine.dialect.name}:{engine.url.host or 'configured-server'}/{engine.url.database or ''}"


def _create_verified_backup(engine: Engine, database_path: Path) -> tuple[str, str, str]:
    if not database_path.exists() or database_path.stat().st_size == 0:
        return "", "", "empty_database"
    backup_dir = database_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"care-formulation-wms-pre-rbac-{timestamp}-{uuid4().hex[:8]}.sqlite"
    backup_path = backup_dir / filename
    source = sqlite3.connect(str(database_path), timeout=10)
    destination = sqlite3.connect(str(backup_path), timeout=10)
    try:
        source.backup(destination)
        result = destination.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise RuntimeError("Pre-migration backup failed its SQLite integrity check.")
        destination.commit()
    except Exception:
        destination.close()
        source.close()
        backup_path.unlink(missing_ok=True)
        raise
    destination.close()
    source.close()
    digest = hashlib.sha256(backup_path.read_bytes()).hexdigest()
    return filename, digest, "ok"


def _add_legacy_columns(engine: Engine) -> None:
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table_name, columns in _ADDITIVE_COLUMNS.items():
            if not inspector.has_table(table_name):
                continue
            existing = {column["name"] for column in inspector.get_columns(table_name)}
            for name, definition in columns.items():
                if name not in existing:
                    connection.exec_driver_sql(
                        f'ALTER TABLE "{table_name}" ADD COLUMN "{name}" {definition}'
                    )
        if inspector.has_table("roles"):
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_roles_code ON roles (code)"
            )
        if inspector.has_table("users"):
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_users_email ON users (email)"
            )
        if inspector.has_table("refresh_tokens"):
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_refresh_session_id ON refresh_tokens (session_id)"
            )
        if inspector.has_table("audit_logs"):
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_audit_module_outcome ON audit_logs (module, outcome)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_audit_correlation_id ON audit_logs (correlation_id)"
            )


def _backfill_snapshots(engine: Engine) -> None:
    with engine.begin() as connection:
        schema = inspect(connection)
        if schema.has_table("users"):
            connection.exec_driver_sql(
                "UPDATE users SET full_name = display_name WHERE full_name = ''"
            )
            connection.exec_driver_sql(
                "UPDATE users SET updated_at = created_at WHERE updated_at IS NULL"
            )
        if schema.has_table("roles"):
            connection.exec_driver_sql(
                "UPDATE roles SET display_name = name WHERE display_name = ''"
            )
            connection.exec_driver_sql(
                "UPDATE roles SET updated_at = CURRENT_TIMESTAMP WHERE updated_at IS NULL"
            )


def apply_rbac_migration(engine: Engine) -> dict:
    if inspect(engine).has_table("rbac_migrations"):
        with engine.connect() as connection:
            existing = connection.execute(
                select(RbacMigration.version).where(RbacMigration.version == RBAC_SCHEMA_VERSION)
            ).first()
        if existing:
            return {"already_applied": True, "version": RBAC_SCHEMA_VERSION}

    database_path = _sqlite_path(engine)
    backup_name = ""
    backup_checksum = ""
    backup_status = "not_supported"
    if database_path is not None:
        backup_name, backup_checksum, backup_status = _create_verified_backup(engine, database_path)
    elif engine.dialect.name == "sqlite":
        backup_status = "new_or_in_memory_database"
    elif os.getenv("WMS_RBAC_EXTERNAL_BACKUP_CONFIRMED", "").strip().lower() != "true":
        raise RuntimeError(
            "RBAC migration requires a verified database backup. For a remote database, "
            "create and verify a provider-native backup, then set WMS_RBAC_EXTERNAL_BACKUP_CONFIRMED=true "
            "for this migration process only."
        )

    _add_legacy_columns(engine)
    Base.metadata.create_all(bind=engine)
    _backfill_snapshots(engine)

    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with session_factory() as db:
        report = bootstrap_rbac(db)
        if backup_name:
            db.add(DatabaseBackup(
                filename=backup_name,
                database_identity=_identity(engine),
                schema_version=RBAC_SCHEMA_VERSION,
                created_by="system-migration",
                checksum_sha256=backup_checksum,
                integrity_result=backup_status,
            ))
        db.add(RbacMigration(
            version=RBAC_SCHEMA_VERSION,
            report_json=json.dumps(report, sort_keys=True),
        ))
        db.commit()
    return {
        "already_applied": False,
        "version": RBAC_SCHEMA_VERSION,
        "backup": backup_name or None,
        "backup_integrity": backup_status,
        **report,
    }
