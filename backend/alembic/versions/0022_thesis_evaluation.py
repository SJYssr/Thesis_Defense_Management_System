"""新建 thesis_evaluation 表支持导师评阅与交叉盲审评阅三方加权总评(G3).

Revision ID: 0022_thesis_evaluation
Revises: 0021_topic_change
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0022_thesis_evaluation"
down_revision: Union[str, None] = "0021_topic_change"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "thesis_evaluation",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False),
        sa.Column("student_id", sa.BigInteger(), nullable=False),
        sa.Column("evaluator_role", sa.String(length=24), nullable=False, comment="SUPERVISOR/PEER_REVIEWER"),
        sa.Column("evaluator_teacher_id", sa.BigInteger(), sa.ForeignKey("teacher_profile.id"), nullable=False),
        sa.Column("score", sa.Numeric(5, 1), nullable=True),
        sa.Column("sub_scores_json", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ASSIGNED"),
        sa.Column("is_blind", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cycle_id", "evaluator_role", name="uq_eval_cycle_role"),
    )
    op.create_index("ix_eval_teacher_role", "thesis_evaluation", ["evaluator_teacher_id", "evaluator_role"])
    op.create_index("ix_eval_cycle", "thesis_evaluation", ["cycle_id"])


def downgrade() -> None:
    op.drop_index("ix_eval_cycle", table_name="thesis_evaluation")
    op.drop_index("ix_eval_teacher_role", table_name="thesis_evaluation")
    op.drop_table("thesis_evaluation")
