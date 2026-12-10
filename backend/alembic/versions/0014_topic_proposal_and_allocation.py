"""学生自拟题目字段: origin / proposer_student_id / proposal_comment."""
import sqlalchemy as sa

from alembic import op

revision = "0014_topic_proposal_and_allocation"
down_revision = "0013_cancelled_draft"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "graduation_topic",
        "status",
        existing_type=sa.String(16),
        type_=sa.String(24),
        existing_nullable=False,
    )
    op.add_column(
        "graduation_topic",
        sa.Column("origin", sa.String(16), nullable=False, server_default="TEACHER", comment="题目来源: TEACHER/STUDENT"),
    )
    op.add_column(
        "graduation_topic",
        sa.Column(
            "proposer_student_id",
            sa.BigInteger(),
            sa.ForeignKey("student_profile.id"),
            nullable=True,
            comment="自拟题目申报学生",
        ),
    )
    op.add_column(
        "graduation_topic",
        sa.Column("proposal_comment", sa.String(500), nullable=True, comment="自拟题目审核意见"),
    )
    op.create_index("ix_topic_proposer_student", "graduation_topic", ["proposer_student_id"])


def downgrade() -> None:
    op.drop_index("ix_topic_proposer_student", table_name="graduation_topic")
    op.drop_column("graduation_topic", "proposal_comment")
    op.drop_column("graduation_topic", "proposer_student_id")
    op.drop_column("graduation_topic", "origin")
