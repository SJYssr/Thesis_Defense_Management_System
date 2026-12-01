"""Copy a read-only MySQL snapshot into an empty, Alembic-migrated PostgreSQL database."""
import os
import sys
from contextlib import ExitStack

from sqlalchemy import Boolean, MetaData, create_engine, func, select, text, tuple_
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

BATCH_SIZE = 500


def schema_tables(connection):
    metadata = MetaData()
    metadata.reflect(bind=connection)
    if "alembic_version" not in metadata.tables:
        raise ValueError("数据库缺少 Alembic 版本表")
    version_table = metadata.tables["alembic_version"]
    revision = connection.execute(select(version_table.c.version_num)).scalar_one()
    metadata.remove(version_table)
    return revision, metadata


def copy_table(source, target, old, new):
    names = [column.name for column in new.columns]
    if set(old.c.keys()) != set(names):
        raise ValueError(f"{old.name} 源表与目标表列不一致")
    keys = list(new.primary_key.columns)
    if not keys:
        raise ValueError(f"{old.name} 缺少校验行所需的主键")
    booleans = [c.name for c in new.columns if isinstance(c.type, Boolean)]
    read = select(*(old.c[name] for name in names)).execution_options(yield_per=BATCH_SIZE)
    copied = 0
    with source.execute(read) as result:
        for batch in result.mappings().partitions(BATCH_SIZE):
            rows = [dict(row) for row in batch]
            for row in rows:
                for name in booleans:
                    if row[name] is not None:
                        if row[name] not in (0, 1):
                            raise ValueError(f"{old.name}.{name} 存在非布尔值")
                        row[name] = bool(row[name])
            target.execute(new.insert(), rows)
            expected = {tuple(row[c.name] for c in keys): row for row in rows}
            query = select(new).where(tuple_(*keys).in_(list(expected)))
            actual = {tuple(row[c.name] for c in keys): dict(row) for row in target.execute(query).mappings()}
            if expected != actual:
                raise ValueError(f"{new.name} 批次逐字段回读不一致")
            copied += len(rows)
    if target.scalar(select(func.count()).select_from(new)) != copied:
        raise ValueError(f"{new.name} 行数校验失败")
    return copied


def advance_sequence(target, table, source_next):
    key = table.autoincrement_column
    if key is None:
        return
    sequence = target.execute(text("""
        SELECT n.nspname, c.relname
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.oid = pg_get_serial_sequence(:table_name, :column_name)::regclass
    """), {"table_name": table.name, "column_name": key.name}).first()
    if sequence is None:
        raise ValueError(f"{table.name}.{key.name} 缺少自增序列")
    next_id = max((target.scalar(select(func.max(key))) or 0) + 1, source_next or 1)
    quote = target.dialect.identifier_preparer.quote
    target.exec_driver_sql(f"ALTER SEQUENCE {quote(sequence.nspname)}.{quote(sequence.relname)} RESTART WITH {int(next_id)}")


def migrate(old_url, new_url):
    if make_url(old_url).get_backend_name() != "mysql" or make_url(new_url).get_backend_name() != "postgresql":
        raise ValueError("源地址必须是 MySQL，目标地址必须是 PostgreSQL")
    with ExitStack() as stack:
        src_engine = create_engine(old_url, isolation_level="REPEATABLE READ", hide_parameters=True)
        stack.callback(src_engine.dispose)
        dst_engine = create_engine(new_url, hide_parameters=True)
        stack.callback(dst_engine.dispose)
        src = stack.enter_context(src_engine.connect())
        if not src.dialect.is_mariadb and src.dialect.server_version_info >= (8, 0):
            # MySQL 8 caches INFORMATION_SCHEMA.TABLES counters for up to a day.
            src.exec_driver_sql("SET SESSION information_schema_stats_expiry = 0")
        src.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        dst = stack.enter_context(dst_engine.begin())
        src_rev, source_meta = schema_tables(src)
        dst_rev, target_meta = schema_tables(dst)
        if src_rev != dst_rev or set(source_meta.tables) != set(target_meta.tables):
            raise ValueError("请先在空目标库执行 alembic upgrade 到源库的同一版本")
        tables = target_meta.sorted_tables
        quote = dst.dialect.identifier_preparer.quote
        dst.exec_driver_sql("LOCK TABLE " + ", ".join(quote(t.name) for t in tables) + " IN ACCESS EXCLUSIVE MODE NOWAIT")
        if any(dst.execute(select(1).select_from(t).limit(1)).first() for t in tables):
            raise ValueError("目标库已包含业务数据，导入中止")
        counters = {}
        for name, engine, next_value in src.execute(text("""
            SELECT TABLE_NAME, ENGINE, AUTO_INCREMENT
            FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()
        """)):
            if engine != "InnoDB":
                raise ValueError(f"{name} 未使用 InnoDB，无法保证一致性快照")
            counters[name] = next_value
        counts = {}
        for table in tables:
            counts[table.name] = copy_table(src, dst, source_meta.tables[table.name], table)
            advance_sequence(dst, table, counters.get(table.name))
    return counts


if __name__ == "__main__":
    try:
        rows = migrate(os.environ["SOURCE_MYSQL_URL"], os.environ["TARGET_POSTGRES_URL"])
    except (KeyError, ValueError) as exc:
        sys.exit(f"迁移中止，事务已回滚：{exc}")
    except SQLAlchemyError as exc:
        # DB errors may include failing SQL parameters, DSNs or a source row in their detail.
        sys.exit(f"迁移中止，事务已回滚（{type(exc).__name__}）。请核查两端的版本、权限和数据约束。")
    print(f"已提交并逐行核对 {len(rows)} 张表，共 {sum(rows.values())} 行。")
