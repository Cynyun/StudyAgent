-- M543 RAG 索引 DDL：由 scripts/init_db.py 与 scripts/index_materials.py 执行
-- 说明：vec0 虚拟表依赖 sqlite-vec 扩展，不能写在这里；
--       由索引脚本在扩展加载成功后按 STUDYAGENT_EMBED_DIM 创建。
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS material_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_docs (
  doc_id     TEXT PRIMARY KEY,
  path       TEXT NOT NULL UNIQUE,
  course     TEXT,
  title      TEXT,
  md5        TEXT NOT NULL,
  mtime      TEXT NOT NULL,
  pages      INTEGER,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_chunks (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id      TEXT NOT NULL REFERENCES material_docs(doc_id) ON DELETE CASCADE,
  chunk_index INTEGER NOT NULL,
  section     TEXT NOT NULL,
  page        INTEGER,
  source_text TEXT NOT NULL,
  token_len   INTEGER NOT NULL,
  md5         TEXT NOT NULL,
  UNIQUE (doc_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON material_chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS material_fts USING fts5(
  chunk_id UNINDEXED,
  section,
  source_text,
  tokenize = 'trigram'
);
