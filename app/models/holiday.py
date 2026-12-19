from datetime import date

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, pk


class HolidayCalendar(TimestampMixin, Base):
    """One calendar per financial year (1 Apr - 31 Mar); `financial_year` is the start year."""

    __tablename__ = "holiday_calendars"
    __table_args__ = (
        UniqueConstraint("financial_year", name="uq_holiday_calendars_financial_year"),
        CheckConstraint("floating_quota BETWEEN 0 AND 30", name="ck_holiday_calendars_quota"),
        CheckConstraint("status IN ('draft', 'published')", name="ck_holiday_calendars_status"),
    )

    id: Mapped[str] = pk("hcal")
    financial_year: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    floating_quota: Mapped[int] = mapped_column(Integer, default=2, server_default=text("2"))

    # passive_deletes: the FK is ON DELETE CASCADE, so deleting a calendar needs no child load.
    holidays: Mapped[list["Holiday"]] = relationship(
        back_populates="calendar",
        order_by="Holiday.date",
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Holiday(TimestampMixin, Base):
    __tablename__ = "holidays"
    __table_args__ = (
        UniqueConstraint("calendar_id", "date", name="uq_holidays_calendar_date"),
        CheckConstraint("type IN ('fixed', 'floating')", name="ck_holidays_type"),
    )

    id: Mapped[str] = pk("hol")
    calendar_id: Mapped[str] = mapped_column(
        ForeignKey("holiday_calendars.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    date: Mapped[date] = mapped_column(Date)
    type: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(String(500))

    calendar: Mapped[HolidayCalendar] = relationship(back_populates="holidays", lazy="raise_on_sql")
