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
        self._vec_loaded: bool | None = None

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

    def execute_many(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        self.conn.executemany(sql, [tuple(row) for row in rows])

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        cur = self.conn.execute(sql, tuple(params))
        row = cur.fetchone()
        return row[0] if row is not None else None

    # --- 初始化 -----------------------------------------------------
    def init_schema(self, schema_path: str | Path) -> None:
        # 旧库先补软删除列，再执行含 archived_at 索引的 schema，否则索引会报 no such column。
        self.ensure_column("assignments", "updated_at", "TEXT")
        self.ensure_column("assignments", "archived_at", "TEXT")
        self.ensure_column("tasks", "archived_at", "TEXT")
        sql = Path(schema_path).read_text(encoding="utf-8")
        self.conn.executescript(sql)

    def ensure_column(self, table: str, column: str, decl: str) -> bool:
        """给旧库补列（CREATE TABLE IF NOT EXISTS 不会改已有表）。

        返回 True 表示本次新增了列。表不存在时返回 False，交由建表脚本处理。
        """
        if not self.table_exists(table):
            return False
        columns = {row["name"] for row in self.query(f"PRAGMA table_info({table})")}
        if column in columns:
            return False
        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        return True

    def init_rag_schema(self, schema_path: str | Path) -> None:
        """建 RAG 表；失败时由调用方决定是否降级，不影响业务三表。"""
        sql = Path(schema_path).read_text(encoding="utf-8")
        self.conn.executescript(sql)

    def load_vec_extension(self) -> bool:
        """尝试加载 sqlite-vec；成功返回 True，缺失/被禁用返回 False。

        扩展只在当前连接有效，加载后立即关闭 enable_load_extension，
        避免后续 SQL 意外加载其他扩展。
        """
        if self._vec_loaded is not None:
            return self._vec_loaded
        try:
            import sqlite_vec  # type: ignore

            self.conn.enable_load_extension(True)
            sqlite_vec.load(self.conn)
            self.conn.enable_load_extension(False)
            self.conn.execute("SELECT vec_version()").fetchone()
            self._vec_loaded = True
        except Exception:
            self._vec_loaded = False
        return self._vec_loaded

    def execute_script(self, path: str | Path) -> None:
        """执行 .sql 脚本（建表或灌种子数据）。"""
        sql = Path(path).read_text(encoding="utf-8")
        self.conn.executescript(sql)

    def reset(self) -> None:
        """删除所有业务数据（评估/测试用），保留表结构。"""
        with self.transaction() as conn:
            conn.execute("DELETE FROM write_audit")
            conn.execute("DELETE FROM change_audit")
            conn.execute("DELETE FROM tasks")
            conn.execute("DELETE FROM assignments")
            conn.execute("DELETE FROM web_sessions")

    def table_exists(self, table: str) -> bool:
        row = self.query_one(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name = ?",
            (table,),
        )
        return row is not None

    def table_count(self, table: str) -> int:
        allowed = {
            "assignments",
            "tasks",
            "write_audit",
            "change_audit",
            "material_meta",
            "material_docs",
            "material_chunks",
            "material_fts",
            "material_chunks_vec",
        }
        if table not in allowed:
            raise ValueError(f"未知表名: {table}")
        if not self.table_exists(table):
            return 0
        try:
            return int(self.scalar(f"SELECT COUNT(*) FROM {table}") or 0)
        except sqlite3.OperationalError:
            # vec0 虚拟表需要加载 sqlite-vec 扩展才能读取；未加载时按空表处理
            return 0