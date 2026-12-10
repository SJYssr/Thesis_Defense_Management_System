"""扩展 ai_message 持久化推理轨迹/引用/专家标签并增加会话更新时间索引."""
import sqlalchemy as sa

from alembic import op

revision = "0019_ai_chat_persistence"
down_revision = "0018_plagiarism_check"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_message", sa.Column("steps_json", sa.Text(), nullable=True, comment="推理轨迹步骤 JSON"))
    op.add_column("ai_message", sa.Column("citations_json", sa.Text(), nullable=True, comment="引用核验结果 JSON"))
    op.add_column("ai_message", sa.Column("specialist_label", sa.String(64), nullable=True, comment="协作专家中文标签"))
    op.add_column(
        "ai_message",
        sa.Column("degraded", sa.Boolean(), nullable=False, server_default=sa.false(), comment="是否降级作答"),
    )
    op.create_index("ix_ai_conv_user_updated", "ai_conversation", ["user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_ai_conv_user_updated", table_name="ai_conversation")
    op.drop_column("ai_message", "degraded")
    op.drop_column("ai_message", "specialist_label")
    op.drop_column("ai_message", "citations_json")
    op.drop_column("ai_message", "steps_json")
