import re
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.core.permissions import CATALOG
from app.core.security import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, valid_username
from app.schemas.common import BaseOut, CamelModel, CurrentUser, Ref

UserStatus = Literal["active", "disabled"]
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _password(v: str) -> str:
    if len(v) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(v) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"must be at most {MAX_PASSWORD_LENGTH} characters")
    return v


def _email(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip().lower()
    if not v:
        return None
    if len(v) > 255 or not _EMAIL_RE.match(v):
        raise ValueError("must be a valid email address")
    return v


# ---- auth ---------------------------------------------------------------------
class LoginIn(CamelModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class TokenOut(CamelModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int  # seconds
    # Send as `X-CSRF-Token` on POST/PUT/PATCH/DELETE when authenticating via cookies.
    csrf_token: str | None = None
    user: CurrentUser


class ChangePasswordIn(CamelModel):
    current_password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _check_pw(cls, v: str) -> str:
        return _password(v)


class ResetPasswordIn(CamelModel):
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _check_pw(cls, v: str) -> str:
        return _password(v)


# ---- permissions ---------------------------------------------------------------
class PermissionItem(CamelModel):
    key: str
    action: str


class PermissionGroup(CamelModel):
    module: str
    permissions: list[PermissionItem]


def catalog_groups() -> list[PermissionGroup]:
    return [
        PermissionGroup(
            module=m, permissions=[PermissionItem(key=k, action=k.split(":", 1)[1]) for k in keys]
        )
        for m, keys in CATALOG.items()
    ]


# ---- roles ----------------------------------------------------------------------
class RoleIn(CamelModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=500)
    permissions: list[str] = []

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class RolePatch(CamelModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    permissions: list[str] | None = None

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class RoleOut(BaseOut):
    name: str
    description: str
    permissions: list[str]
    is_system: bool
    user_count: int


# ---- users ----------------------------------------------------------------------
class UserIn(CamelModel):
    username: str
    name: str = Field(min_length=1, max_length=150)
    email: str | None = None
    role_id: str
    password: str
    status: UserStatus = "active"
    employee_id: str | None = None
    must_change_password: bool = True

    @field_validator("username")
    @classmethod
    def _username(cls, v: str) -> str:
        v = v.strip().lower()
        if not valid_username(v):
            raise ValueError("must be 3-50 characters: lowercase letters, digits, '.', '_' or '-'")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return _email(v)

    @field_validator("password")
    @classmethod
    def _check_pw(cls, v: str) -> str:
        return _password(v)


class UserPatch(CamelModel):
    """Only fields that are sent change; name, roleId and status cannot be null."""

    name: str | None = Field(None, max_length=150)
    email: str | None = None
    role_id: str | None = None
    status: UserStatus | None = None
    employee_id: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("must not be blank")
        return v

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str | None) -> str | None:
        return _email(v)


class UserOut(BaseOut):
    username: str
    name: str
    email: str | None
    role_id: str
    role: Ref
    status: str
    must_change_password: bool
    last_login_at: datetime | None
    employee_id: str | None
