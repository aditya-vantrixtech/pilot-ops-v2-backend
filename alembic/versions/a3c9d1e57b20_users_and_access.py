"""users and access (roles, users, Super Admin seed)

Revision ID: a3c9d1e57b20
Revises: 92fe7788e1f1
Create Date: 2026-12-13 10:00:00.000000
"""
import sqlalchemy as sa
from argon2 import PasswordHasher

from alembic import op
from app.core.config import get_settings
from app.core.permissions import ALL_PERMISSIONS, SUPER_ADMIN_ROLE_ID, SUPER_ADMIN_ROLE_NAME
from app.services.seed import SUPERADMIN_ID, SUPERADMIN_USERNAME, check_initial_password_allowed

revision = 'a3c9d1e57b20'
down_revision = '92fe7788e1f1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'roles',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.String(length=500), server_default='', nullable=False),
        sa.Column('permissions', sa.JSON(), nullable=False),
        sa.Column('is_system', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_roles_name_lower', 'roles', [sa.text('lower(name)')], unique=True)
    op.create_table(
        'users',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('username', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=True),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('role_id', sa.String(length=40), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('must_change_password', sa.Boolean(), nullable=False),
        sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('password_changed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('employee_id', sa.String(length=40), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['role_id'], ['roles.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('uq_users_username_lower', 'users', [sa.text('lower(username)')], unique=True)
    op.create_index('uq_users_email_lower', 'users', [sa.text('lower(email)')], unique=True)
    op.create_index(op.f('ix_users_role_id'), 'users', ['role_id'])
    op.create_index(op.f('ix_users_status'), 'users', ['status'])
    op.create_index(op.f('ix_users_employee_id'), 'users', ['employee_id'])

    _seed()


def _seed() -> None:
    """Idempotent: only inserts what is missing, never touches an existing user's password."""
    bind = op.get_bind()
    roles = sa.table(
        'roles', sa.column('id'), sa.column('name'), sa.column('description'),
        sa.column('permissions', sa.JSON), sa.column('is_system'),
    )
    users = sa.table(
        'users', sa.column('id'), sa.column('username'), sa.column('name'), sa.column('password_hash'),
        sa.column('role_id'), sa.column('status'), sa.column('must_change_password'),
    )
    if not bind.execute(sa.select(roles.c.id).where(roles.c.id == SUPER_ADMIN_ROLE_ID)).first():
        bind.execute(roles.insert().values(
            id=SUPER_ADMIN_ROLE_ID, name=SUPER_ADMIN_ROLE_NAME,
            description='Full access to everything, including future permissions',
            permissions=list(ALL_PERMISSIONS), is_system=True,
        ))
    exists = bind.execute(
        sa.select(users.c.id).where(sa.func.lower(users.c.username) == SUPERADMIN_USERNAME)
    ).first()
    if not exists:
        check_initial_password_allowed()
        bind.execute(users.insert().values(
            id=SUPERADMIN_ID, username=SUPERADMIN_USERNAME, name='Super Admin',
            password_hash=PasswordHasher().hash(get_settings().superadmin_initial_password),
            role_id=SUPER_ADMIN_ROLE_ID, status='active', must_change_password=True,
        ))


def downgrade() -> None:
    op.drop_table('users')
    op.drop_table('roles')
