import json
import re
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.permission_catalogue import (
    DEFAULT_ROLE_GRANTS,
    DEFAULT_ROLE_NAMES,
    LEGACY_PERMISSION_MAP,
    NAVIGATION,
    PERMISSIONS,
    PERMISSIONS_BY_CODE,
    has_navigation_permission,
)
from app.models import (
    Permission,
    Role,
    RoleNavigation,
    RolePermission,
    RbacMigration,
    User,
    UserRole,
)
from app.models.entities import utcnow


SUPER_ADMIN_CODE = "super_admin"
DEFAULT_ROLE_CODES = {
    SUPER_ADMIN_CODE,
    *DEFAULT_ROLE_GRANTS.keys(),
}


def _role_code(name: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", name.strip().casefold()).strip("_")
    if normalized in {"super_admin", "superadministrator", "administrator", "admin"}:
        return SUPER_ADMIN_CODE
    return normalized or "custom_role"


def _is_super_admin_role(role: Role) -> bool:
    return bool(
        role.is_system_role
        and (
            role.code == SUPER_ADMIN_CODE
            or _role_code(role.name) == SUPER_ADMIN_CODE
            or (role.code is not None and _role_code(role.code) == SUPER_ADMIN_CODE)
        )
    )


def _json_object(value: dict | None) -> str:
    return json.dumps(value or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _legacy_grants(role: Role) -> set[str]:
    try:
        values = json.loads(role.permissions or "[]")
    except (TypeError, json.JSONDecodeError):
        return set()
    if not isinstance(values, list):
        return set()
    grants: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            continue
        if value == "*":
            grants.update(PERMISSIONS_BY_CODE)
        elif value in PERMISSIONS_BY_CODE:
            grants.add(value)
        else:
            grants.update(LEGACY_PERMISSION_MAP.get(value, set()))
    return grants


def sync_permission_catalogue(db: Session) -> None:
    existing = {
        row.code: row
        for row in db.scalars(select(Permission)).all()
    }
    for spec in PERMISSIONS:
        row = existing.get(spec.code)
        if row is None:
            db.add(Permission(
                code=spec.code,
                module=spec.module,
                action=spec.action,
                display_name=spec.display_name,
                description=spec.description,
                is_active=True,
            ))
        else:
            row.module = spec.module
            row.action = spec.action
            row.display_name = spec.display_name
            row.description = spec.description
            row.is_active = True
    db.flush()


def _permission_ids(db: Session) -> dict[str, int]:
    return {
        row.code: row.id
        for row in db.scalars(select(Permission).where(Permission.is_active.is_(True))).all()
    }


def permissions_for_role(db: Session, role_id: int) -> set[str]:
    return set(db.scalars(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id, Permission.is_active.is_(True))
    ).all())


def effective_permissions(db: Session, user: User) -> set[str]:
    roles = db.scalars(
        select(Role)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id, Role.is_active.is_(True))
    ).all()
    if not roles:
        primary = db.get(Role, user.role_id)
        roles = [primary] if primary and primary.is_active else []
    if any(_is_super_admin_role(role) for role in roles):
        return set(db.scalars(select(Permission.code).where(Permission.is_active.is_(True))).all())
    return set(db.scalars(
        select(Permission.code)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(UserRole, UserRole.role_id == RolePermission.role_id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            UserRole.user_id == user.id,
            Role.is_active.is_(True),
            Permission.is_active.is_(True),
        )
    ).all())


def role_navigation(db: Session, role_ids: set[int], permission_codes: set[str], is_super_admin: bool) -> dict[str, bool]:
    if is_super_admin:
        return {item["key"]: True for item in NAVIGATION}
    return {
        item["key"]: has_navigation_permission(item, permission_codes)
        for item in NAVIGATION
    }


def is_super_admin(db: Session, user: User) -> bool:
    roles = db.scalars(
        select(Role).join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user.id, Role.is_active.is_(True))
    ).all()
    if not roles:
        primary = db.get(Role, user.role_id)
        roles = [primary] if primary and primary.is_active else []
    return any(_is_super_admin_role(role) for role in roles)


