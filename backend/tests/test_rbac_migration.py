import sqlite3
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.database.rbac_migration import RBAC_SCHEMA_VERSION, apply_rbac_migration
from app.database.session import Base
from app.models import (
    Batch, DatabaseBackup, Document, GrnCarton, GrnLineItem, Permission, Product,
    RefreshToken, RbacMigration, Role, SalesDocumentIntake, SalesOrder, User, UserRole,
)
from app.models.entities import utcnow
from app.services.demo_seed import seed_demo


def test_existing_sqlite_migrates_after_verified_backup_and_is_idempotent(tmp_path):
    database_path = tmp_path / "legacy-wms.sqlite"
    migration_engine = create_engine(f"sqlite:///{database_path}")
    with migration_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE roles (id INTEGER PRIMARY KEY, name VARCHAR(60) NOT NULL UNIQUE, permissions TEXT NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(80) NOT NULL UNIQUE, "
            "password_hash VARCHAR(255) NOT NULL, display_name VARCHAR(120) NOT NULL, "
            "role_id INTEGER NOT NULL REFERENCES roles(id), is_active BOOLEAN NOT NULL, "
            "failed_login_count INTEGER NOT NULL DEFAULT 0, locked_until TIMESTAMP, created_at TIMESTAMP NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE refresh_tokens (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), "
            "token_hash VARCHAR(64) NOT NULL UNIQUE, expires_at TIMESTAMP NOT NULL, revoked_at TIMESTAMP, "
            "created_at TIMESTAMP NOT NULL)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), "
            "action VARCHAR(120) NOT NULL, remote_address VARCHAR(64) NOT NULL, created_at TIMESTAMP NOT NULL)"
        )
        connection.exec_driver_sql(
            "INSERT INTO roles (id,name,permissions) VALUES (1,'Super Admin','[\"*\"]')"
        )
        connection.exec_driver_sql(
            "INSERT INTO users (id,username,password_hash,display_name,role_id,is_active,created_at) "
            "VALUES (1,'admin','legacy-hash','Legacy Admin',1,1,CURRENT_TIMESTAMP)"
        )

    result = apply_rbac_migration(migration_engine)
    assert result["already_applied"] is False
    assert result["backup"]
    assert result["backup_integrity"] == "ok"
    assert "pre-rbac" in result["backup"].lower()

    backup_path = database_path.parent / "backups" / result["backup"]
    assert backup_path.is_file()
    with sqlite3.connect(backup_path) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        old_columns = {row[1] for row in backup.execute("PRAGMA table_info(users)")}
        assert "authorization_version" not in old_columns
        assert backup.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='rbac_migrations'"
        ).fetchone() is None

    inspector = inspect(migration_engine)
    assert "rbac_migrations" in inspector.get_table_names()
    assert "authorization_version" in {column["name"] for column in inspector.get_columns("users")}
    factory = sessionmaker(bind=migration_engine, expire_on_commit=False)
    with factory() as db:
        admin = db.get(User, 1)
        super_admin = db.get(Role, admin.role_id)
        assert super_admin.code == "super_admin"
        assert db.scalar(select(UserRole.id).where(
            UserRole.user_id == admin.id,
            UserRole.role_id == super_admin.id,
        )) is not None
        assert db.scalar(select(Permission.id).where(Permission.code == "grn.read")) is not None
        assert db.scalar(select(DatabaseBackup.id).where(
            DatabaseBackup.filename == result["backup"],
            DatabaseBackup.integrity_result == "ok",
        )) is not None

    repeated = apply_rbac_migration(migration_engine)
    assert repeated == {"already_applied": True, "version": RBAC_SCHEMA_VERSION}
    migration_engine.dispose()


