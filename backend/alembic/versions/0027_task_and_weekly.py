"""任务书和周报保留上传原件，周报草稿独立于已提交的指导记录。

Revision ID: 0027_task_and_weekly
Revises: 0026_report_files
"""
import sqlalchemy as sa
from alembic import op

revision = "0027_task_and_weekly"
down_revision = "0026_report_files"
branch_labels = None
depends_on = None

_FILES = (
    ("task_book", "file_id", "任务书原件"),
    ("guidance_record", "file_id", "周报原件"),
    ("graduation_cycle", "weekly_draft_file_id", "学生尚未提交的周报原件"),
)


def upgrade() -> None:
    for table, column, comment in _FILES:
        op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True, comment=comment))
        op.create_foreign_key(f"fk_{table}_{column}", table, "sys_file", [column], ["id"])
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    for table, column, _ in reversed(_FILES):
        op.drop_index(f"ix_{table}_{column}", table_name=table)
        op.drop_constraint(f"fk_{table}_{column}", table, type_="foreignkey")
        op.drop_column(table, column)
