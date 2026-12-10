-- M540 建表 DDL：由 scripts/init_db.py 执行
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS assignments (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  course      TEXT    NOT NULL,
  title       TEXT    NOT NULL,
  kind        TEXT    NOT NULL DEFAULT 'homework'
              CHECK (kind IN ('homework','exam','project')),
  due_at      TEXT    NOT NULL,
  due_date    DATE    NOT NULL,
  est_minutes INTEGER,
  user_id     TEXT    NOT NULL DEFAULT 'local',
  created_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignments_due ON assignments (user_id, due_date);
CREATE INDEX IF NOT EXISTS idx_assignments_course ON assignments (user_id, course);

CREATE TABLE IF NOT EXISTS tasks (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  title      TEXT    NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
  course     TEXT,
  due_at     TEXT,
  due_date   DATE,
  priority   TEXT    NOT NULL DEFAULT 'medium'
             CHECK (priority IN ('low','medium','high')),
  status     TEXT    NOT NULL DEFAULT 'todo'
             CHECK (status IN ('todo','doing','done')),
  source     TEXT    NOT NULL DEFAULT 'agent'
             CHECK (source IN ('agent','user','import')),
  plan_id    TEXT,
  dedup_key  TEXT    NOT NULL UNIQUE,
  user_id    TEXT    NOT NULL DEFAULT 'local',
  created_at TEXT    NOT NULL,
  updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks (user_id, status, due_date);

CREATE TABLE IF NOT EXISTS write_audit (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id        TEXT    NOT NULL,
  plan_hash      TEXT    NOT NULL,
  item_index     INTEGER NOT NULL,
  task_id        INTEGER NOT NULL REFERENCES tasks(id),
  confirm_source TEXT    NOT NULL,
  confirmed_at   TEXT    NOT NULL,
  created_at     TEXT    NOT NULL,
  UNIQUE (plan_id, item_index)
);
