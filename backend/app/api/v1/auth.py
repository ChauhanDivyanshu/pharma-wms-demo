from datetime import timedelta
from ipaddress import ip_address
import os
from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rbac import effective_permissions, role_navigation, write_audit
from app.core.security import (
    ACCESS_TOKEN_MINUTES,
    REFRESH_TOKEN_DAYS,
    as_utc,
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_refresh_token,
    utc_now,
    verify_password,
)
from app.core.demo_accounts import demo_accounts_response
from app.database.session import get_db
from app.models import LoginAttempt, RefreshToken, Role, User, UserRole

router = APIRouter()
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class RefreshInput(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=128)


class PasswordChangeInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


def serialize_auth_user(db: Session, user: User) -> dict:
    roles = db.scalars(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id, Role.is_active.is_(True))
        .order_by(Role.name)
    ).all()
    if not roles:
        primary = next((role for role in roles if role.id == user.role_id), roles[0] if roles else None)
        roles = [primary] if primary and primary.is_active else []
    permissions = effective_permissions(db, user)
    role_ids = {role.id for role in roles}
    super_admin = any(role.code == "super_admin" and role.is_system_role for role in roles)
    visible_navigation = role_navigation(db, role_ids, permissions, super_admin)
    primary = db.get(Role, user.role_id)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.full_name,
        "full_name": user.full_name or user.display_name,
        "email": user.email or "",
        "phone": user.phone or "",
        "role": primary.name if primary else "",
        "roles": [{"id": role.id, "code": role.code, "name": role.display_name or role.name} for role in roles],
        "permissions": sorted(permissions),
        "navigation": visible_navigation,
        "must_change_password": user.must_change_password,
        "authorization_version": user.authorization_version,
    }


def _active_user_role(db: Session, user: User) -> Role | None:
    primary = db.get(Role, user.role_id)
    if primary is not None and primary.is_active:
        return primary
    return db.scalar(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id, Role.is_active.is_(True))
        .order_by(Role.id)
        .limit(1)
    )


def issue_tokens(db: Session, user: User, role: Role) -> dict:
    session_id = uuid.uuid4().hex
    raw_refresh = create_refresh_token()
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        session_id=session_id,
        authorization_version=user.authorization_version,
        expires_at=utc_now() + timedelta(days=REFRESH_TOKEN_DAYS),
    ))
    access_token, _access_expires_at = create_access_token(
        user.id,
        role.name,
        session_id=session_id,
        authorization_version=user.authorization_version,
    )
    return {
        "access_token": access_token,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_MINUTES * 60,
        "user": serialize_auth_user(db, user),
    }


@router.get("/demo-accounts")
def demo_accounts(request: Request, db: Session = Depends(get_db)):
    if request.client is None:
        return {"enabled": False, "setup_required": False, "accounts": []}
    try:
        is_local_request = ip_address(request.client.host).is_loopback
    except ValueError:
        is_local_request = False
    if not is_local_request:
        return {"enabled": False, "setup_required": False, "accounts": []}
    return demo_accounts_response(db)


