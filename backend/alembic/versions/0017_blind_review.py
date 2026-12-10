"""答辩场次新增匿名盲审开关 is_blind，席位新增匿名编号 anonymous_code."""
import sqlalchemy as sa

from alembic import op

revision = "0017_blind_review"
down_revision = "0016_guidance_record"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "defense_session",
        sa.Column("is_blind", sa.Boolean(), nullable=False, server_default=sa.false(), comment="是否开启匿名交叉盲审模式"),
    )
    op.add_column(
        "defense_assignment",
        sa.Column("anonymous_code", sa.String(32), nullable=True, comment="盲审匿名编号"),
    )
    op.create_index("ix_assignment_anon_code", "defense_assignment", ["anonymous_code"])


def downgrade() -> None:
    op.drop_index("ix_assignment_anon_code", table_name="defense_assignment")
    op.drop_column("defense_assignment", "anonymous_code")
    op.drop_column("defense_session", "is_blind")
