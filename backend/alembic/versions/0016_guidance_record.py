"""新增过程指导记录/周报表 guidance_record."""
import sqlalchemy as sa

from alembic import op

revision = "0016_guidance_record"
down_revision = "0015_task_book"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guidance_record",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False),
        sa.Column("student_id", sa.BigInteger(), sa.ForeignKey("student_profile.id"), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), sa.ForeignKey("teacher_profile.id"), nullable=False),
        sa.Column("week_no", sa.Integer(), nullable=False, server_default="1", comment="第几周/序号"),
        sa.Column("guidance_date", sa.Date(), nullable=False, comment="指导或周报日期"),
        sa.Column("mode", sa.String(16), nullable=False, server_default="ONLINE", comment="ONLINE/OFFLINE/WRITTEN"),
        sa.Column("student_summary", sa.Text(), nullable=True, comment="学生本周进展与问题"),
        sa.Column("teacher_feedback", sa.Text(), nullable=True, comment="导师指导意见"),
        sa.Column("status", sa.String(24), nullable=False, server_default="PENDING_FEEDBACK", comment="PENDING_FEEDBACK/CONFIRMED"),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_guidance_cycle_date", "guidance_record", ["cycle_id", "guidance_date"])
    op.create_index("ix_guidance_student", "guidance_record", ["student_id"])
    op.create_index("ix_guidance_teacher_status", "guidance_record", ["teacher_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_guidance_teacher_status", table_name="guidance_record")
    op.drop_index("ix_guidance_student", table_name="guidance_record")
    op.drop_index("ix_guidance_cycle_date", table_name="guidance_record")
    op.drop_table("guidance_record")
