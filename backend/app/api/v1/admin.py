import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.database.session import get_db
from app.models import Role, User

router = APIRouter()


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(min_length=12, max_length=256)
    display_name: str = Field(min_length=1, max_length=120)
    role: str = Field(min_length=1, max_length=60)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = Field(default=None, min_length=1, max_length=60)
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=12, max_length=256)


class RoleCreate(BaseModel):
    name: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z][A-Za-z0-9 _-]+$")
    permissions: list[str] = Field(min_length=1)


@router.get("/roles")
def list_roles(db: Session = Depends(get_db)):
    return [
        {"id": role.id, "name": role.name, "permissions": json.loads(role.permissions)}
        for role in db.scalars(select(Role).order_by(Role.name)).all()
    ]


@router.post("/roles", status_code=201)
def create_role(payload: RoleCreate, db: Session = Depends(get_db)):
    name = payload.name.strip()
    if db.scalar(select(Role).where(Role.name == name)):
        raise HTTPException(409, "Role already exists")
    role = Role(name=name, permissions=json.dumps(sorted(set(payload.permissions))))
    db.add(role)
    db.commit()
    db.refresh(role)
    return {"id": role.id, "name": role.name, "permissions": json.loads(role.permissions)}


@router.get("/users")
def list_users(db: Session = Depends(get_db)):
    return [
        {"id": user.id, "username": user.username, "display_name": user.display_name,
         "role": db.get(Role, user.role_id).name, "is_active": user.is_active}
        for user in db.scalars(select(User).order_by(User.username)).all()
    ]


@router.post("/users", status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    username = payload.username.strip()
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(409, "Username already exists")
    role = db.scalar(select(Role).where(Role.name == payload.role))
    if role is None:
        raise HTTPException(422, "Select an existing role")
    user = User(
        username=username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        role_id=role.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "role": role.name}


@router.patch("/users/{user_id}")
def update_user(user_id: int, payload: UserUpdate, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    values = payload.model_dump(exclude_unset=True)
    if "role" in values:
        role = db.scalar(select(Role).where(Role.name == values.pop("role")))
        if role is None:
            raise HTTPException(422, "Select an existing role")
        user.role_id = role.id
    if "new_password" in values:
        user.password_hash = hash_password(values.pop("new_password"))
        user.failed_login_count = 0
        user.locked_until = None
    for field in ("display_name", "is_active"):
        if field in values:
            setattr(user, field, values[field])
    db.commit()
    return {"id": user.id, "username": user.username, "display_name": user.display_name,
            "role": db.get(Role, user.role_id).name, "is_active": user.is_active}
