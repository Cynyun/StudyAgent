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
  created_at  TEXT    NOT NULL,
  updated_at  TEXT,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_assignments_due ON assignments (user_id, due_date);
CREATE INDEX IF NOT EXISTS idx_assignments_course ON assignments (user_id, course);
CREATE INDEX IF NOT EXISTS idx_assignments_archived ON assignments (user_id, archived_at);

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
  updated_at TEXT    NOT NULL,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks (user_id, status, due_date);
CREATE INDEX IF NOT EXISTS idx_tasks_archived ON tasks (user_id, archived_at);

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

-- 统一变更审计：任务/作业的创建、更新、删除（write_audit 只保留任务创建的旧口径）
CREATE TABLE IF NOT EXISTS change_audit (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  change_id      TEXT    NOT NULL,
  entity_type    TEXT    NOT NULL CHECK (entity_type IN ('task','assignment')),
  entity_id      INTEGER NOT NULL,
  action         TEXT    NOT NULL CHECK (action IN ('create','update','delete')),
  before_json    TEXT,
  after_json     TEXT,
  confirm_source TEXT    NOT NULL,
  confirmed_at   TEXT    NOT NULL,
  created_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_change_audit_entity ON change_audit (entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_change_audit_time ON change_audit (created_at DESC);

-- Web 历史（只读展示用；不参与业务写入，不清空 tasks）
CREATE TABLE IF NOT EXISTS web_sessions (
  session_id     TEXT    PRIMARY KEY,
  title          TEXT    NOT NULL,
  preview        TEXT,
  created_at     TEXT    NOT NULL,
  last_active    TEXT    NOT NULL,
  message_count  INTEGER NOT NULL DEFAULT 0,
  created_tasks  INTEGER NOT NULL DEFAULT 0,
  transcript_json TEXT   NOT NULL,
  updated_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_sessions_active ON web_sessions (last_active DESC);
