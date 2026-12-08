import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.permission_catalogue import NAVIGATION, PERMISSIONS, has_navigation_permission
from app.core.rbac import (
    LEGACY_PERMISSION_MAP,
    SUPER_ADMIN_CODE,
    effective_permissions,
    is_super_admin,
    permissions_for_role,
    replace_role_navigation,
    replace_role_permissions,
    write_audit,
)
from app.core.security import hash_password, utc_now
from app.database.session import get_db
from app.models import RefreshToken, Role, RoleNavigation, RolePermission, User, UserRole

router = APIRouter(prefix="/api/v1/admin", tags=["administration"])
compat_router = APIRouter(prefix="/api/v1", tags=["legacy administration compatibility"])


class UserCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=160)
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    email: str = Field(default="", max_length=254)
    phone: str = Field(default="", max_length=32)
    password: str = Field(min_length=12, max_length=256)
    role_ids: list[int] = Field(min_length=1, max_length=20)
    is_active: bool = True
    must_change_password: bool = True

    @model_validator(mode="after")
    def unique_role_ids(self):
        if len(set(self.role_ids)) != len(self.role_ids):
            raise ValueError("Role assignments must be unique")
        return self


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str | None = Field(default=None, min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=32)
    is_active: bool | None = None


class UserRolesInput(BaseModel):
    role_ids: list[int] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def unique_role_ids(self):
        if len(set(self.role_ids)) != len(self.role_ids):
            raise ValueError("Role assignments must be unique")
        return self


class PasswordResetInput(BaseModel):
    temporary_password: str = Field(min_length=12, max_length=256)


class RoleCreate(BaseModel):
    code: str = Field(min_length=3, max_length=60, pattern=r"^[a-z][a-z0-9_]*$")
    display_name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=500)
    permission_codes: list[str] = Field(default_factory=list, max_length=200)
    visible_modules: list[str] = Field(default_factory=list, max_length=40)


class RoleUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class RolePermissionsInput(BaseModel):
    permission_codes: list[str] = Field(max_length=200)


class RoleNavigationInput(BaseModel):
    visible_modules: list[str] = Field(max_length=40)


class LegacyRoleCreate(BaseModel):
    name: str = Field(min_length=3, max_length=60)
    permissions: list[str] = Field(default_factory=list, max_length=200)


class LegacyUserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(min_length=12, max_length=256)
    display_name: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=60)


def _begin_write(db: Session) -> None:
    if db.info.get("admin_write_lock"):
        return
    connection = db.connection()
    if connection.dialect.name == "sqlite":
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        except OperationalError as exc:
            raise HTTPException(409, "Warehouse administration is busy; retry this operation.") from exc
    db.info["admin_write_lock"] = True


def _validate_email(value: str) -> str:
    clean = value.strip().lower()
    if clean and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean):
        raise HTTPException(422, "Enter a valid email address")
    return clean


def _role_dict(db: Session, role: Role) -> dict:
    permissions = permissions_for_role(db, role.id)
    user_count = db.scalar(select(func.count(UserRole.id)).where(UserRole.role_id == role.id)) or 0
    navigation = {
        row.module_key: row.sidebar_visible
        for row in db.scalars(select(RoleNavigation).where(RoleNavigation.role_id == role.id)).all()
    }
    return {
        "id": role.id,
        "code": role.code,
        "name": role.display_name or role.name,
        "display_name": role.display_name or role.name,
        "description": role.description,
        "is_system_role": role.is_system_role,
        "is_active": role.is_active,
        "permission_count": len(permissions),
        "permission_codes": sorted(permissions),
        "assigned_user_count": user_count,
        "navigation": navigation,
    }


def _user_dict(db: Session, user: User) -> dict:
    assigned = db.scalars(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id)
        .order_by(Role.display_name, Role.name)
    ).all()
    if not assigned:
        primary = db.get(Role, user.role_id)
        assigned = [primary] if primary else []
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name or user.display_name,
        "display_name": user.display_name or user.full_name,
        "email": user.email or "",
        "phone": user.phone or "",
        "roles": [{"id": role.id, "code": role.code, "name": role.display_name or role.name} for role in assigned],
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
        "created_at": user.created_at.isoformat(),
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "archived_at": user.archived_at.isoformat() if user.archived_at else None,
    }


