import json

import jwt
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.security import decode_access_token
from app.database.session import SessionLocal
from app.models import AuditLog, Role, User


def required_permission(path: str, method: str) -> str | None:
    if path.startswith("/api/v1/users") or path.startswith("/api/v1/roles"):
        return "users:manage"
    if path.startswith("/api/v1/auth/"):
        if path in {"/api/v1/auth/logout", "/api/v1/auth/change-password"}:
            return "auth:self"
        return "auth:write"
    if path.startswith("/api/v1/variances"):
        return "reports:read" if method == "GET" else "purchase:write"
    if path.startswith("/api/v1/sales/"):
        return "sales:write" if method != "GET" else "sales:read"
    if path.startswith("/api/v1/rfid/"):
        return "rfid:write" if method != "GET" else "rfid:read"
    if path.startswith("/api/v1/documents/") or path.startswith("/api/v1/grn"):
        return "purchase:write" if method != "GET" else "purchase:read"
    if path.startswith((
        "/api/v1/products", "/api/v1/batches", "/api/v1/warehouses",
        "/api/v1/locations", "/api/v1/suppliers", "/api/v1/customers",
    )):
        return "master:write" if method != "GET" else "master:read"
    if path.startswith("/api/v1/dashboard/"):
        return "dashboard:read"
    if path.startswith(("/api/v1/stock-movements", "/api/v1/inventory")):
        return "inventory:write" if method != "GET" else "inventory:read"
    if path.startswith("/api/v1/storage/"):
        return "inventory:write" if method != "GET" else "inventory:read"
    if path.startswith("/api/v1/reports/"):
        return "reports:read"
    return None


class ApiAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if (
            request.method == "OPTIONS"
            or path in {
                "/api/v1/health", "/api/v1/auth/login", "/api/v1/auth/refresh",
                "/api/v1/auth/demo-accounts",
                "/docs", "/redoc", "/openapi.json",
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
        try:
            try:
                claims = decode_access_token(token)
                user_id = int(claims["sub"])
            except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
                return JSONResponse(
                    {"detail": "Access token is invalid or expired"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            user = db.get(User, user_id)
            if user is None or not user.is_active:
                return JSONResponse({"detail": "User account is inactive"}, status_code=401)
            role = db.get(Role, user.role_id)
            if role is None:
                return JSONResponse({"detail": "User role is not configured"}, status_code=403)
            permission = required_permission(path, request.method)
            try:
                permissions = set(json.loads(role.permissions))
            except (TypeError, json.JSONDecodeError):
                return JSONResponse({"detail": "User role permissions are invalid"}, status_code=403)
            if permission is None or (
                permission != "auth:self"
                and "*" not in permissions
                and permission not in permissions
            ):
                return JSONResponse({"detail": "Insufficient permission"}, status_code=403)

            request.state.user = user
            request.state.role = role
            response = await call_next(request)
            if request.method not in {"GET", "HEAD", "OPTIONS"} and response.status_code < 400:
                db.add(AuditLog(
                    user_id=user.id,
                    action=f"{request.method.lower()}:{permission}",
                    resource=path,
                    remote_address=request.client.host if request.client else "",
                ))
                db.commit()
            return response
        finally:
            db.close()
