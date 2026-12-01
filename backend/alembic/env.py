"""Alembic 迁移环境.

- 连接串: 优先 ALEMBIC_DATABASE_URL(便于在临时库上验证可逆性), 否则取 settings.database_url;
- target_metadata: Base.metadata(需先导入 app.models.all 注册全部 52 张表);
- compare_type=True: 字段类型变更也能被 autogenerate 捕获.
"""
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool

from alembic import context

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models import all as _all_models  # noqa: F401,E402  确保所有模型已注册

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 迁移时连接串以 settings 为准(或 ALEMBIC_DATABASE_URL 覆盖)
config.set_main_option("sqlalchemy.url", (os.getenv("ALEMBIC_DATABASE_URL") or settings.database_url).replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """离线模式: 只生成 SQL, 不连接数据库."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