def _load_roles(db: Session, role_ids: list[int]) -> list[Role]:
    roles = db.scalars(select(Role).where(Role.id.in_(role_ids))).all()
    by_id = {role.id: role for role in roles}
    if len(by_id) != len(set(role_ids)):
        raise HTTPException(422, "One or more selected roles do not exist")
    if any(not role.is_active for role in roles):
        raise HTTPException(422, "Inactive roles cannot be assigned")
    return [by_id[role_id] for role_id in role_ids]


def _check_assignable(request: Request, db: Session, roles: list[Role]) -> None:
    actor = request.state.user
    if is_super_admin(db, actor):
        return
    actor_permissions = effective_permissions(db, actor)
    for role in roles:
        if role.code == SUPER_ADMIN_CODE or role.is_system_role:
            raise HTTPException(403, "Only the protected Super Admin can assign a system role")
        if not permissions_for_role(db, role.id).issubset(actor_permissions):
            raise HTTPException(403, f"Role {role.display_name or role.name} exceeds your delegation authority")


def _active_super_admin_count(db: Session) -> int:
    return int(db.scalar(
        select(func.count(func.distinct(User.id)))
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            User.is_active.is_(True),
            User.archived_at.is_(None),
            Role.code == SUPER_ADMIN_CODE,
            Role.is_system_role.is_(True),
            Role.is_active.is_(True),
        )
    ) or 0)


def _revoke_user_sessions(db: Session, user: User) -> None:
    user.authorization_version += 1
    now = utc_now()
    for token in db.scalars(select(RefreshToken).where(
        RefreshToken.user_id == user.id,
        RefreshToken.revoked_at.is_(None),
    )).all():
        token.revoked_at = now


def _audit(request: Request, db: Session, action: str, *, entity_type: str, entity_id: str | int,
           before: dict | None = None, after: dict | None = None, description: str = "") -> None:
    write_audit(
        db,
        actor=request.state.user,
        action=action,
        module="administration",
        entity_type=entity_type,
        entity_id=entity_id,
        description=description,
        before=before,
        after=after,
        source="APP",
        correlation_id=request.state.correlation_id,
        remote_address=request.client.host if request.client else "",
    )


@router.get("/permissions")
def permission_catalogue():
    return {
        "permissions": [{
            "code": item.code,
            "module": item.module,
            "action": item.action,
            "display_name": item.display_name,
            "description": item.description,
        } for item in PERMISSIONS],
        "navigation": list(NAVIGATION),
    }


@router.get("/users")
def list_users(
    request: Request,
    search: str = Query(default="", max_length=120),
    role_id: int | None = Query(default=None, gt=0),
    status: str = Query(default="all", pattern="^(all|active|inactive)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    sort: str = Query(default="username", pattern="^(username|full_name|created_at|last_login_at)$"),
    direction: str = Query(default="asc", pattern="^(asc|desc)$"),
    db: Session = Depends(get_db),
):
    base = select(User).where(User.archived_at.is_(None))
    if search.strip():
        term = f"%{search.strip().casefold()}%"
        base = base.where(
            func.lower(User.username).like(term)
            | func.lower(User.full_name).like(term)
            | func.lower(User.display_name).like(term)
            | func.lower(User.email).like(term)
        )
    if role_id is not None:
        base = base.join(UserRole, UserRole.user_id == User.id).where(UserRole.role_id == role_id)
    if status == "active":
        base = base.where(User.is_active.is_(True))
    elif status == "inactive":
        base = base.where(User.is_active.is_(False))
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    active_count = db.scalar(select(func.count(User.id)).where(
        User.is_active.is_(True), User.archived_at.is_(None),
    )) or 0
    inactive_count = db.scalar(select(func.count(User.id)).where(
        User.is_active.is_(False), User.archived_at.is_(None),
    )) or 0
    column = {
        "username": User.username,
        "full_name": User.full_name,
        "created_at": User.created_at,
        "last_login_at": User.last_login_at,
    }[sort]
    query = base.order_by(column.desc() if direction == "desc" else column.asc(), User.id)
    users = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).unique().all()
    return {
        "items": [_user_dict(db, user) for user in users],
        "page": page,
        "page_size": page_size,
        "total": total,
        "active_count": active_count,
        "inactive_count": inactive_count,
    }


