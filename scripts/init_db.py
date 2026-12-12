"""M810 数据库初始化：建表 + 灌入样例数据。

用法：python scripts/init_db.py [--db PATH] [--force]
--force 会先清空三张表再灌种子数据。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from repositories.db import Database  # noqa: E402


def init_db(
    db_path: Path,
    schema_path: Path,
    seed_path: Path,
    force: bool = False,
    rag_schema_path: Path | None = None,
) -> Database:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(db_path)
    db.init_schema(schema_path)
    db.ensure_column("assignments", "updated_at", "TEXT")
    db.ensure_column("assignments", "archived_at", "TEXT")
    db.ensure_column("tasks", "archived_at", "TEXT")
    if rag_schema_path is not None:
        db.init_rag_schema(rag_schema_path)
    if force:
        db.reset()
    if db.table_count("assignments") == 0:
        db.execute_script(seed_path)
    return db


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="初始化 StudyAgent 数据库")
    parser.add_argument("--db", default=None, help="数据库路径，默认 data/study.db")
    parser.add_argument("--force", action="store_true", help="清空后重新灌入种子数据")
    args = parser.parse_args(argv)

    config = load_config()
    db_path = Path(args.db) if args.db else config.db_path
    db = init_db(
        db_path, config.schema_path, config.seed_path,
        force=args.force, rag_schema_path=config.rag_schema_path,
    )
    print(f"数据库就绪：{db_path}")
    for table in ("assignments", "tasks", "write_audit", "change_audit", "material_docs", "material_chunks"):
        print(f"  {table}: {db.table_count(table)} 行")
    print("资料索引：python -m scripts.index_materials")

    db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())