-- 音色库（0.2.8 A 线）：把 `tts.voice.<engine>` 那个字符串升级成可命名、可试听、
-- 可绑定项目、能带走的一等实体。指纹要算 sha256，SQL 做不了——回填在 Python 侧
-- （flows/voice_library.py，标志 settings.voice.migrated_v1），本迁移只建结构。
CREATE TABLE IF NOT EXISTS voice_profiles (
  id           TEXT PRIMARY KEY,
  name         TEXT NOT NULL,
  engine       TEXT NOT NULL,
  -- reference（seed.wav 为真源，永不变声）/ preset.local（随模型目录走）/
  -- preset.cloud（供应商可下线，volatile=1）/ designed（一次性造种子）/ cloud_live（本版无入口）
  kind         TEXT NOT NULL,
  payload      TEXT NOT NULL,
  -- sha256(seed.wav)；preset 为空串。不可变，进缓存键。
  fingerprint  TEXT NOT NULL DEFAULT '',
  instruct     TEXT NOT NULL DEFAULT '',
  lang         TEXT NOT NULL DEFAULT 'zh',
  derived_from TEXT,
  source       TEXT NOT NULL,
  qc           TEXT NOT NULL DEFAULT '{}',
  sample_path  TEXT NOT NULL DEFAULT '',
  volatile     INTEGER NOT NULL DEFAULT 0,
  created_at   INTEGER NOT NULL,
  archived_at  INTEGER
);

-- 列表按「没归档的、新建的在前」翻：不建这个索引，每翻一页都全表扫。
CREATE INDEX IF NOT EXISTS idx_voice_profiles_live
  ON voice_profiles(archived_at, created_at);

-- 项目绑定一个音色；空 = 走旧的三级回退（这就是天然的回退开关，不另加开关）。
ALTER TABLE projects ADD COLUMN voice_profile_id TEXT;

-- voice.list 要数「被几个项目引用」：不建索引就是每个音色一次全表扫。
CREATE INDEX IF NOT EXISTS idx_projects_voice_profile
  ON projects(voice_profile_id);
