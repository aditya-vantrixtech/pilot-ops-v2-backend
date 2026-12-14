from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

T = TypeVar("T")


class CamelModel(BaseModel):
    """camelCase on the wire, snake_case in Python."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        extra="ignore",
    )


class Ref(CamelModel):
    id: str
    name: str


class BaseOut(CamelModel):
    id: str
    created_at: datetime
    updated_at: datetime


class PageMeta(CamelModel):
    page: int
    page_size: int
    total: int


class Page(CamelModel, Generic[T]):
    data: list[T]
    meta: PageMeta


class CurrentUser(CamelModel):
    id: str
    username: str
    name: str
    role: str  # role name
    permissions: list[str]
    must_change_password: bool
    # Internal (never serialized): used for Super Admin checks.
    role_id: str = Field(default="", exclude=True)


def partial(model: type[BaseModel], name: str | None = None) -> type[CamelModel]:
    """Derive a PATCH model: every field of `model` becomes optional (default None)."""
    from pydantic import create_model

    fields = {
        n: (f.annotation | None, Field(None, alias=f.alias)) for n, f in model.model_fields.items()
    }
    return create_model(name or f"{model.__name__}Patch", __base__=CamelModel, **fields)