def _run_disposable_reset(tmp_path, monkeypatch, mode: str):
    database_path = tmp_path / f"{mode}-reset.sqlite"
    password = "Disposable-Admin-Password-2026"
    monkeypatch.setenv("WMS_ADMIN_PASSWORD", password)
    monkeypatch.setenv("WMS_DEMO_MODE", "false")
    monkeypatch.setenv("WMS_SEED_DEMO_DATA", "false")
    backup_directory = tmp_path / "verified-backups"
    monkeypatch.setenv("WMS_BACKUP_DIR", str(backup_directory))
    isolated_engine = create_engine(f"sqlite:///{database_path}")
    Base.metadata.create_all(isolated_engine)
    if mode == "factory":
        with isolated_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE carton_label_events ("
                "id INTEGER PRIMARY KEY, carton_id INTEGER NOT NULL REFERENCES grn_cartons(id), "
                "event_type VARCHAR(32) NOT NULL, actor VARCHAR(80) NOT NULL, "
                "details VARCHAR(240) NOT NULL, created_at DATETIME NOT NULL)"
            )
    isolated_sessions = sessionmaker(bind=isolated_engine, autoflush=False, expire_on_commit=False)
    with isolated_sessions() as db:
        seed_demo(db)
        admin = db.scalar(select(User).where(User.username == "admin"))
        assert admin is not None
        db.add(RefreshToken(
            user_id=admin.id,
            token_hash=("a" if mode == "warehouse" else "b") * 64,
            session_id=f"reset-test-{mode}",
            authorization_version=admin.authorization_version,
            expires_at=utcnow() + timedelta(days=1),
        ))
        db.add(RbacMigration(version=RBAC_SCHEMA_VERSION, report_json="{}"))
        if mode == "factory":
            product = db.scalar(select(Product))
            assert product is not None
            batch = db.scalar(select(Batch).where(Batch.product_id == product.id))
            assert batch is not None
            document = Document(invoice_number="RESET-TEST-GRN")
            db.add(document)
            db.flush()
            line = GrnLineItem(
                document_id=document.id,
                line_number=1,
                product_id=product.id,
                batch_id=batch.id,
                expected_quantity=1,
            )
            db.add(line)
            db.flush()
            carton = GrnCarton(
                document_id=document.id,
                carton_code="RESET-TEST-CARTON",
                grn_line_id=line.id,
            )
            db.add(carton)
            db.flush()
            intake = SalesDocumentIntake(
                original_filename="challan.pdf",
                storage_name="reset-test-challan.pdf",
                content_hash="c" * 64,
                mime_type="application/pdf",
                byte_size=10,
                uploaded_by=admin.id,
            )
            db.add(intake)
            db.flush()
            order = SalesOrder(
                order_number="SO-RESET-TEST",
                customer_name="Reset test customer",
                source_document_id=intake.id,
            )
            db.add(order)
            db.flush()
            intake.order_id = order.id
            db.execute(
                text(
                    "INSERT INTO carton_label_events "
                    "(carton_id, event_type, actor, details, created_at) "
                    "VALUES (:carton_id, 'PRINTED', 'admin', 'reset dependency test', :created_at)"
                ),
                {"carton_id": carton.id, "created_at": utcnow().isoformat()},
            )
        db.commit()
        original_password_hash = admin.password_hash

    confirmation = "RESET WAREHOUSE DATA" if mode == "warehouse" else "FACTORY RESET"
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "reset_database.py"
    environment = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
        "WMS_ADMIN_PASSWORD": password,
        "WMS_DEMO_MODE": "false",
        "WMS_SEED_DEMO_DATA": "false",
        "WMS_BACKUP_DIR": str(backup_directory),
    }
    completed = subprocess.run(
        [sys.executable, str(script_path), "--mode", mode, "--username", "admin", "--confirm", confirmation],
        input=f"STOPPED\n{password}\n",
        text=True,
        capture_output=True,
        env=environment,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Verified backup:" in completed.stdout

    with sqlite3.connect(database_path) as database:
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert database.execute("SELECT COUNT(*) FROM database_backups").fetchone()[0] == 1
        token_count = database.execute("SELECT COUNT(*) FROM refresh_tokens").fetchone()[0]
        if mode == "warehouse":
            assert database.execute(
                "SELECT COUNT(*) FROM refresh_tokens WHERE revoked_at IS NOT NULL"
            ).fetchone()[0] == 1
        else:
            assert token_count == 0
        assert database.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action='database.reset_completed'"
        ).fetchone()[0] == 1
        assert database.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert database.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0] == original_password_hash
        batch_count = database.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
        product_count = database.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        role_count = database.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
        assert role_count > 0
        if mode == "warehouse":
            assert batch_count == 0
            assert product_count > 0
        else:
            assert batch_count == 0
            assert product_count == 0
            assert database.execute("SELECT COUNT(*) FROM warehouses").fetchone()[0] == 0
            assert database.execute("SELECT COUNT(*) FROM sales_orders").fetchone()[0] == 0
            assert database.execute("SELECT COUNT(*) FROM sales_document_intakes").fetchone()[0] == 0
            assert database.execute("SELECT COUNT(*) FROM carton_label_events").fetchone()[0] == 0
    backup_path = next(backup_directory.glob("*.sqlite"))
    with sqlite3.connect(backup_path) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert backup.execute("SELECT COUNT(*) FROM batches").fetchone()[0] > 0
    isolated_engine.dispose()


def test_offline_warehouse_reset_preserves_master_data_and_verified_backup(tmp_path, monkeypatch):
    _run_disposable_reset(tmp_path, monkeypatch, "warehouse")


def test_offline_factory_reset_preserves_only_admin_account_and_verified_backup(tmp_path, monkeypatch):
    _run_disposable_reset(tmp_path, monkeypatch, "factory")
