"""holiday calendar (financial-year calendars + holidays) and holidays:* permissions

Revision ID: f3b8c6d2a419
Revises: e2a7b5c9d318
Create Date: 2026-12-19 10:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'f3b8c6d2a419'
down_revision = 'e2a7b5c9d318'
branch_labels = None
depends_on = None

HOLIDAY_PERMISSIONS = ('holidays:create', 'holidays:update', 'holidays:delete')
# Roles that get the permissions automatically. Roles are created by admins at runtime, so the
# only HR role this repo knows is the demo "HR Manager"; matching is case-insensitive and a
# no-op when no such role exists. Any other role is granted in the Roles screen.
HR_ROLE_NAMES = ('hr manager', 'hr')


def upgrade() -> None:
    op.create_table(
        'holiday_calendars',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('financial_year', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='draft', nullable=False),
        sa.Column('floating_quota', sa.Integer(), server_default=sa.text('2'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('floating_quota BETWEEN 0 AND 30', name='ck_holiday_calendars_quota'),
        sa.CheckConstraint("status IN ('draft', 'published')", name='ck_holiday_calendars_status'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('financial_year', name='uq_holiday_calendars_financial_year'),
    )
    op.create_table(
        'holidays',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('calendar_id', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('type', sa.String(length=20), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("type IN ('fixed', 'floating')", name='ck_holidays_type'),
        sa.ForeignKeyConstraint(['calendar_id'], ['holiday_calendars.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('calendar_id', 'date', name='uq_holidays_calendar_date'),
    )
    op.create_index(op.f('ix_holidays_calendar_id'), 'holidays', ['calendar_id'])
    _grant_hr_role()


def _roles():
    return sa.table('roles', sa.column('id'), sa.column('name'), sa.column('permissions', sa.JSON))


def _grant_hr_role() -> None:
    """Additive and idempotent. Super Admin needs nothing: it resolves to the full catalog."""
    bind, roles = op.get_bind(), _roles()
    rows = bind.execute(
        sa.select(roles.c.id, roles.c.permissions).where(sa.func.lower(roles.c.name).in_(HR_ROLE_NAMES))
    ).all()
    for role_id, perms in rows:
        merged = list(dict.fromkeys([*(perms or []), *HOLIDAY_PERMISSIONS]))
        bind.execute(roles.update().where(roles.c.id == role_id).values(permissions=merged))


def _strip_permissions() -> None:
    bind, roles = op.get_bind(), _roles()
    for role_id, perms in bind.execute(sa.select(roles.c.id, roles.c.permissions)).all():
        kept = [p for p in (perms or []) if not p.startswith('holidays:')]
        if len(kept) != len(perms or []):
            bind.execute(roles.update().where(roles.c.id == role_id).values(permissions=kept))


def downgrade() -> None:
    _strip_permissions()
    op.drop_index(op.f('ix_holidays_calendar_id'), table_name='holidays')
    op.drop_table('holidays')
    op.drop_table('holiday_calendars')
