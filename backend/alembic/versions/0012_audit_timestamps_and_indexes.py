"""Add created_at server defaults on audit/history tables and missing hot-path indexes.

Revision ID: 0012_audit_timestamps_and_indexes
Revises: 0011_identity_case
Create Date: 2026-12-02 02:42:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_audit_timestamps_and_indexes"
down_revision: str | Sequence[str] | None = "0011_identity_case"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TIMESTAMP_TABLES = (
    "topic_attachment",
    "review_record",
    "login_log",
    "stage_task_version",
    "defense_schedule_change",
    "archive_download_log",
)

_INDEXES = (
    ("ix_ai_document_file_id", "ai_document", ["file_id"]),
    ("ix_graduation_material_file_file_id", "graduation_material_file", ["file_id"]),
    ("ix_archive_file_file_id", "archive_file", ["file_id"]),
    ("ix_topic_attachment_file_id", "topic_attachment", ["file_id"]),
    ("ix_sys_file_uploader_created", "sys_file", ["uploader_id", "created_at"]),
    ("ix_notification_user_read_id", "notification", ["user_id", "is_read", "id"]),
    ("ix_review_record_business", "review_record", ["business_type", "business_id"]),
    ("ix_review_record_student_action", "review_record", ["student_id", "action"]),
    ("ix_selection_teacher_status_active", "topic_selection", ["teacher_id", "status", "active_flag"]),
    ("ix_announcement_status_publish", "announcement", ["status", "publish_time"]),
    ("ix_student_profile_class_id", "student_profile", ["class_id"]),
)


def upgrade() -> None:
    """Upgrade schema."""
    for table in _TIMESTAMP_TABLES:
        op.alter_column(
            table,
            "created_at",
            existing_type=sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            existing_nullable=True,
        )
    # 回填历史审核记录的空 created_at, 防止 ORDER BY created_at DESC 时 NULL 排在最前
    op.execute(
        "UPDATE review_record SET created_at = COALESCE(updated_at, CURRENT_TIMESTAMP) "
        "WHERE created_at IS NULL"
    )
    for name, table, cols in _INDEXES:
        op.create_index(name, table, cols, unique=False, if_not_exists=True)
    # 删除与 ix_defense_assignment_cycle_id 重复的索引
    op.drop_index("ix_assignment_cycle", table_name="defense_assignment", if_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.create_index("ix_assignment_cycle", "defense_assignment", ["cycle_id"], unique=False, if_not_exists=True)
    for name, table, _ in reversed(_INDEXES):
        op.drop_index(name, table_name=table, if_exists=True)
    for table in reversed(_TIMESTAMP_TABLES):
        op.alter_column(
            table,
            "created_at",
            existing_type=sa.DateTime(),
            server_default=None,
            existing_nullable=True,
        )
