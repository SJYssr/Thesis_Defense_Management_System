"""Keep login names and profile identifiers case-insensitive after moving to PostgreSQL.

Revision ID: 0011_identity_case
Revises: 0010_document_index_retry
Create Date: 2026-12-01 11:12:43.677799

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = '0011_identity_case'
down_revision: str | Sequence[str] | None = '0010_document_index_retry'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index('uq_student_profile_student_no_lower', 'student_profile', [sa.literal_column('lower(student_no)')], unique=True)
    op.create_index('uq_sys_user_username_lower', 'sys_user', [sa.literal_column('lower(username)')], unique=True)
    op.create_index('uq_teacher_profile_teacher_no_lower', 'teacher_profile', [sa.literal_column('lower(teacher_no)')], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_teacher_profile_teacher_no_lower', table_name='teacher_profile')
    op.drop_index('uq_sys_user_username_lower', table_name='sys_user')
    op.drop_index('uq_student_profile_student_no_lower', table_name='student_profile')
