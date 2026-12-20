"""employee self-service portal: shareable documents and the system "Employee" role

Revision ID: c6f3a9b4d752
Revises: b5e2f8a3c641
Create Date: 2026-12-20 10:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'c6f3a9b4d752'
down_revision = 'b5e2f8a3c641'
branch_labels = None
depends_on = None

EMPLOYEE_ROLE_ID = 'role_employee'


def upgrade() -> None:
    # Existing documents start unshared: HR decides what employees may see.
    op.add_column(
        'employee_documents',
        sa.Column('shared_with_employee', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    )
    _seed_employee_role()


def _seed_employee_role() -> None:
    """Idempotent. Same rule as app.services.seed: a protected, permission-less system role,
    named differently if an admin already took the name "Employee"."""
    bind = op.get_bind()
    roles = sa.table(
        'roles', sa.column('id'), sa.column('name'), sa.column('description'),
        sa.column('permissions', sa.JSON), sa.column('is_system'),
    )
    if bind.execute(sa.select(roles.c.id).where(roles.c.id == EMPLOYEE_ROLE_ID)).first():
        return
    taken = bind.execute(
        sa.select(roles.c.id).where(sa.func.lower(roles.c.name) == 'employee')
    ).first()
    bind.execute(roles.insert().values(
        id=EMPLOYEE_ROLE_ID,
        name='Employee (self-service)' if taken else 'Employee',
        description='Self-service only: own profile, tickets, goals and appraisals',
        permissions=[], is_system=True,
    ))


def downgrade() -> None:
    bind = op.get_bind()
    # users on the role must be moved first (users.role_id has no ON DELETE), so only remove the
    # role when nobody uses it
    in_use = bind.execute(
        sa.text("SELECT 1 FROM users WHERE role_id = :r LIMIT 1"), {"r": EMPLOYEE_ROLE_ID}
    ).first()
    if not in_use:
        bind.execute(sa.text("DELETE FROM roles WHERE id = :r"), {"r": EMPLOYEE_ROLE_ID})
    op.drop_column('employee_documents', 'shared_with_employee')
