"""job match criteria (salary budget, max notice)

Revision ID: d1f6a4b8c207
Revises: c5d8e3a2f614
Create Date: 2026-12-16 10:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'd1f6a4b8c207'
down_revision = 'c5d8e3a2f614'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('jobs', sa.Column('budget_max', sa.Numeric(14, 2), nullable=True))
    op.add_column('jobs', sa.Column('max_notice_days', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('jobs', 'max_notice_days')
    op.drop_column('jobs', 'budget_max')
