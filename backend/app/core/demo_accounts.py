import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import verify_password
from app.models import Role, User


def demo_mode_enabled() -> bool:
    if any(
        os.getenv(key, "").strip().lower() in {"prod", "production"}
        for key in ("WMS_ENV", "APP_ENV", "ENVIRONMENT")
    ):
        return False
    return os.getenv("WMS_DEMO_MODE", "").strip().lower() in {"1", "true", "yes", "on"}


def configured_demo_password() -> str | None:
    password = os.getenv("WMS_DEMO_PASSWORD", "")
    return password if password else None


def demo_accounts_response(db: Session) -> dict:
    if not demo_mode_enabled():
        return {"enabled": False, "setup_required": False, "accounts": []}

    password = configured_demo_password()
    user = db.scalar(select(User).where(User.username == "admin"))
    role = db.get(Role, user.role_id) if user else None
    if (
        password is None
        or user is None
        or not user.is_active
        or role is None
        or role.name != "Super Admin"
        or not verify_password(password, user.password_hash)
    ):
        return {"enabled": True, "setup_required": True, "accounts": []}

    accounts = [{
        "username": user.username,
        "password": password,
        "display_name": user.display_name,
        "role": role.name,
    }]
    for username, role_code in (("picker", "picking_operator"), ("accountant", "accountant")):
        demo_user = db.scalar(select(User).where(User.username == username, User.is_active.is_(True)))
        demo_role = db.scalar(select(Role).where(Role.code == role_code))
        if demo_user is not None and demo_role is not None and verify_password(password, demo_user.password_hash):
            accounts.append({
                "username": demo_user.username,
                "password": password,
                "display_name": demo_user.display_name,
                "role": demo_role.display_name or demo_role.name,
            })
    store_manager_role = db.scalar(select(Role).where(Role.name == "Store Manager"))
    if store_manager_role is not None:
        store_managers = db.scalars(
            select(User)
            .where(User.role_id == store_manager_role.id, User.is_active.is_(True))
            .order_by(User.username)
        ).all()
        accounts.extend(
            {
                "username": manager.username,
                "password": password,
                "display_name": manager.display_name,
                "role": store_manager_role.name,
            }
            for manager in store_managers
            if verify_password(password, manager.password_hash)
        )

    return {
        "enabled": True,
        "setup_required": False,
        "accounts": accounts,
    }
