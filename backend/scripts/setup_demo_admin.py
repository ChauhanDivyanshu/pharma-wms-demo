import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.engine import make_url

from app.core.demo_accounts import configured_demo_password, demo_mode_enabled
from app.core.security import hash_password, verify_password
from app.database.session import DATABASE_URL, SessionLocal
from app.models import Role, User


def create_backup(database_url: str, backup_path: Path) -> Path:
    url = make_url(database_url)
    if url.drivername != "sqlite" or not url.database or url.database == ":memory:":
        raise RuntimeError("Demo admin setup requires a file-backed SQLite database.")

    database_path = Path(url.database)
    if not database_path.is_absolute():
        database_path = (Path.cwd() / database_path).resolve()
    if not database_path.is_file():
        raise RuntimeError(f"Database file does not exist: {database_path}")

    backup_path = backup_path.resolve()
    if backup_path == database_path:
        raise RuntimeError("Backup path must differ from the live database path.")
    if backup_path.exists():
        raise RuntimeError(f"Refusing to overwrite an existing backup: {backup_path}")
    backup_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(str(database_path)) as source, sqlite3.connect(str(backup_path)) as backup:
        source.backup(backup)
    return backup_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Safely configure the local WMS demo admin.")
    parser.add_argument("--backup-path", required=True, help="New SQLite backup file path.")
    parser.add_argument(
        "--confirm-existing-admin-change",
        action="store_true",
        help="Explicitly allow changing an existing admin password/role in demo mode.",
    )
    arguments = parser.parse_args()

    if not demo_mode_enabled():
        raise SystemExit("Demo setup is disabled. Set WMS_DEMO_MODE=true in a non-production environment.")
    password = configured_demo_password()
    if password is None:
        raise SystemExit("Set WMS_DEMO_PASSWORD before setting up the demo admin.")

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        role = db.scalar(select(Role).where(Role.name == "Super Admin"))
        if role is None:
            raise SystemExit("Super Admin role is missing; initialize the demo database first.")
        if user is not None and not user.is_active:
            raise SystemExit("The existing admin is inactive. Reactivation requires separate review.")

        password_matches = bool(user and verify_password(password, user.password_hash))
        role_matches = bool(user and user.role_id == role.id)
        if user and (not password_matches or not role_matches) and not arguments.confirm_existing_admin_change:
            raise SystemExit(
                "An admin account already exists with different demo credentials or role. "
                "Review it, then rerun with --confirm-existing-admin-change."
            )

        backup_path = create_backup(DATABASE_URL, Path(arguments.backup_path))
        if user is None:
            db.add(User(
                username="admin",
                password_hash=hash_password(password),
                display_name="Demo Administrator",
                role_id=role.id,
            ))
            action = "created"
        else:
            user.password_hash = hash_password(password)
            user.role_id = role.id
            user.failed_login_count = 0
            user.locked_until = None
            action = "updated" if not password_matches or not role_matches else "verified"
        db.commit()
        db.expire_all()
        configured_user = db.scalar(select(User).where(User.username == "admin"))
        if (
            configured_user is None
            or configured_user.role_id != role.id
            or not verify_password(password, configured_user.password_hash)
        ):
            raise RuntimeError("Demo admin verification failed after setup.")

    print(f"Demo admin {action}; SQLite backup created at: {backup_path}")


if __name__ == "__main__":
    main()
