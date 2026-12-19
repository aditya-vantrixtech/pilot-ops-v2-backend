"""appraisal cycles, appraisals (launch snapshot), goals / KPIs and appraisals:* permissions

Revision ID: a4d9e1c7b520
Revises: f3b8c6d2a419
Create Date: 2026-12-19 15:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'a4d9e1c7b520'
down_revision = 'f3b8c6d2a419'
branch_labels = None
depends_on = None

PERMISSIONS = ('appraisals:view', 'appraisals:create', 'appraisals:edit', 'appraisals:delete')
# Same rule as the holiday migration: additive, idempotent, no-op without such a role.
HR_ROLE_NAMES = ('hr manager', 'hr')


def _ts():
    return [
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        'appraisal_cycles',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('type', sa.String(length=20), nullable=False),
        sa.Column('period_start', sa.Date(), nullable=False),
        sa.Column('period_end', sa.Date(), nullable=False),
        sa.Column('self_due', sa.Date(), nullable=False),
        sa.Column('manager_due', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='draft', nullable=False),
        sa.Column('launched_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.CheckConstraint("type IN ('quarterly', 'half_yearly', 'yearly')", name='ck_appraisal_cycles_type'),
        sa.CheckConstraint(
            "status IN ('draft', 'open', 'closed', 'released')", name='ck_appraisal_cycles_status'
        ),
        sa.CheckConstraint('period_end > period_start', name='ck_appraisal_cycles_period'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_appraisal_cycles_name_lower', 'appraisal_cycles', [sa.text('lower(name)')], unique=True)
    op.create_index(op.f('ix_appraisal_cycles_status'), 'appraisal_cycles', ['status'])

    op.create_table(
        'appraisals',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('cycle_id', sa.String(length=40), nullable=False),
        sa.Column('employee_id', sa.String(length=40), nullable=False),
        sa.Column('manager_id', sa.String(length=40), nullable=True),
        sa.Column('department_id', sa.String(length=40), nullable=True),
        sa.Column('status', sa.String(length=20), server_default='pending_self', nullable=False),
        *_ts(),
        sa.CheckConstraint(
            "status IN ('pending_self', 'self_submitted', 'manager_submitted', 'finalized')",
            name='ck_appraisals_status',
        ),
        sa.ForeignKeyConstraint(['cycle_id'], ['appraisal_cycles.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['manager_id'], ['employees.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['department_id'], ['departments.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('cycle_id', 'employee_id', name='uq_appraisals_cycle_employee'),
    )
    for col in ('cycle_id', 'employee_id', 'manager_id'):
        op.create_index(op.f(f'ix_appraisals_{col}'), 'appraisals', [col])

    op.create_table(
        'goals',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('employee_id', sa.String(length=40), nullable=False),
        sa.Column('cycle_id', sa.String(length=40), nullable=True),
        sa.Column('kind', sa.String(length=10), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.String(length=2000), nullable=True),
        sa.Column('target_value', sa.Numeric(14, 2), nullable=True),
        sa.Column('current_value', sa.Numeric(14, 2), server_default=sa.text('0'), nullable=False),
        sa.Column('unit', sa.String(length=40), nullable=True),
        sa.Column('weight', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('manual_progress', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('created_by', sa.String(length=40), nullable=True),
        sa.Column('approved_by', sa.String(length=40), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.CheckConstraint("kind IN ('kpi', 'goal')", name='ck_goals_kind'),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'in_progress', 'completed', 'cancelled')",
            name='ck_goals_status',
        ),
        sa.CheckConstraint('weight BETWEEN 0 AND 100', name='ck_goals_weight'),
        sa.CheckConstraint('manual_progress BETWEEN 0 AND 100', name='ck_goals_progress'),
        sa.CheckConstraint('target_value IS NULL OR target_value > 0', name='ck_goals_target'),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['cycle_id'], ['appraisal_cycles.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_goals_employee_id'), 'goals', ['employee_id'])
    op.create_index(op.f('ix_goals_cycle_id'), 'goals', ['cycle_id'])
    op.create_index(op.f('ix_goals_status'), 'goals', ['status'])
    op.create_index('ix_goals_employee_cycle', 'goals', ['employee_id', 'cycle_id'])

    op.create_table(
        'goal_updates',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('goal_id', sa.String(length=40), nullable=False),
        sa.Column('value', sa.Numeric(14, 2), nullable=True),
        sa.Column('progress', sa.Integer(), nullable=False),
        sa.Column('note', sa.String(length=1000), nullable=True),
        sa.Column('created_by', sa.String(length=40), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['goal_id'], ['goals.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_goal_updates_goal_id'), 'goal_updates', ['goal_id'])
    _grant_hr_role()


def _roles():
    return sa.table('roles', sa.column('id'), sa.column('name'), sa.column('permissions', sa.JSON))


def _grant_hr_role() -> None:
    bind, roles = op.get_bind(), _roles()
    rows = bind.execute(
        sa.select(roles.c.id, roles.c.permissions).where(sa.func.lower(roles.c.name).in_(HR_ROLE_NAMES))
    ).all()
    for role_id, perms in rows:
        merged = list(dict.fromkeys([*(perms or []), *PERMISSIONS]))
        bind.execute(roles.update().where(roles.c.id == role_id).values(permissions=merged))


def _strip_permissions() -> None:
    bind, roles = op.get_bind(), _roles()
    for role_id, perms in bind.execute(sa.select(roles.c.id, roles.c.permissions)).all():
        kept = [p for p in (perms or []) if not p.startswith('appraisals:')]
        if len(kept) != len(perms or []):
            bind.execute(roles.update().where(roles.c.id == role_id).values(permissions=kept))


def downgrade() -> None:
    _strip_permissions()
    op.drop_table('goal_updates')
    op.drop_table('goals')
    op.drop_table('appraisals')
    op.drop_table('appraisal_cycles')
