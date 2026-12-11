from datetime import date, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship

from app.models.base import Base, TimestampMixin, pk
from app.models.employee import Employee


class Asset(TimestampMixin, Base):
    __tablename__ = "assets"

    id: Mapped[str] = pk("ast")
    name: Mapped[str] = mapped_column(String(200))
    serial_number: Mapped[str] = mapped_column(String(120), unique=True)
    category: Mapped[str] = mapped_column(String(80), index=True)
    brand: Mapped[str] = mapped_column(String(80), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="Available", index=True)
    assigned_to_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )
    location: Mapped[str] = mapped_column(String(150), default="")
    purchase_date: Mapped[date] = mapped_column()
    warranty_expiry: Mapped[date] = mapped_column(index=True)

    assigned_to: Mapped[Employee | None] = relationship(
        foreign_keys=[assigned_to_id], lazy="raise_on_sql"
    )


class AssetAssignment(TimestampMixin, Base):
    __tablename__ = "asset_assignments"
    __table_args__ = (
        # At most one open (not yet returned) assignment per asset, even under concurrent requests.
        Index(
            "uq_asset_open_assignment",
            "asset_id",
            unique=True,
            postgresql_where=text("returned_at IS NULL"),
        ),
    )

    id: Mapped[str] = pk("asg")
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The acting user may be the auth stub (no employee row): no FK.
    assigned_by_id: Mapped[str] = mapped_column(String(40))

    employee: Mapped[Employee] = relationship(foreign_keys=[employee_id], lazy="raise_on_sql")


def asset_load_options() -> list:
    return [joinedload(Asset.assigned_to)]
