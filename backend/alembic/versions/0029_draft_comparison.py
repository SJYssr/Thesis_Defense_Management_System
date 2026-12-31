"""阶段报告首次送审前允许学生对照刚替换的草稿，不延长旧文件的清理期限。

Revision ID: 0029_draft_comparison
Revises: 0028_material_versions
"""
import sqlalchemy as sa

from alembic import op

revision = "0029_draft_comparison"
down_revision = "0028_material_versions"
branch_labels = None
depends_on = None

_TABLES = ("opening_report", "midterm_report", "final_defense")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("previous_draft_file_id", sa.BigInteger(), nullable=True,
                                       comment="首次送审前可临时对照的上一份草稿"))
        op.create_foreign_key(f"fk_{table}_previous_draft", table, "sys_file", ["previous_draft_file_id"],
                              ["id"], ondelete="SET NULL")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_constraint(f"fk_{table}_previous_draft", table, type_="foreignkey")
        op.drop_column(table, "previous_draft_file_id")
