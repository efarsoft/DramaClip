-- 有效增量自检报告（JSON）：NULL = 未检测（旧方案/关闭档位），不读时补算。
ALTER TABLE narration_plans ADD COLUMN increment_json TEXT;
