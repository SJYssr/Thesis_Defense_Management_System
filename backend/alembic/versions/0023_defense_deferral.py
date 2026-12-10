"""新增缓/延期答辩二级审批申请表(G4).

Revision ID: 0023_defense_deferral
Revises: 0022_thesis_evaluation
Create Date: 2026-12-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023_defense_deferral"
down_revision = "0022_thesis_evaluation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "defense_deferral_request",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False),
        sa.Column("student_id", sa.BigInteger(), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("assignment_id", sa.BigInteger(), sa.ForeignKey("defense_assignment.id"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("attachment_file_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="PENDING_TEACHER"),
        sa.Column("teacher_comment", sa.String(500), nullable=True),
        sa.Column("teacher_reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("admin_comment", sa.String(500), nullable=True),
        sa.Column("admin_reviewed_by", sa.BigInteger(), nullable=True),
        sa.Column("admin_reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
    )
    op.create_index("ix_deferral_cycle", "defense_deferral_request", ["cycle_id"])
    op.create_index("ix_deferral_student", "defense_deferral_request", ["student_id"])
    op.create_index("ix_deferral_teacher", "defense_deferral_request", ["teacher_id"])
    op.create_index("ix_deferral_status", "defense_deferral_request", ["status"])


def downgrade() -> None:
    op.drop_index("ix_deferral_status", table_name="defense_deferral_request")
    op.drop_index("ix_deferral_teacher", table_name="defense_deferral_request")
    op.drop_index("ix_deferral_student", table_name="defense_deferral_request")
    op.drop_index("ix_deferral_cycle", table_name="defense_deferral_request")
    op.drop_table("defense_deferral_request")
