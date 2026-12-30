CREATE TABLE IF NOT EXISTS story_understandings (
  project_id   TEXT PRIMARY KEY,
  payload      TEXT NOT NULL,
  source_hash  TEXT NOT NULL,
  model        TEXT,
  created_at   INTEGER NOT NULL
);