def bootstrap_rbac(db: Session, *, create_default_roles: bool = True) -> dict:
    sync_permission_catalogue(db)
    permission_ids = _permission_ids(db)

    roles = db.scalars(select(Role).order_by(Role.id)).all()
    codes_seen: set[str] = set()
    for role in roles:
        name_code = _role_code(role.name)
        stored_code = _role_code(role.code) if role.code else ""
        admin_alias = name_code == SUPER_ADMIN_CODE or stored_code == SUPER_ADMIN_CODE
        code = SUPER_ADMIN_CODE if admin_alias else (role.code or name_code)
        if code in codes_seen:
            code = f"{code}_{role.id}"
        role.code = code
        role.display_name = role.display_name or role.name
        role.is_system_role = role.is_system_role or admin_alias or code == SUPER_ADMIN_CODE
        role.is_active = bool(role.is_active)
        codes_seen.add(code)
    db.flush()

    if create_default_roles:
        for code, (display_name, description) in DEFAULT_ROLE_NAMES.items():
            role = db.scalar(select(Role).where(Role.code == code))
            if role is None:
                role = Role(
                    name=display_name,
                    code=code,
                    display_name=display_name,
                    description=description,
                    is_system_role=False,
                    is_active=True,
                    permissions="[]",
                )
                db.add(role)
                db.flush()

    roles = db.scalars(select(Role).order_by(Role.id)).all()
    accountant_role = next((role for role in roles if role.code == "accountant"), None)
    if accountant_role is not None and db.get(RbacMigration, "accountant-minimal-access-v1") is None:
        expected = set(DEFAULT_ROLE_GRANTS["accountant"])
        previous = permissions_for_role(db, accountant_role.id)
        if previous != expected:
            db.execute(delete(RolePermission).where(RolePermission.role_id == accountant_role.id))
            db.add_all([
                RolePermission(role_id=accountant_role.id, permission_id=permission_ids[code])
                for code in sorted(expected)
            ])
            accountant_role.permissions = json.dumps(sorted(expected))
            affected_users = db.scalars(
                select(User).outerjoin(UserRole, UserRole.user_id == User.id)
                .where(or_(User.role_id == accountant_role.id, UserRole.role_id == accountant_role.id))
                .distinct()
            ).all()
            for user in affected_users:
                user.authorization_version = int(user.authorization_version or 1) + 1
        else:
            affected_users = []
        db.add(RbacMigration(
            version="accountant-minimal-access-v1",
            report_json=json.dumps({
                "role_code": "accountant",
                "previous_permissions": sorted(previous),
                "applied_permissions": sorted(expected),
                "affected_users": len(affected_users),
            }, sort_keys=True),
        ))
        db.flush()

    unknown_legacy: dict[str, list[str]] = {}
    for role in roles:
        code = role.code or _role_code(role.name)
        if _is_super_admin_role(role):
            role.is_system_role = True
        linked_count = int(db.scalar(select(func.count(RolePermission.id)).where(
            RolePermission.role_id == role.id,
        )) or 0)
        if _is_super_admin_role(role):
            linked_permission_ids = set(db.scalars(
                select(RolePermission.permission_id).where(RolePermission.role_id == role.id)
            ).all())
            for permission_id in sorted(set(permission_ids.values()) - linked_permission_ids):
                db.add(RolePermission(role_id=role.id, permission_id=permission_id))
        elif linked_count == 0:
            if code in DEFAULT_ROLE_GRANTS:
                grants = DEFAULT_ROLE_GRANTS[code]
            else:
                try:
                    old_values = json.loads(role.permissions or "[]")
                except (TypeError, json.JSONDecodeError):
                    old_values = []
                known_legacy = set(LEGACY_PERMISSION_MAP) | set(PERMISSIONS_BY_CODE) | {"*"}
                unknown_legacy[code] = [
                    value for value in old_values
                    if isinstance(value, str) and value not in known_legacy
                ] if isinstance(old_values, list) else []
                grants = _legacy_grants(role)
            for permission_code in sorted(grants & set(permission_ids)):
                db.add(RolePermission(
                    role_id=role.id,
                    permission_id=permission_ids[permission_code],
                ))

    db.flush()
    users = db.scalars(select(User).order_by(User.id)).all()
    for user in users:
        if not user.full_name:
            user.full_name = user.display_name or user.username
        user.is_system_user = user.is_system_user or is_super_admin(db, user)
        assigned = db.scalar(select(UserRole.id).where(
            UserRole.user_id == user.id,
            UserRole.role_id == user.role_id,
        ))
        if assigned is None:
            db.add(UserRole(user_id=user.id, role_id=user.role_id))

    db.flush()
    for role in roles:
        grants = (
            set(permission_ids)
            if _is_super_admin_role(role)
            else permissions_for_role(db, role.id)
        )
        navigation_rows = {
            row.module_key: row
            for row in db.scalars(select(RoleNavigation).where(
                RoleNavigation.role_id == role.id,
            )).all()
        }
        current_navigation = set(navigation_rows)
        if _is_super_admin_role(role):
            for row in navigation_rows.values():
                row.sidebar_visible = True
        for item in NAVIGATION:
            if item["key"] in current_navigation:
                continue
            db.add(RoleNavigation(
                role_id=role.id,
                module_key=item["key"],
                sidebar_visible=role.code == SUPER_ADMIN_CODE or has_navigation_permission(item, grants),
            ))

    db.flush()
    return {
        "permissions": len(permission_ids),
        "roles": len(roles),
        "users": len(users),
        "unmapped_legacy_permissions": unknown_legacy,
    }


