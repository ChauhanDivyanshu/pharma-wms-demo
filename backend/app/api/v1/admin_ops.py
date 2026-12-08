import csv
import hashlib
import io
import os
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.rbac import write_audit
from app.database.session import get_db
from app.models import AuditLog, DatabaseBackup, RbacMigration, User

router = APIRouter(prefix="/api/v1/admin", tags=["administration"])


_RESET_TABLES = (
    "label_print_events",
    "receiving_audit",
    "receiving_variances",
    "sales_document_intakes",
    "sales_pick_events",
    "sales_order_events",
    "sales_idempotency_records",
    "dispatches",
    "stock_reservations",
    "carton_stock_balances",
    "inventory_location_balances",
    "location_movements",
    "carton_location_movements",
    "stock_ledger",
    "putaway_tasks",
    "grn_carton_items",
    "grn_cartons",
    "grn_line_items",
    "documents",
    "sales_order_lines",
    "sales_orders",
    "rfid_tags",
    "batches",
)


def _audit(request: Request, db: Session, action: str, *, resource: str, description: str = "") -> None:
    write_audit(
        db,
        actor=request.state.user,
        action=action,
        module="administration",
        entity_type="system",
        entity_id=resource,
        description=description,
        source="APP",
        correlation_id=request.state.correlation_id,
        remote_address=request.client.host if request.client else "",
    )


def _database_path(db: Session) -> Path:
    bind = db.get_bind()
    if bind.dialect.name != "sqlite":
        raise HTTPException(501, "Verified local backup is available only for SQLite databases")
    raw_path = bind.url.database
    if not raw_path or raw_path == ":memory:":
        raise HTTPException(409, "In-memory databases cannot be backed up")
    return Path(raw_path).expanduser().resolve()


def _backup_directory(database_path: Path) -> Path:
    configured = os.getenv("WMS_BACKUP_DIR", "").strip()
    directory = Path(configured).expanduser().resolve() if configured else database_path.parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise HTTPException(500, "Backup directory is not a trusted directory")
    try:
        os.chmod(directory, 0o700)
    except OSError:
        if os.name != "nt":
            raise
    return directory


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _database_identity(path: Path) -> str:
    return f"sqlite:{path.name}"


def _csv_safe(value: str) -> str:
    if value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return f"'{value}"
    return value


def _table_count(db: Session, table_name: str) -> int:
    if table_name not in inspect(db.get_bind()).get_table_names():
        return 0
    return int(db.execute(text(f'SELECT COUNT(*) FROM "{table_name}"')).scalar_one())


def _activity_date_bounds(from_date: str, to_date: str) -> tuple[datetime | None, datetime | None]:
    try:
        start_date = date.fromisoformat(from_date) if from_date else None
        end_date = date.fromisoformat(to_date) if to_date else None
    except ValueError as exc:
        raise HTTPException(422, "Dates must use YYYY-MM-DD format") from exc
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "Start date must not be after end date")

    local_tz = ZoneInfo("Asia/Kolkata")
    start = datetime.combine(start_date, time.min, local_tz).astimezone(timezone.utc) if start_date else None
    end = (
        datetime.combine(end_date + timedelta(days=1), time.min, local_tz).astimezone(timezone.utc)
        if end_date else None
    )
    return start, end


