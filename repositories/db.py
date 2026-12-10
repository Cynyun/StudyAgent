"""M510 SQLite 连接、事务与行转换。

依赖方向：仅依赖标准库；不 import services / tools，避免环。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence


class Database:
    """单文件 SQLite 访问对象（单进程、单用户）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.path), check_same_thread=False, isolation_level=None
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._conn = conn
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except Exception:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    # --- 便捷查询 ---------------------------------------------------
    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        cur = self.conn.execute(sql, tuple(params))
        return [dict(row) for row in cur.fetchall()]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        cur = self.conn.execute(sql, tuple(params))
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        cur = self.conn.execute(sql, tuple(params))
        return int(cur.lastrowid or 0)

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = self.conn.execute(sql, tuple(params))
        row = cur.fetchone()
        return row[0] if row is not None else None

    # --- 初始化 -----------------------------------------------------
    def init_schema(self, schema_path: str | Path) -> None:
        sql = Path(schema_path).read_text(encoding="utf-8")
        self.conn.executescript(sql)

    def execute_script(self, path: str | Path) -> None:
        """执行 .sql 脚本（建表或灌种子数据）。"""
        sql = Path(path).read_text(encoding="utf-8")
        self.conn.executescript(sql)

    def reset(self) -> None:
        """删除所有业务数据（评估/测试用），保留表结构。"""
        with self.transaction() as conn:
            conn.execute("DELETE FROM write_audit")
            conn.execute("DELETE FROM tasks")
            conn.execute("DELETE FROM assignments")

    def table_count(self, table: str) -> int:
        if table not in {"assignments", "tasks", "write_audit"}:
            raise ValueError(f"未知表名: {table}")
        return int(self.scalar(f"SELECT COUNT(*) FROM {table}") or 0)