def write_audit(
    db: Session,
    *,
    actor: User | None,
    action: str,
    module: str,
    entity_type: str = "",
    entity_id: str | int = "",
    description: str = "",
    before: dict | None = None,
    after: dict | None = None,
    outcome: str = "SUCCESS",
    source: str = "APP",
    correlation_id: str = "",
    remote_address: str = "",
) -> None:
    from app.models import AuditLog

    db.add(AuditLog(
        user_id=actor.id if actor else None,
        actor_name=(actor.display_name or actor.full_name or actor.username) if actor else "anonymous",
        action=action[:120],
        module=module[:60],
        entity_type=entity_type[:80],
        entity_id=str(entity_id)[:120],
        description=description[:500],
        before_json=_json_object(before),
        after_json=_json_object(after),
        outcome=outcome[:16],
        source=source[:16],
        correlation_id=correlation_id[:80],
        remote_address=remote_address[:64],
        created_at=datetime.now(timezone.utc),
        resource=f"{entity_type}:{entity_id}"[:240] if entity_type else "",
    ))


def replace_role_permissions(
    db: Session,
    *,
    role: Role,
    permission_codes: set[str],
    actor_id: int,
) -> None:
    if role.code == SUPER_ADMIN_CODE:
        permission_codes = set(_permission_ids(db))
    unknown = permission_codes - set(_permission_ids(db))
    if unknown:
        raise ValueError(f"Unknown permissions: {', '.join(sorted(unknown))}")
    db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    ids = _permission_ids(db)
    db.add_all([
        RolePermission(role_id=role.id, permission_id=ids[code], granted_by=actor_id)
        for code in sorted(permission_codes)
    ])
    db.flush()


def replace_role_navigation(
    db: Session,
    *,
    role: Role,
    visible_modules: set[str],
    actor_id: int,
) -> None:
    valid_modules = {item["key"] for item in NAVIGATION}
    unknown = visible_modules - valid_modules
    if unknown:
        raise ValueError(f"Unknown navigation modules: {', '.join(sorted(unknown))}")
    if role.code == SUPER_ADMIN_CODE:
        visible_modules = valid_modules
    db.execute(delete(RoleNavigation).where(RoleNavigation.role_id == role.id))
    db.add_all([
        RoleNavigation(
            role_id=role.id,
            module_key=module_key,
            sidebar_visible=module_key in visible_modules,
            updated_by=actor_id,
        )
        for module_key in sorted(valid_modules)
    ])
    db.flush()
