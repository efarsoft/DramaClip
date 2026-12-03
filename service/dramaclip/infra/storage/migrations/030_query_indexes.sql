-- 高频只读路径的索引补齐（2026-12-03 服务端优化批）。
-- 只加索引，不改表结构：本地库是 SQLite，索引写放大远小于全表扫描带来的读延迟。
-- 1) 剧库/剧空间：export_jobs 按项目取成片，按 project_id + created_at 排序。
CREATE INDEX IF NOT EXISTS idx_export_jobs_project_created
  ON export_jobs(project_id, created_at DESC);

-- 2) 作品库：只看已完成成片，按 completed_at 倒序取前 N 条。
CREATE INDEX IF NOT EXISTS idx_export_jobs_status_completed
  ON export_jobs(status, completed_at DESC);

-- 3) 任务抽屉：按 updated_at 倒序列最近任务（jobs 表）。
CREATE INDEX IF NOT EXISTS idx_jobs_updated_at
  ON jobs(updated_at DESC);

-- 4) 发布对账：按 publish_data.video_id 反查/查重，json_extract 走表达式索引。
--    SQLite JSON1 自 3.9 起内置；Python 自带 SQLite 均满足。坏 JSON 返回 NULL，
--    索引照常收录，不改变“查不到就是查不到”的语义。
CREATE INDEX IF NOT EXISTS idx_export_jobs_video_id
  ON export_jobs(json_extract(publish_data, '$.video_id'));

-- 5) 方案列表：按项目取方案并按创建时间倒序（现有 idx_plans_batch 的第二列是
--    batch_id，不能替代 created_at 排序）。
CREATE INDEX IF NOT EXISTS idx_narration_plans_project_created
  ON narration_plans(project_id, created_at DESC);