@router.post("/users", status_code=201)
def create_user(payload: UserCreate, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    actor = request.state.user
    username = payload.username.strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.username) == username)):
        db.rollback()
        raise HTTPException(409, "Username already exists")
    email = _validate_email(payload.email)
    if email and db.scalar(select(User.id).where(func.lower(User.email) == email, User.email != "")):
        db.rollback()
        raise HTTPException(409, "Email address is already assigned")
    roles = _load_roles(db, payload.role_ids)
    if "users.assign_roles" not in request.state.permissions and not is_super_admin(db, actor):
        db.rollback()
        raise HTTPException(403, "Permission to assign user roles is required")
    _check_assignable(request, db, roles)
    user = User(
        username=username,
        password_hash=hash_password(payload.password),
        display_name=payload.full_name.strip(),
        full_name=payload.full_name.strip(),
        email=email,
        phone=payload.phone.strip(),
        role_id=roles[0].id,
        is_active=payload.is_active,
        must_change_password=payload.must_change_password,
        created_by=actor.id,
        password_changed_at=utc_now(),
    )
    db.add(user)
    db.flush()
    for role in roles:
        db.add(UserRole(user_id=user.id, role_id=role.id, assigned_by=actor.id))
    db.flush()
    _audit(
        request, db, "users.created", entity_type="user", entity_id=user.id,
        after={"username": username, "roles": [role.code for role in roles], "is_active": user.is_active},
        description="Created a company user account.",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Username or role assignment already exists") from exc
    return _user_dict(db, user)


@router.get("/users/{user_id}")
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        raise HTTPException(404, "User not found")
    return _user_dict(db, user)


@router.patch("/users/{user_id}")
def update_user(user_id: int, payload: UserUpdate, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        db.rollback()
        raise HTTPException(404, "User not found")
    values = payload.model_dump(exclude_unset=True)
    before = {key: getattr(user, key) for key in values}
    if "email" in values and values["email"] is not None:
        email = _validate_email(values["email"])
        if email and db.scalar(select(User.id).where(
            func.lower(User.email) == email,
            User.email != "",
            User.id != user.id,
        )):
            db.rollback()
            raise HTTPException(409, "Email address is already assigned")
        values["email"] = email
    if values.get("is_active") is False:
        if user.id == request.state.user.id:
            db.rollback()
            raise HTTPException(409, "You cannot deactivate your own account")
        if is_super_admin(db, user) and _active_super_admin_count(db) <= 1:
            db.rollback()
            raise HTTPException(409, "The last active Super Admin cannot be deactivated")
    for key, value in values.items():
        if value is not None:
            setattr(user, key, value)
    user.display_name = user.full_name
    user.updated_by = request.state.user.id
    user.updated_at = utc_now()
    if values.get("is_active") is False:
        _revoke_user_sessions(db, user)
    _audit(
        request, db, "users.updated", entity_type="user", entity_id=user.id,
        before=before, after={key: getattr(user, key) for key in values},
        description="Updated user profile or account status.",
    )
    db.commit()
    return _user_dict(db, user)


@router.delete("/users/{user_id}")
def archive_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        db.rollback()
        raise HTTPException(404, "User not found")
    if user.id == request.state.user.id:
        db.rollback()
        raise HTTPException(409, "You cannot archive your own account")
    if is_super_admin(db, user) and _active_super_admin_count(db) <= 1:
        db.rollback()
        raise HTTPException(409, "The last active Super Admin cannot be archived")
    user.is_active = False
    user.archived_at = utc_now()
    user.updated_by = request.state.user.id
    _revoke_user_sessions(db, user)
    _audit(
        request, db, "users.archived", entity_type="user", entity_id=user.id,
        before={"is_active": True}, after={"is_active": False, "archived": True},
        description="Archived the user while retaining actor and transaction history.",
    )
    db.commit()
    return {"ok": True, "archived": True}


@router.post("/users/{user_id}/activate")
def activate_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        db.rollback()
        raise HTTPException(404, "User not found")
    if user.is_active:
        return _user_dict(db, user)
    user.is_active = True
    user.updated_by = request.state.user.id
    user.updated_at = utc_now()
    _audit(request, db, "users.activated", entity_type="user", entity_id=user.id,
           before={"is_active": False}, after={"is_active": True})
    db.commit()
    return _user_dict(db, user)


@router.post("/users/{user_id}/deactivate")
def deactivate_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    return update_user(
        user_id,
        UserUpdate(is_active=False),
        request,
        db,
    )


@router.post("/users/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    payload: PasswordResetInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        db.rollback()
        raise HTTPException(404, "User not found")
    if user.id == request.state.user.id:
        db.rollback()
        raise HTTPException(409, "Use Change Password to change your own password")
    user.password_hash = hash_password(payload.temporary_password)
    user.password_changed_at = utc_now()
    user.must_change_password = True
    user.failed_login_count = 0
    user.locked_until = None
    _revoke_user_sessions(db, user)
    _audit(request, db, "users.password_reset", entity_type="user", entity_id=user.id,
           after={"must_change_password": True}, description="Reset password; secret omitted from audit.")
    db.commit()
    return {"ok": True, "must_change_password": True}


@router.put("/users/{user_id}/roles")
def assign_user_roles(
    user_id: int,
    payload: UserRolesInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    user = db.get(User, user_id)
    if user is None or user.archived_at is not None:
        db.rollback()
        raise HTTPException(404, "User not found")
    if user.id == request.state.user.id:
        db.rollback()
        raise HTTPException(409, "You cannot change your own role assignments")
    if "users.assign_roles" not in request.state.permissions and not is_super_admin(db, request.state.user):
        db.rollback()
        raise HTTPException(403, "Permission to assign user roles is required")
    roles = _load_roles(db, payload.role_ids)
    _check_assignable(request, db, roles)
    was_super_admin = is_super_admin(db, user)
    becomes_super_admin = any(role.code == SUPER_ADMIN_CODE for role in roles)
    if becomes_super_admin and not is_super_admin(db, request.state.user):
        db.rollback()
        raise HTTPException(403, "Only the protected Super Admin can assign the Super Admin role")
    if was_super_admin and not becomes_super_admin and _active_super_admin_count(db) <= 1:
        db.rollback()
        raise HTTPException(409, "The last active Super Admin cannot lose its administrative role")
    before = [role.code for role in db.scalars(
        select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user.id)
    ).all()]
    db.query(UserRole).filter(UserRole.user_id == user.id).delete(synchronize_session=False)
    for role in roles:
        db.add(UserRole(user_id=user.id, role_id=role.id, assigned_by=request.state.user.id))
    user.role_id = roles[0].id
    user.is_system_user = becomes_super_admin
    user.updated_by = request.state.user.id
    _revoke_user_sessions(db, user)
    after = [role.code for role in roles]
    _audit(request, db, "users.roles_changed", entity_type="user", entity_id=user.id,
           before={"roles": before}, after={"roles": after})
    db.commit()
    return _user_dict(db, user)


@router.get("/roles")
def list_roles(
    search: str = Query(default="", max_length=120),
    kind: str = Query(default="all", pattern="^(all|system|custom)$"),
    status: str = Query(default="all", pattern="^(all|active|inactive)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = select(Role)
    if search.strip():
        term = f"%{search.strip().casefold()}%"
        query = query.where(func.lower(Role.name).like(term) | func.lower(Role.description).like(term))
    if kind == "system":
        query = query.where(Role.is_system_role.is_(True))
    elif kind == "custom":
        query = query.where(Role.is_system_role.is_(False))
    if status == "active":
        query = query.where(Role.is_active.is_(True))
    elif status == "inactive":
        query = query.where(Role.is_active.is_(False))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    roles = db.scalars(query.order_by(Role.is_system_role.desc(), Role.display_name, Role.name)
                       .offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [_role_dict(db, role) for role in roles], "page": page, "page_size": page_size, "total": total}


@router.post("/roles", status_code=201)
def create_role(payload: RoleCreate, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    if db.scalar(select(Role.id).where(Role.code == payload.code)):
        db.rollback()
        raise HTTPException(409, "Role identifier already exists")
    grant_codes = set(payload.permission_codes)
    if grant_codes and "roles.assign_permissions" not in request.state.permissions:
        db.rollback()
        raise HTTPException(403, "Permission to assign role permissions is required")
    known = {item.code for item in PERMISSIONS}
    if not grant_codes.issubset(known):
        db.rollback()
        raise HTTPException(422, f"Unknown permissions: {', '.join(sorted(grant_codes - known))}")
    if not is_super_admin(db, request.state.user) and not grant_codes.issubset(request.state.permissions):
        db.rollback()
        raise HTTPException(403, "You cannot grant permissions beyond your own effective permissions")
    role = Role(
        name=payload.display_name.strip(),
        code=payload.code,
        display_name=payload.display_name.strip(),
        description=payload.description.strip(),
        is_system_role=False,
        is_active=True,
        permissions="[]",
        created_by=request.state.user.id,
    )
    db.add(role)
    db.flush()
    try:
        replace_role_permissions(db, role=role, permission_codes=grant_codes, actor_id=request.state.user.id)
        role.permissions = json.dumps(sorted(grant_codes))
        replace_role_navigation(
            db, role=role, visible_modules=set(payload.visible_modules), actor_id=request.state.user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    _audit(request, db, "roles.created", entity_type="role", entity_id=role.id,
           after={"code": role.code, "permissions": sorted(grant_codes), "navigation": payload.visible_modules})
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Role identifier already exists") from exc
    return _role_dict(db, role)


@router.get("/roles/{role_id}")
def get_role(role_id: int, db: Session = Depends(get_db)):
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(404, "Role not found")
    return _role_dict(db, role)


@router.patch("/roles/{role_id}")
def update_role(role_id: int, payload: RoleUpdate, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    role = db.get(Role, role_id)
    if role is None:
        db.rollback()
        raise HTTPException(404, "Role not found")
    if role.code == SUPER_ADMIN_CODE:
        db.rollback()
        raise HTTPException(409, "The protected Super Admin role cannot be deactivated or renamed")
    values = payload.model_dump(exclude_unset=True)
    before = {key: getattr(role, key) for key in values}
    for key, value in values.items():
        if value is not None:
            setattr(role, key, value)
    if "display_name" in values:
        role.name = role.display_name
    role.updated_by = request.state.user.id
    role.updated_at = utc_now()
    if values.get("is_active") is False:
        for user in db.scalars(
            select(User).join(UserRole, UserRole.user_id == User.id)
            .where(UserRole.role_id == role.id)
        ).all():
            _revoke_user_sessions(db, user)
    _audit(request, db, "roles.updated", entity_type="role", entity_id=role.id,
           before=before, after=values)
    db.commit()
    return _role_dict(db, role)


@router.delete("/roles/{role_id}")
def delete_role(role_id: int, request: Request, db: Session = Depends(get_db)):
    _begin_write(db)
    role = db.get(Role, role_id)
    if role is None:
        db.rollback()
        raise HTTPException(404, "Role not found")
    if role.is_system_role or role.code == SUPER_ADMIN_CODE:
        db.rollback()
        raise HTTPException(409, "System roles cannot be deleted")
    assigned = db.scalar(select(func.count(UserRole.id)).where(UserRole.role_id == role.id)) or 0
    if assigned:
        db.rollback()
        raise HTTPException(409, "Reassign users before deleting this role")
    before = {"code": role.code, "display_name": role.display_name}
    _audit(request, db, "roles.deleted", entity_type="role", entity_id=role.id, before=before)
    db.query(RolePermission).filter(RolePermission.role_id == role.id).delete(synchronize_session=False)
    db.query(RoleNavigation).filter(RoleNavigation.role_id == role.id).delete(synchronize_session=False)
    db.delete(role)
    db.commit()
    return {"ok": True}


@router.put("/roles/{role_id}/permissions")
def update_role_permissions(
    role_id: int,
    payload: RolePermissionsInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    role = db.get(Role, role_id)
    if role is None:
        db.rollback()
        raise HTTPException(404, "Role not found")
    if role.code == SUPER_ADMIN_CODE or role.is_system_role:
        db.rollback()
        raise HTTPException(409, "System role permissions are protected")
    selected = set(payload.permission_codes)
    unknown = selected - {item.code for item in PERMISSIONS}
    if unknown:
        db.rollback()
        raise HTTPException(422, f"Unknown permissions: {', '.join(sorted(unknown))}")
    if not is_super_admin(db, request.state.user) and not selected.issubset(request.state.permissions):
        db.rollback()
        raise HTTPException(403, "You cannot grant permissions beyond your own effective permissions")
    before = permissions_for_role(db, role.id)
    try:
        replace_role_permissions(db, role=role, permission_codes=selected, actor_id=request.state.user.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    if role.code == SUPER_ADMIN_CODE:
        selected = {item.code for item in PERMISSIONS}
    role.permissions = json.dumps(sorted(selected))
    affected = db.scalars(
        select(User).join(UserRole, UserRole.user_id == User.id)
        .where(UserRole.role_id == role.id)
    ).all()
    for user in affected:
        _revoke_user_sessions(db, user)
    _audit(request, db, "roles.permissions_changed", entity_type="role", entity_id=role.id,
           before={"permission_codes": sorted(before)}, after={"permission_codes": sorted(selected)})
    db.commit()
    return _role_dict(db, role)


@router.put("/roles/{role_id}/navigation")
def update_role_navigation(
    role_id: int,
    payload: RoleNavigationInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    role = db.get(Role, role_id)
    if role is None:
        db.rollback()
        raise HTTPException(404, "Role not found")
    if role.code == SUPER_ADMIN_CODE or role.is_system_role:
        db.rollback()
        raise HTTPException(409, "System role navigation is protected")
    before = {
        row.module_key for row in db.scalars(select(RoleNavigation).where(
            RoleNavigation.role_id == role.id,
            RoleNavigation.sidebar_visible.is_(True),
        )).all()
    }
    try:
        replace_role_navigation(
            db, role=role, visible_modules=set(payload.visible_modules), actor_id=request.state.user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    after = set(payload.visible_modules)
    if role.code == SUPER_ADMIN_CODE:
        after = {item["key"] for item in NAVIGATION}
    _audit(request, db, "roles.navigation_changed", entity_type="role", entity_id=role.id,
           before={"visible_modules": sorted(before)}, after={"visible_modules": sorted(after)})
    db.commit()
    return _role_dict(db, role)


@compat_router.get("/roles")
def legacy_list_roles(db: Session = Depends(get_db)):
    return [{
        "id": role.id,
        "name": role.name,
        "permissions": sorted(permissions_for_role(db, role.id)),
    } for role in db.scalars(select(Role).where(Role.is_active.is_(True)).order_by(Role.name)).all()]


@compat_router.post("/roles", status_code=201)
def legacy_create_role(
    payload: LegacyRoleCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    name = payload.name.strip()
    code = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_") or "custom_role"
    if db.scalar(select(Role.id).where(Role.name == name)) or db.scalar(
        select(Role.id).where(Role.code == code)
    ):
        db.rollback()
        raise HTTPException(409, "Role already exists")
    grants = set()
    for code_value in payload.permissions:
        if code_value in {item.code for item in PERMISSIONS}:
            grants.add(code_value)
        else:
            grants.update(LEGACY_PERMISSION_MAP.get(code_value, set()))
    if not is_super_admin(db, request.state.user) and not grants.issubset(request.state.permissions):
        db.rollback()
        raise HTTPException(403, "You cannot grant permissions beyond your own effective permissions")
    role = Role(
        name=name,
        code=code,
        display_name=name,
        description="Created through the legacy role API.",
        is_active=True,
        permissions="[]",
    )
    db.add(role)
    db.flush()
    replace_role_permissions(db, role=role, permission_codes=grants, actor_id=request.state.user.id)
    role.permissions = json.dumps(sorted(grants))
    replace_role_navigation(
        db,
        role=role,
        visible_modules={
            item["key"] for item in NAVIGATION if has_navigation_permission(item, grants)
        },
        actor_id=request.state.user.id,
    )
    _audit(request, db, "roles.created", entity_type="role", entity_id=role.id,
           after={"code": role.code, "permissions": sorted(grants)},
           description="Created role through a compatible legacy API.")
    db.commit()
    return {"id": role.id, "name": role.name, "permissions": sorted(grants)}


@compat_router.get("/users")
def legacy_list_users(db: Session = Depends(get_db)):
    return [{
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": db.get(Role, user.role_id).name,
        "is_active": user.is_active,
    } for user in db.scalars(select(User).where(User.archived_at.is_(None)).order_by(User.username)).all()]


@compat_router.post("/users", status_code=201)
def legacy_create_user(
    payload: LegacyUserCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    _begin_write(db)
    username = payload.username.strip().lower()
    if db.scalar(select(User.id).where(func.lower(User.username) == username)):
        db.rollback()
        raise HTTPException(409, "Username already exists")
    role = db.scalar(select(Role).where(Role.name == payload.role, Role.is_active.is_(True)))
    if role is None:
        db.rollback()
        raise HTTPException(422, "Select an existing active role")
    roles = [role]
    if "users.assign_roles" not in request.state.permissions and not is_super_admin(db, request.state.user):
        db.rollback()
        raise HTTPException(403, "Permission to assign user roles is required")
    _check_assignable(request, db, roles)
    user = User(
        username=username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        full_name=payload.display_name.strip(),
        role_id=role.id,
        is_active=True,
        must_change_password=False,
        created_by=request.state.user.id,
        password_changed_at=utc_now(),
    )
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=role.id, assigned_by=request.state.user.id))
    _audit(request, db, "users.created", entity_type="user", entity_id=user.id,
           after={"username": username, "roles": [role.code], "is_active": True},
           description="Created user through a compatible legacy API.")
    db.commit()
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "role": role.name}
