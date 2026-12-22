-- 角色命名建议（全篇解析的候选，不是正式映射）。
-- 与 speaker.mapping 的区别：mapping 是已生效的「集|标签 -> 名字」，会进配音/规划/
-- 档案；本表是带证据与置信度的待确认建议，用户采纳后才写 mapping。
-- 一个「项目 + 集内标签」当前只保留一条建议（重跑规则刷新 pending）；
-- adopted/dismissed 是用户决定，重跑不得覆盖。
CREATE TABLE IF NOT EXISTS speaker_name_suggestions (
  project_id     TEXT NOT NULL,
  episode_id     TEXT NOT NULL,
  episode_number INTEGER NOT NULL,
  speaker_key    TEXT NOT NULL,          -- 「集号|标签」，与 speaker.mapping 键同口径
  label          TEXT NOT NULL,
  name           TEXT NOT NULL,
  confidence     TEXT NOT NULL,          -- high | medium
  score          INTEGER NOT NULL DEFAULT 0,
  self_reports   INTEGER NOT NULL DEFAULT 0,
  vocative_replies INTEGER NOT NULL DEFAULT 0,
  evidence       TEXT NOT NULL DEFAULT '[]', -- 原句证据 JSON
  source         TEXT NOT NULL DEFAULT 'rule', -- rule | llm
  status         TEXT NOT NULL DEFAULT 'pending', -- pending | adopted | dismissed
  created_at     INTEGER NOT NULL,
  updated_at     INTEGER NOT NULL,
  PRIMARY KEY (project_id, speaker_key)
);

CREATE INDEX IF NOT EXISTS idx_speaker_name_suggestions_status
  ON speaker_name_suggestions(project_id, status, episode_number);