@router.get("/activity-logs")
def activity_logs(
    request: Request,
    actor: str = Query(default="", max_length=160),
    module: str = Query(default="", max_length=60),
    action: str = Query(default="", max_length=120),
    outcome: str = Query(default="", pattern="^(|SUCCESS|FAILED|DENIED|UNKNOWN)$"),
    source: str = Query(default="", pattern="^(|APP|API|SYSTEM|DEVICE)$"),
    from_date: str = Query(default="", max_length=10),
    to_date: str = Query(default="", max_length=10),
    search: str = Query(default="", max_length=160),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    query = select(AuditLog)
    start, end = _activity_date_bounds(from_date.strip(), to_date.strip())
    if actor.strip():
        query = query.where(func.lower(AuditLog.actor_name).like(f"%{actor.strip().casefold()}%"))
    if module:
        query = query.where(AuditLog.module == module)
    if action.strip():
        query = query.where(func.lower(AuditLog.action).like(f"%{action.strip().casefold()}%"))
    if outcome:
        query = query.where(AuditLog.outcome == outcome)
    if source:
        query = query.where(AuditLog.source == source)
    if start:
        query = query.where(AuditLog.created_at >= start)
    if end:
        query = query.where(AuditLog.created_at < end)
    if search.strip():
        term = f"%{search.strip().casefold()}%"
        query = query.where(
            func.lower(AuditLog.description).like(term)
            | func.lower(AuditLog.entity_id).like(term)
            | func.lower(AuditLog.resource).like(term)
            | func.lower(AuditLog.correlation_id).like(term)
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    entries = db.scalars(
        query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "items": [{
            "id": entry.id,
            "timestamp": entry.created_at.isoformat(),
            "actor": entry.actor_name,
            "user_id": entry.user_id,
            "action": entry.action,
            "module": entry.module,
            "entity_type": entry.entity_type,
            "entity_id": entry.entity_id,
            "description": entry.description,
            "outcome": entry.outcome,
            "source": entry.source,
            "correlation_id": entry.correlation_id,
            "remote_address": entry.remote_address,
        } for entry in entries],
        "page": page,
        "page_size": page_size,
        "total": total,
    }


@router.get("/activity-logs/export")
def export_activity_logs(
    request: Request,
    module: str = Query(default="", max_length=60),
    outcome: str = Query(default="", pattern="^(|SUCCESS|FAILED|DENIED|UNKNOWN)$"),
    from_date: str = Query(default="", max_length=10),
    to_date: str = Query(default="", max_length=10),
    db: Session = Depends(get_db),
):
    query = select(AuditLog)
    start, end = _activity_date_bounds(from_date.strip(), to_date.strip())
    if module:
        query = query.where(AuditLog.module == module)
    if outcome:
        query = query.where(AuditLog.outcome == outcome)
    if start:
        query = query.where(AuditLog.created_at >= start)
    if end:
        query = query.where(AuditLog.created_at < end)
    entries = db.scalars(query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(10_000)).all()
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("timestamp", "actor", "action", "module", "entity_type", "entity_id", "outcome", "source", "correlation_id", "description"))
    for entry in entries:
        writer.writerow((
            *(_csv_safe(value) for value in (
                entry.created_at.isoformat(), entry.actor_name, entry.action, entry.module,
                entry.entity_type, entry.entity_id, entry.outcome, entry.source,
                entry.correlation_id, entry.description,
            )),
        ))
    _audit(request, db, "audit.exported", resource="activity-logs", description=f"Exported {len(entries)} filtered audit records.")
    db.commit()
    return Response(
        output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="wms-activity-logs.csv"'},
    )


@router.get("/system/status")
def system_status(db: Session = Depends(get_db)):
    try:
        db.execute(select(1))
        database_status = "ready"
    except SQLAlchemyError:
        database_status = "unavailable"
    return {
        "application": "Care Formulation Pharma WMS",
        "version": "0.1.0",
        "environment": os.getenv("WMS_ENV", os.getenv("APP_ENV", "development")),
        "python": os.sys.version.split()[0],
        "database": database_status,
        "database_engine": db.get_bind().dialect.name,
    }


@router.get("/database/status")
def database_status(db: Session = Depends(get_db)):
    current_version = db.scalar(select(RbacMigration.version).order_by(RbacMigration.applied_at.desc()).limit(1))
    counts = {
        table: _table_count(db, table)
        for table in (
            "users", "roles", "products", "batches", "documents", "sales_orders",
            "rfid_tags", "audit_logs", "refresh_tokens",
        )
    }
    return {
        "engine": db.get_bind().dialect.name,
        "identity": _database_identity(_database_path(db)) if db.get_bind().dialect.name == "sqlite" and db.get_bind().url.database != ":memory:" else "sqlite:in-memory",
        "schema_version": current_version or "unversioned",
        "counts": counts,
    }


@router.get("/database/backups")
def list_backups(db: Session = Depends(get_db)):
    backups = db.scalars(select(DatabaseBackup).order_by(DatabaseBackup.created_at.desc())).all()
    return {"items": [{
        "filename": item.filename,
        "database_identity": item.database_identity,
        "schema_version": item.schema_version,
        "created_by": item.created_by,
        "created_at": item.created_at.isoformat(),
        "checksum_sha256": item.checksum_sha256,
        "integrity_result": item.integrity_result,
    } for item in backups]}


@router.post("/database/backup", status_code=201)
def create_database_backup(request: Request, db: Session = Depends(get_db)):
    database_path = _database_path(db)
    if not database_path.is_file():
        raise HTTPException(409, "Database file does not exist")
    directory = _backup_directory(database_path)
    created_at = datetime.now(timezone.utc)
    filename = f"care-formulation-wms-{created_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}.sqlite"
    backup_path = directory / filename
    source = sqlite3.connect(str(database_path), timeout=10)
    destination = sqlite3.connect(str(backup_path), timeout=10)
    verified = False
    try:
        source.backup(destination)
        result = destination.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise HTTPException(500, "Backup failed its SQLite integrity check")
        destination.commit()
        verified = True
    except sqlite3.Error as exc:
        backup_path.unlink(missing_ok=True)
        raise HTTPException(503, "SQLite could not produce a consistent backup") from exc
    finally:
        destination.close()
        source.close()
        if not verified:
            backup_path.unlink(missing_ok=True)
    checksum = _sha256(backup_path)
    version = db.scalar(select(RbacMigration.version).order_by(RbacMigration.applied_at.desc()).limit(1)) or ""
    record = DatabaseBackup(
        filename=filename,
        database_identity=_database_identity(database_path),
        schema_version=version,
        created_by=request.state.user.username,
        created_at=created_at,
        checksum_sha256=checksum,
        integrity_result="ok",
    )
    db.add(record)
    _audit(request, db, "database.backup_created", resource=filename, description="Created and verified a SQLite backup.")
    db.commit()
    return {
        "filename": filename,
        "created_at": created_at.isoformat(),
        "checksum_sha256": checksum,
        "integrity_result": "ok",
    }


@router.get("/database/backups/{filename}/download")
def download_database_backup(filename: str, request: Request, db: Session = Depends(get_db)):
    record = db.scalar(select(DatabaseBackup).where(DatabaseBackup.filename == filename))
    if record is None:
        raise HTTPException(404, "Backup not found")
    if not filename or Path(filename).name != filename:
        raise HTTPException(404, "Backup not found")
    directory = _backup_directory(_database_path(db)).resolve()
    backup_path = directory / filename
    if backup_path.parent != directory or not backup_path.is_file():
        raise HTTPException(404, "Backup file is unavailable")
    if _sha256(backup_path) != record.checksum_sha256:
        raise HTTPException(409, "Backup checksum does not match its verified record")
    _audit(request, db, "database.backup_downloaded", resource=filename, description="Downloaded a verified database backup.")
    db.commit()
    return FileResponse(backup_path, media_type="application/vnd.sqlite3", filename=filename)


@router.post("/database/reset/preview")
def preview_database_reset(
    request: Request,
    mode: str = Query(default="warehouse", pattern="^(warehouse|factory)$"),
    db: Session = Depends(get_db),
):
    tables = set(inspect(db.get_bind()).get_table_names())
    operational_counts = {
        table: _table_count(db, table)
        for table in _RESET_TABLES
        if table in tables
    }
    factory_counts = dict(operational_counts)
    will_update = {
        "refresh_tokens": _table_count(db, "refresh_tokens"),
    }
    if mode == "factory":
        for table in (
            "products", "suppliers", "customers", "warehouse_locations", "warehouses",
            "users", "user_roles", "refresh_tokens",
        ):
            if table in tables:
                factory_counts[table] = _table_count(db, table)
        super_admin_count = db.scalar(select(func.count(User.id)).where(
            User.is_active.is_(True),
            User.archived_at.is_(None),
            User.is_system_user.is_(True),
        )) or 0
        factory_counts["non_preserved_users"] = max(0, factory_counts.get("users", 0) - min(1, super_admin_count))
    return {
        "mode": mode,
        "requires_offline_cli": True,
        "will_delete": operational_counts if mode == "warehouse" else factory_counts,
        "will_revoke": will_update if mode == "warehouse" else {},
        "preserved": (
            ["users", "roles", "permissions", "audit_logs", "printer profile and vendor configuration"]
            if mode == "warehouse"
            else ["the executing Super Admin account and password", "roles", "permissions", "audit_logs", "verified backups", "printer profile and vendor configuration"]
        ),
        "confirmation_phrase": "RESET WAREHOUSE DATA" if mode == "warehouse" else "FACTORY RESET",
        "warning": "Preview only; no records were changed. Stop the WMS and use the protected offline CLI to execute a reset.",
    }
