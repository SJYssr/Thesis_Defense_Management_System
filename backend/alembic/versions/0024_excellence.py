"""新增优秀毕业论文(设计)推优评选表(G5).

Revision ID: 0024_excellence
Revises: 0023_defense_deferral
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024_excellence"
down_revision = "0023_defense_deferral"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "excellence_nomination",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False, unique=True),
        sa.Column("student_id", sa.BigInteger(), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("academic_year", sa.String(32), nullable=False),
        sa.Column("award_level", sa.String(16), nullable=False, server_default="COLLEGE"),
        sa.Column("final_score", sa.Integer(), nullable=True),
        sa.Column("plagiarism_rate", sa.Float(), nullable=True),
        sa.Column("nomination_reason", sa.Text(), nullable=False),
        sa.Column("nominated_by", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="NOMINATED"),
        sa.Column("review_comment", sa.String(500), nullable=True),
        sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
    )
    op.create_index("ix_excellence_year", "excellence_nomination", ["academic_year"])
    op.create_index("ix_excellence_status", "excellence_nomination", ["status"])
    op.create_index("ix_excellence_student", "excellence_nomination", ["student_id"])
    op.create_index("ix_excellence_teacher", "excellence_nomination", ["teacher_id"])


def downgrade() -> None:
    op.drop_index("ix_excellence_teacher", table_name="excellence_nomination")
    op.drop_index("ix_excellence_student", table_name="excellence_nomination")
    op.drop_index("ix_excellence_status", table_name="excellence_nomination")
    op.drop_index("ix_excellence_year", table_name="excellence_nomination")
    op.drop_table("excellence_nomination")
