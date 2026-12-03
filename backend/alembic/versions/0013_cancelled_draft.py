"""记录答辩取消时的草稿状态，保留无法追溯的历史场次。"""
import sqlalchemy as sa

from alembic import op

revision = "0013_cancelled_draft"
down_revision = "0012_audit_timestamps_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("defense_session", sa.Column(
        "cancelled_as_draft", sa.Boolean(), nullable=True, comment="取消时仍是未发布草稿，历史来源未知时为空",
    ))
    # 旧取消记录没有状态来源；发布操作、已发布场次改期或明确的发布通知均可证明其曾公开。
    # 缺少这些证据不能推断为草稿。保留 NULL，在学生端维持原先可见性。
    op.execute("""
        UPDATE defense_session SET cancelled_as_draft = FALSE
        WHERE status = 'CANCELLED' AND (
            EXISTS (SELECT 1 FROM defense_schedule_change c
                    WHERE c.session_id = defense_session.id)
            OR EXISTS (SELECT 1 FROM notification n
                       WHERE n.business_type = 'DEFENSE_SESSION' AND n.business_id = defense_session.id
                         AND n.title LIKE '答辩安排发布:%')
            OR EXISTS (SELECT 1 FROM operation_log l
                       WHERE l.module = 'DEFENSE' AND l.action = 'PUBLISH_SESSION'
                         AND l.detail LIKE '发布场次#' || CAST(defense_session.id AS VARCHAR) || ' %')
        )
    """)


def downgrade() -> None:
    op.drop_column("defense_session", "cancelled_as_draft")
