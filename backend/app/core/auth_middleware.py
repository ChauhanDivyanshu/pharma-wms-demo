import json
import uuid

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.permission_catalogue import permission_for_route
from app.core.rbac import effective_permissions, is_super_admin, write_audit
from app.core.security import as_utc, decode_access_token, utc_now
from app.database.session import SessionLocal
from app.models import RefreshToken, Role, User, UserRole


def required_permission(path: str, method: str) -> str | None:
    return permission_for_route(path, method)


class ApiAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            request.method == "OPTIONS"
            or path in {
                "/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/refresh",
                "/api/v1/auth/demo-accounts", "/docs", "/docs/oauth2-redirect",
                "/redoc", "/openapi.json",
            }
            or not path.startswith("/api/v1/")
        ):
            return await call_next(request)

        authorization = request.headers.get("authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return JSONResponse(
                {"detail": "Authentication required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        session_factory = getattr(request.app.state, "session_factory", None) or SessionLocal
        db = session_factory()
        actor = None
        request_id = request.headers.get("x-correlation-id", "").strip()
        if not request_id or len(request_id) > 80:
            request_id = str(uuid.uuid4())
        request.state.correlation_id = request_id
        try:
            try:
                claims = decode_access_token(token)
                user_id = int(claims["sub"])
                token_version = int(claims["av"])
                session_id = str(claims["sid"])
            except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
                return JSONResponse(
                    {"detail": "Access token is invalid or expired"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )

            actor = db.get(User, user_id)
            if actor is None or not actor.is_active or actor.archived_at is not None:
                return JSONResponse({"detail": "User account is inactive"}, status_code=401)
            if token_version != actor.authorization_version:
                return JSONResponse({"detail": "Access session has been revoked"}, status_code=401)
            session = db.scalar(select(RefreshToken).where(
                RefreshToken.session_id == session_id,
                RefreshToken.user_id == actor.id,
            ))
            if (
                session is None
                or session.revoked_at is not None
                or as_utc(session.expires_at) <= utc_now()
                or session.authorization_version != actor.authorization_version
            ):
                return JSONResponse({"detail": "Access session has been revoked"}, status_code=401)

            roles = db.scalars(
                select(Role)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == actor.id, Role.is_active.is_(True))
                .order_by(Role.id)
            ).all()
            if not roles:
                primary = db.get(Role, actor.role_id)
                if primary is not None and primary.is_active:
                    roles = [primary]
            if not roles:
                return JSONResponse({"detail": "User role is not configured"}, status_code=403)

            permissions = effective_permissions(db, actor)
            super_admin = is_super_admin(db, actor)
            required = required_permission(path, request.method)
            required_any = required.split("|") if required else []
            self_change_routes = {
                ("GET", "/api/v1/auth/me"),
                ("POST", "/api/v1/auth/logout"),
                ("POST", "/api/v1/auth/change-password"),
            }
            password_change_only = actor.must_change_password and (
                request.method.upper(), path,
            ) not in self_change_routes
            if required is None or password_change_only or (
                required != "auth.self" and not any(code in permissions for code in required_any) and not super_admin
            ):
                write_audit(
                    db,
                    actor=actor,
                    action="authorization.denied",
                    module="security",
                    entity_type="route",
                    entity_id=path,
                    description="Request did not satisfy route authorization policy.",
                    outcome="DENIED",
                    source="API",
                    correlation_id=request_id,
                    remote_address=request.client.host if request.client else "",
                )
                db.commit()
                return JSONResponse({"detail": "Insufficient permission"}, status_code=403)

            request.state.user = actor
            request.state.role = roles[0]
            request.state.roles = roles
            request.state.permissions = permissions
            response = await call_next(request)
            if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                required_module = required.split(".", 1)[0] if required else "security"
                write_audit(
                    db,
                    actor=actor,
                    action=f"{request.method.lower()}:{required}",
                    module=required_module,
                    entity_type="route",
                    entity_id=path,
                    description=f"{request.method.upper()} {path}",
                    outcome="SUCCESS" if response.status_code < 400 else "FAILED",
                    source="API",
                    correlation_id=request_id,
                    remote_address=request.client.host if request.client else "",
                )
                db.commit()
            return response
        finally:
            db.close()
