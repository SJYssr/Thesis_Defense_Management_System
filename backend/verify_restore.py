"""Read-only comparison of a restored PostgreSQL database and upload directory.

Usage: python verify_restore.py --restored-db <temporary_db> \
    --source-uploads uploads --restored-uploads <temporary_dir>/uploads
"""
import argparse
import hashlib
import json
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import settings


def table_fingerprints(engine):
    inspector = inspect(engine)
    fingerprints = {}
    with engine.connect() as connection:
        for table in sorted(inspector.get_table_names()):
            columns = [column["name"] for column in inspector.get_columns(table)]
            primary_key = inspector.get_pk_constraint(table).get("constrained_columns") or columns
            quoted = engine.dialect.identifier_preparer.quote
            sql = f"SELECT * FROM {quoted(table)} ORDER BY {', '.join(quoted(column) for column in primary_key)}"
            digest = hashlib.sha256()
            count = 0
            for row in connection.execute(text(sql)).mappings():
                digest.update(json.dumps(dict(row), sort_keys=True, default=str, ensure_ascii=False).encode("utf-8"))
                digest.update(b"\n")
                count += 1
            fingerprints[table] = {"columns": columns, "rows": count, "sha256": digest.hexdigest()}
    return fingerprints


def sequence_states(engine):
    states = {}
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT schemaname, sequencename, data_type::text AS data_type, start_value,
                   min_value, max_value, increment_by, cycle, cache_size
            FROM pg_catalog.pg_sequences WHERE schemaname = current_schema()
        """)).mappings().all()
        quote = engine.dialect.identifier_preparer.quote_identifier
        for row in rows:
            schema, name = row["schemaname"], row["sequencename"]
            state = connection.exec_driver_sql(
                f"SELECT last_value, is_called FROM {quote(schema)}.{quote(name)}"
            ).mappings().one()
            states[name] = {**row, **state}
    return states


def file_fingerprints(root: Path):
    fingerprints = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        fingerprints[str(path.relative_to(root))] = digest.hexdigest()
    return fingerprints


def missing_referenced_files(engine, root: Path):
    if "sys_file" not in inspect(engine).get_table_names():
        return []
    root = root.resolve()
    with engine.connect() as connection:
        paths = connection.execute(text("SELECT storage_path FROM sys_file WHERE deleted_at IS NULL")).scalars()
        missing = []
        for stored_path in paths:
            target = (root / stored_path).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                missing.append(stored_path)
    return sorted(missing)


def main():
    parser = argparse.ArgumentParser(description="Compare a restored backup with the current development database")
    parser.add_argument("--restored-db", required=True)
    parser.add_argument("--source-uploads", type=Path, required=True)
    parser.add_argument("--restored-uploads", type=Path, required=True)
    args = parser.parse_args()

    source_url = make_url(settings.sqlalchemy_database_uri)
    if not args.restored_db.strip() or source_url.database == args.restored_db:
        parser.error("恢复数据库必须独立于源数据库")
    source_root = args.source_uploads.resolve()
    restored_root = args.restored_uploads.resolve()
    for root in (source_root, restored_root):
        if not root.is_dir():
            parser.error(f"上传目录不存在或不是目录: {root}")
    if (source_root.samefile(restored_root) or source_root.is_relative_to(restored_root)
            or restored_root.is_relative_to(source_root)):
        parser.error("源上传目录与恢复目录必须独立，不能相同或相互包含")
    source_engine = create_engine(source_url, pool_pre_ping=True)
    restored_engine = create_engine(source_url.set(database=args.restored_db), pool_pre_ping=True)
    try:
        source_tables = table_fingerprints(source_engine)
        restored_tables = table_fingerprints(restored_engine)
        source_sequences = sequence_states(source_engine)
        restored_sequences = sequence_states(restored_engine)
        missing_references = missing_referenced_files(restored_engine, restored_root)
    finally:
        source_engine.dispose()
        restored_engine.dispose()
    source_files = file_fingerprints(source_root)
    restored_files = file_fingerprints(restored_root)
    table_mismatches = [table for table in sorted(set(source_tables) | set(restored_tables))
                        if source_tables.get(table) != restored_tables.get(table)]
    file_mismatches = [path for path in sorted(set(source_files) | set(restored_files))
                       if source_files.get(path) != restored_files.get(path)]
    sequence_mismatches = [name for name in sorted(set(source_sequences) | set(restored_sequences))
                           if source_sequences.get(name) != restored_sequences.get(name)]
    result = {"tables_checked": len(source_tables), "rows_checked": sum(item["rows"] for item in source_tables.values()),
              "sequences_checked": len(source_sequences), "sequence_mismatches": sequence_mismatches,
              "files_checked": len(source_files), "table_mismatches": table_mismatches,
              "file_mismatches": file_mismatches, "missing_referenced_files": missing_references,
              "match": not (table_mismatches or sequence_mismatches or file_mismatches or missing_references)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["match"] else 1)


if __name__ == "__main__":
    main()
