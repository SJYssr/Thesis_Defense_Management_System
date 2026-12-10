"""新建 topic_change_request 表支持中途换题/改题二级审批流(G2).

Revision ID: 0021_topic_change
Revises: 0020_defense_minutes
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021_topic_change"
down_revision: Union[str, None] = "0020_defense_minutes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "topic_change_request",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False),
        sa.Column("student_id", sa.BigInteger(), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("old_topic_id", sa.BigInteger(), sa.ForeignKey("graduation_topic.id"), nullable=False),
        sa.Column("change_type", sa.String(length=24), nullable=False, comment="TITLE_ADJUST/TOPIC_SWITCH"),
        sa.Column("new_topic_id", sa.BigInteger(), sa.ForeignKey("graduation_topic.id"), nullable=True),
        sa.Column("new_title", sa.String(length=255), nullable=True),
        sa.Column("new_description", sa.Text(), nullable=True),
        sa.Column("new_requirements", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING_TEACHER"),
        sa.Column("teacher_comment", sa.String(length=500), nullable=True),
        sa.Column("teacher_reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("admin_comment", sa.String(length=500), nullable=True),
        sa.Column("admin_reviewed_by", sa.BigInteger(), nullable=True),
        sa.Column("admin_reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_topic_change_cycle_status", "topic_change_request", ["cycle_id", "status"])
    op.create_index("ix_topic_change_teacher_status", "topic_change_request", ["teacher_id", "status"])
    op.create_index("ix_topic_change_student", "topic_change_request", ["student_id"])


def downgrade() -> None:
    op.drop_index("ix_topic_change_student", table_name="topic_change_request")
    op.drop_index("ix_topic_change_teacher_status", table_name="topic_change_request")
    op.drop_index("ix_topic_change_cycle_status", table_name="topic_change_request")
    op.drop_table("topic_change_request")
