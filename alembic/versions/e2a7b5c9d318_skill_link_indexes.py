"""index skill_id on skill link tables (posting lists for talent matching)

Revision ID: e2a7b5c9d318
Revises: d1f6a4b8c207
Create Date: 2026-12-16 16:00:00.000000
"""
from alembic import op

revision = 'e2a7b5c9d318'
down_revision = 'd1f6a4b8c207'
branch_labels = None
depends_on = None

TABLES = ('employee_skills', 'candidate_skills', 'job_skills')


def upgrade() -> None:
    for t in TABLES:
        op.create_index(f'ix_{t}_skill_id', t, ['skill_id'])


def downgrade() -> None:
    for t in TABLES:
        op.drop_index(f'ix_{t}_skill_id', table_name=t)
