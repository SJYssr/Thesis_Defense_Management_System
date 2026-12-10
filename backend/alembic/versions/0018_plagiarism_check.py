"""毕业材料新增查重率登记与查重报告附件字段."""
import sqlalchemy as sa

from alembic import op

revision = "0018_plagiarism_check"
down_revision = "0017_blind_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("graduation_material", sa.Column("plagiarism_rate", sa.Float(), nullable=True, comment="查重率(%)"))
    op.add_column("graduation_material", sa.Column("plagiarism_source", sa.String(64), nullable=True, comment="查重平台"))
    op.add_column(
        "graduation_material",
        sa.Column("plagiarism_report_file_id", sa.BigInteger(), sa.ForeignKey("sys_file.id"), nullable=True, comment="查重报告附件"),
    )


def downgrade() -> None:
    op.drop_column("graduation_material", "plagiarism_report_file_id")
    op.drop_column("graduation_material", "plagiarism_source")
    op.drop_column("graduation_material", "plagiarism_rate")
