"""为 defense_assignment 增加答辩现场问答纪要(qa_minutes)与二辩标记(is_retake)(R2.2).

Revision ID: 0020_defense_minutes
Revises: 0019_ai_chat_persistence
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020_defense_minutes"
down_revision: Union[str, None] = "0019_ai_chat_persistence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("defense_assignment", sa.Column("qa_minutes", sa.Text(), nullable=True, comment="答辩现场提问与回答纪要"))
    op.add_column("defense_assignment", sa.Column("qa_updated_by", sa.BigInteger(), nullable=True, comment="纪要最后更新人"))
    op.add_column("defense_assignment", sa.Column("qa_updated_at", sa.DateTime(), nullable=True, comment="纪要最后更新时间"))
    op.add_column(
        "defense_assignment",
        sa.Column("is_retake", sa.Boolean(), nullable=False, server_default=sa.text("false"), comment="是否二辩/重答辩席位"),
    )


def downgrade() -> None:
    op.drop_column("defense_assignment", "is_retake")
    op.drop_column("defense_assignment", "qa_updated_at")
    op.drop_column("defense_assignment", "qa_updated_by")
    op.drop_column("defense_assignment", "qa_minutes")