@router.post("/login")
def login(payload: LoginInput, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == payload.username.strip()))
    now = utc_now()
    if user and user.locked_until and as_utc(user.locked_until) > now:
        db.add(LoginAttempt(
            username=payload.username.strip(),
            succeeded=False,
            remote_address=request.client.host if request.client else "",
        ))
        write_audit(
            db, actor=user, action="auth.login_locked", module="authentication",
            entity_type="user", entity_id=user.id,
            description="Rejected sign-in while account lockout was active.",
            outcome="FAILED", source="API",
            remote_address=request.client.host if request.client else "",
        )
        db.commit()
        raise HTTPException(429, "Account is temporarily locked after repeated failed logins")

    valid = bool(
        user and user.is_active and user.archived_at is None
        and verify_password(payload.password, user.password_hash)
    )
    db.add(LoginAttempt(
        username=payload.username.strip(),
        succeeded=valid,
        remote_address=request.client.host if request.client else "",
    ))
    if not valid:
        if user:
            user.failed_login_count += 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                from datetime import timezone
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
        write_audit(
            db, actor=user, action="auth.login_failed", module="authentication",
            entity_type="user" if user else "", entity_id=user.id if user else "",
            description="Invalid credentials or inactive account.",
            outcome="FAILED", source="API",
            remote_address=request.client.host if request.client else "",
        )
        db.commit()
        raise HTTPException(401, "Invalid username or password")

    user.failed_login_count = 0
    user.locked_until = None
    role = _active_user_role(db, user)
    if role is None:
        write_audit(
            db, actor=user, action="auth.login_role_missing", module="authentication",
            entity_type="user", entity_id=user.id,
            description="Valid credentials were rejected because the account has no active role.",
            outcome="FAILED", source="API",
            remote_address=request.client.host if request.client else "",
        )
        db.commit()
        raise HTTPException(403, "User role is not configured")
    user.last_login_at = utc_now()
    response = issue_tokens(db, user, role)
    write_audit(
        db, actor=user, action="auth.login", module="authentication",
        entity_type="user", entity_id=user.id, description="User signed in.",
        source="API", remote_address=request.client.host if request.client else "",
    )
    db.commit()
    if user.username == "admin":
        complete_path = os.getenv("WMS_BOOTSTRAP_COMPLETE_FILE")
        if complete_path:
            marker = Path(complete_path)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("completed\n", encoding="utf-8")
        password_path = os.getenv("WMS_BOOTSTRAP_PASSWORD_FILE")
        if password_path:
            Path(password_path).unlink(missing_ok=True)
    return response


@router.post("/refresh")
def refresh(payload: RefreshInput, request: Request, db: Session = Depends(get_db)):
    record = db.scalar(select(RefreshToken).where(
        RefreshToken.token_hash == hash_refresh_token(payload.refresh_token),
    ))
    now = utc_now()
    if record is None or record.revoked_at or record.session_id is None or as_utc(record.expires_at) <= now:
        raise HTTPException(401, "Refresh token is invalid or expired")
    user = db.get(User, record.user_id)
    if (
        user is None or not user.is_active or user.archived_at is not None
        or record.authorization_version != user.authorization_version
    ):
        record.revoked_at = now
        db.commit()
        raise HTTPException(401, "User account is inactive")
    role = _active_user_role(db, user)
    if role is None:
        raise HTTPException(403, "User role is not configured")
    record.revoked_at = now
    response = issue_tokens(db, user, role)
    write_audit(
        db, actor=user, action="auth.refresh", module="authentication",
        entity_type="session", description="Refresh session rotated.",
        source="API", remote_address=request.client.host if request.client else "",
    )
    db.commit()
    return response


@router.post("/logout")
def logout(payload: RefreshInput, request: Request, db: Session = Depends(get_db)):
    record = db.scalar(select(RefreshToken).where(
        RefreshToken.token_hash == hash_refresh_token(payload.refresh_token),
    ))
    if record and record.user_id != request.state.user.id:
        raise HTTPException(403, "Refresh token belongs to a different user")
    if record and record.revoked_at is None:
        record.revoked_at = utc_now()
        user_id = record.user_id
        user = db.get(User, user_id)
        write_audit(
            db, actor=user, action="auth.logout", module="authentication",
            entity_type="session", description="User signed out.",
            source="API", remote_address=request.client.host if request.client else "",
        )
        db.commit()
    return {"ok": True}


@router.post("/change-password")
def change_password(payload: PasswordChangeInput, request: Request, db: Session = Depends(get_db)):
    user = request.state.user
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    if payload.current_password == payload.new_password:
        raise HTTPException(422, "New password must differ from the current password")
    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = utc_now()
    user.must_change_password = False
    user.authorization_version += 1
    for token in db.scalars(select(RefreshToken).where(
        RefreshToken.user_id == user.id,
        RefreshToken.revoked_at.is_(None),
    )).all():
        token.revoked_at = utc_now()
    write_audit(
        db, actor=user, action="auth.password_changed", module="authentication",
        entity_type="user", entity_id=user.id, description="User changed password.",
        source="API", remote_address=request.client.host if request.client else "",
    )
    db.commit()
    return {"ok": True}


@router.get("/me")
def current_user(request: Request, db: Session = Depends(get_db)):
    user = request.state.user
    return serialize_auth_user(db, user)
