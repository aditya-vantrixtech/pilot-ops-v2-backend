from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.permissions import ALL_PERMISSIONS, SUPER_ADMIN_ROLE_ID
from app.models.base import Base, TimestampMixin, pk


class Role(TimestampMixin, Base):
    __tablename__ = "roles"
    __table_args__ = (Index("uq_roles_name_lower", text("lower(name)"), unique=True),)

    id: Mapped[str] = pk("role")
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))

    @property
    def is_super_admin(self) -> bool:
        return self.id == SUPER_ADMIN_ROLE_ID

    @property
    def effective_permissions(self) -> list[str]:
        """Super Admin always resolves to the full catalog, including future permissions."""
        return list(ALL_PERMISSIONS) if self.is_super_admin else sorted(set(self.permissions or []))


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_username_lower", text("lower(username)"), unique=True),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[str] = pk("usr")
    username: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(150))
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Access tokens issued before this instant are rejected (password change / admin reset).
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    employee_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )

    role: Mapped[Role] = relationship(lazy="joined")

    def __repr__(self) -> str:  # never include the hash
        return f"<User {self.id} {self.username}>"


class RefreshToken(Base):
    """Server-side record of an opaque refresh token (only its SHA-256 is stored).

    Tokens rotate on every use; `family_id` groups a login's chain so reuse of a rotated token
    can revoke the whole chain.
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[str] = pk("rt")
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family_id: Mapped[str] = mapped_column(String(40), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
