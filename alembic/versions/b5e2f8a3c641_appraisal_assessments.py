"""appraisal assessments: summaries, ratings, sign-off timestamps and scored items

Revision ID: b5e2f8a3c641
Revises: a4d9e1c7b520
Create Date: 2026-12-19 18:00:00.000000
"""
import sqlalchemy as sa

from alembic import op

revision = 'b5e2f8a3c641'
down_revision = 'a4d9e1c7b520'
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    sa.Column('self_summary', sa.Text(), nullable=True),
    sa.Column('manager_summary', sa.Text(), nullable=True),
    sa.Column('computed_rating', sa.Numeric(2, 1), nullable=True),
    sa.Column('override_rating', sa.Numeric(2, 1), nullable=True),
    sa.Column('override_reason', sa.String(length=1000), nullable=True),
    sa.Column('overall_rating', sa.Numeric(2, 1), nullable=True),
    sa.Column('self_submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('manager_submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finalized_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finalized_by', sa.String(length=40), nullable=True),
)
CHECKS = {
    'ck_appraisals_computed': 'computed_rating IS NULL OR computed_rating BETWEEN 1 AND 5',
    'ck_appraisals_overall': 'overall_rating IS NULL OR overall_rating BETWEEN 1 AND 5',
    'ck_appraisals_override': 'override_rating IS NULL OR override_rating BETWEEN 1 AND 5',
}


def upgrade() -> None:
    for col in NEW_COLUMNS:
        op.add_column('appraisals', col.copy())
    for name, expr in CHECKS.items():
        op.create_check_constraint(name, 'appraisals', expr)

    op.create_table(
        'appraisal_items',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('appraisal_id', sa.String(length=40), nullable=False),
        sa.Column('goal_id', sa.String(length=40), nullable=True),
        sa.Column('is_general', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('weight', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('position', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('self_score', sa.SmallInteger(), nullable=True),
        sa.Column('self_comment', sa.String(length=2000), nullable=True),
        sa.Column('manager_score', sa.SmallInteger(), nullable=True),
        sa.Column('manager_comment', sa.String(length=2000), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('weight BETWEEN 0 AND 100', name='ck_appraisal_items_weight'),
        sa.CheckConstraint('self_score IS NULL OR self_score BETWEEN 1 AND 5', name='ck_appraisal_items_self'),
        sa.CheckConstraint(
            'manager_score IS NULL OR manager_score BETWEEN 1 AND 5', name='ck_appraisal_items_manager'
        ),
        sa.ForeignKeyConstraint(['appraisal_id'], ['appraisals.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['goal_id'], ['goals.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('appraisal_id', 'goal_id', name='uq_appraisal_items_goal'),
    )
    op.create_index(op.f('ix_appraisal_items_appraisal_id'), 'appraisal_items', ['appraisal_id'])
    op.create_index(
        'uq_appraisal_items_general', 'appraisal_items', ['appraisal_id'], unique=True,
        postgresql_where=sa.text('is_general'),
    )


def downgrade() -> None:
    op.drop_table('appraisal_items')
    for name in CHECKS:
        op.drop_constraint(name, 'appraisals', type_='check')
    for col in NEW_COLUMNS:
        op.drop_column('appraisals', col.name)
