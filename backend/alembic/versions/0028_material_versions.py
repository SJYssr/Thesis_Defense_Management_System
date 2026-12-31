"""保留毕业材料已送审的文档关联，便于换件后核对两版全文。

Revision ID: 0028_material_versions
Revises: 0027_task_and_weekly
"""
import sqlalchemy as sa

from alembic import op

revision = "0028_material_versions"
down_revision = "0027_task_and_weekly"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('graduation_material_version',
        sa.Column('material_id', sa.BigInteger(), nullable=False),
        sa.Column('file_id', sa.BigInteger(), nullable=False),
        sa.Column('material_type', sa.String(length=32), nullable=False),
        sa.Column('submitted_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['file_id'], ['sys_file.id'], ),
        sa.ForeignKeyConstraint(['material_id'], ['graduation_material.id'], ),
        sa.PrimaryKeyConstraint('material_id', 'file_id')
    )
    op.create_index(op.f('ix_graduation_material_version_file_id'), 'graduation_material_version', ['file_id'], unique=False)
    # 仅补录现存且能确认学生本人送审的文档。换件中的草稿必须早于上一次送审。
    # 固化该版本已有的可读文档种类，后续上传策略调整不应改变历史迁移结果。
    op.execute("""
        INSERT INTO graduation_material_version (material_id, file_id, material_type, submitted_at)
        SELECT DISTINCT m.id, f.id, mf.material_type, m.submitted_at
        FROM graduation_material AS m
        JOIN graduation_material_file AS mf ON mf.material_id = m.id
        JOIN student_profile AS s ON s.id = m.student_id
        JOIN sys_file AS f ON f.id = mf.file_id AND f.uploader_id = s.user_id
        WHERE m.submitted_at IS NOT NULL AND f.deleted_at IS NULL
          AND (m.status IN ('SUBMITTED', 'APPROVED')
               OR (f.created_at < m.submitted_at AND mf.created_at < m.submitted_at))
          AND f.extension IN ('doc', 'docx', 'md', 'pdf', 'pptx', 'txt', 'xlsx')
        ON CONFLICT (material_id, file_id) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_index(op.f('ix_graduation_material_version_file_id'), table_name='graduation_material_version')
    op.drop_table('graduation_material_version')
