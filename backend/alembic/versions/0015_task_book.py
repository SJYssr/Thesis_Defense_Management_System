"""新增毕业设计任务书表 task_book."""
import sqlalchemy as sa

from alembic import op

revision = "0015_task_book"
down_revision = "0014_topic_proposal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "task_book",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("cycle_id", sa.BigInteger(), sa.ForeignKey("graduation_cycle.id"), nullable=False, unique=True),
        sa.Column("student_id", sa.BigInteger(), sa.ForeignKey("student_profile.id"), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), sa.ForeignKey("teacher_profile.id"), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), sa.ForeignKey("graduation_topic.id"), nullable=False),
        sa.Column("main_tasks", sa.Text(), nullable=True, comment="主要任务与内容"),
        sa.Column("basic_requirements", sa.Text(), nullable=True, comment="基本要求与技术指标"),
        sa.Column("schedule_arrangement", sa.Text(), nullable=True, comment="进度安排"),
        sa.Column("reference_materials", sa.Text(), nullable=True, comment="主要参考资料"),
        sa.Column("status", sa.String(24), nullable=False, server_default="DRAFT", comment="DRAFT/ISSUED/ACKNOWLEDGED"),
        sa.Column("issued_at", sa.DateTime(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column("student_ack_note", sa.String(500), nullable=True, comment="学生签收备注"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_task_book_student", "task_book", ["student_id"])
    op.create_index("ix_task_book_teacher_status", "task_book", ["teacher_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_task_book_teacher_status", table_name="task_book")
    op.drop_index("ix_task_book_student", table_name="task_book")
    op.drop_table("task_book")
