"""对齐校标开题报告(8章+来源/类型)与任务书(9阶段进度表)字段(A0).

Revision ID: 0025_template_standards
Revises: 0024_excellence
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025_template_standards"
down_revision = "0024_excellence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("opening_report", sa.Column("topic_source", sa.String(32), nullable=True))
    op.add_column("opening_report", sa.Column("topic_category", sa.String(32), nullable=True))
    op.add_column("opening_report", sa.Column("literature_review", sa.Text(), nullable=True))
    op.add_column("opening_report", sa.Column("expected_results", sa.Text(), nullable=True))
    op.add_column("task_book", sa.Column("schedule_items_json", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("task_book", "schedule_items_json")
    op.drop_column("opening_report", "expected_results")
    op.drop_column("opening_report", "literature_review")
    op.drop_column("opening_report", "topic_category")
    op.drop_column("opening_report", "topic_source")
