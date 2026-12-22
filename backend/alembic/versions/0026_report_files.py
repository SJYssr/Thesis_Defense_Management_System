"""阶段报告及每次提交关联独立原件，保留原有表单记录。

Revision ID: 0026_report_files
Revises: 0025_template_standards
"""
import sqlalchemy as sa
from alembic import op

revision = "0026_report_files"
down_revision = "0025_template_standards"
branch_labels = None
depends_on = None

_REPORTS = ("opening_report", "midterm_report", "final_defense")


def upgrade() -> None:
    for report in _REPORTS:
        for table in (report, report + "_version"):
            op.add_column(table, sa.Column("file_id", sa.BigInteger(), nullable=True, comment="阶段报告原件"))
            op.create_foreign_key(f"fk_{table}_file_id", table, "sys_file", ["file_id"], ["id"])
            op.create_index(f"ix_{table}_file_id", table, ["file_id"])
        op.add_column(report, sa.Column("file_text", sa.Text(), nullable=True, comment="原件提取文本，供预审和版本对照"))


def downgrade() -> None:
    for report in reversed(_REPORTS):
        op.drop_column(report, "file_text")
        for table in (report + "_version", report):
            op.drop_index(f"ix_{table}_file_id", table_name=table)
            op.drop_constraint(f"fk_{table}_file_id", table, type_="foreignkey")
            op.drop_column(table, "file_id")
