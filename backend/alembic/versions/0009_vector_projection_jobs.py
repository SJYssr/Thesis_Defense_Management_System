"""Track vector projections independently of the lifetime of source documents."""

from alembic import op
import sqlalchemy as sa

revision = "0009_vector_projection_jobs"
down_revision = "0008_practice_report_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    jobs = op.create_table(
        "vector_projection_job",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("retired_ids", sa.JSON(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_vector_projection_job_document_id", jobs.name, ["document_id"])
    op.create_index("ix_vector_projection_job_due_at", jobs.name, ["due_at"])
    # Older successful writes were best effort. Reproduce their current SQL snapshot once.
    docs = sa.table("ai_document", sa.column("id"), sa.column("index_status"), sa.column("chunk_count"))
    ready = sa.and_(docs.c.index_status == "SUCCESS", docs.c.chunk_count > 0)
    empty_ids = sa.literal([], type_=sa.JSON())
    op.execute(jobs.insert().from_select(
        ["document_id", "retired_ids", "due_at"],
        sa.select(docs.c.id, empty_ids, sa.func.now()).where(ready),
    ))
    op.execute(docs.update().where(ready).values(index_status="PARTIAL"))


def downgrade() -> None:
    op.execute("UPDATE ai_document SET index_status='SUCCESS' WHERE index_status='PARTIAL'")
    op.drop_table("vector_projection_job")
