"""Persist deadlines for initial indexing, provider retries and expired workers."""
from alembic import op
import sqlalchemy as sa

revision = "0010_document_index_retry"
down_revision = "0009_vector_projection_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_document", sa.Column("index_attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("ai_document", sa.Column("index_retry_at", sa.DateTime(), nullable=True))
    op.create_index("ix_ai_document_index_due", "ai_document", ["index_status", "index_retry_at"])
    docs = sa.table("ai_document", sa.column("index_status"), sa.column("error_message"), sa.column("index_retry_at"))
    retryable = (
        "自动索引未完成，请检查任务队列后重试", "向量服务未能完成索引，请稍后重试或联系管理员检查模型配置",
        "向量模型服务认证失败，请联系管理员检查供应商绑定", "向量模型服务调用受限，请稍后重试或联系管理员检查供应商配额",
        "向量模型服务暂时不可用，请稍后重试，持续失败时请联系管理员",
    )
    op.execute(docs.update().where(docs.c.index_status == "FAILED", docs.c.error_message.in_(retryable))
               .values(index_retry_at=sa.func.now()))


def downgrade() -> None:
    op.drop_index("ix_ai_document_index_due", table_name="ai_document")
    with op.batch_alter_table("ai_document") as batch:
        batch.drop_column("index_retry_at")
        batch.drop_column("index_attempts")
