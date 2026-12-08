import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
from pwdlib import PasswordHash
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

JWT_ALGORITHM = "HS256"
production_environment = any(
    os.getenv(key, "").strip().lower() in {"prod", "production"}
    for key in ("WMS_ENV", "APP_ENV", "ENVIRONMENT")
)
configured_jwt_secret = os.getenv("WMS_SECRET_KEY", "").strip()
if production_environment and (
    len(configured_jwt_secret) < 32
    or configured_jwt_secret.lower().startswith("replace-with-")
):
    raise RuntimeError("Set WMS_SECRET_KEY to a unique secret of at least 32 characters in production.")
JWT_SECRET = configured_jwt_secret or secrets.token_urlsafe(48)
ACCESS_TOKEN_MINUTES = 15
REFRESH_TOKEN_DAYS = 30
password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return password_hash.verify(password, hashed)


def create_access_token(
    user_id: int,
    role: str,
    session_id: str | None = None,
    authorization_version: int = 1,
) -> tuple[str, datetime]:
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_MINUTES)
    issued_at = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "role": role,
        "exp": expires_at,
        "iat": issued_at,
        "av": authorization_version,
    }
    if session_id:
        claims["sid"] = session_id
    token = jwt.encode(
        claims,
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )
    return token, expires_at


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])


def create_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
