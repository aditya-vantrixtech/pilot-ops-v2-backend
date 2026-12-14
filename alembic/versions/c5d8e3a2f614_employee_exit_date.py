"""employee exit date

Revision ID: c5d8e3a2f614
Revises: b7e4f2a91c35
Create Date: 2026-12-14 12:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'c5d8e3a2f614'
down_revision = 'b7e4f2a91c35'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('employees', sa.Column('exit_date', sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column('employees', 'exit_date')
