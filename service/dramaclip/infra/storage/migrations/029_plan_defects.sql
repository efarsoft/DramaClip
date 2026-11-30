-- 2026-11-29 方案缺陷快照（A1）：把规则审查未通过项随方案落库，作为质量基线。
-- 只存未通过项（passed 项没有诊断价值）；NULL=该方案生成时未跑审查（老库行/桩环境）。
ALTER TABLE narration_plans ADD COLUMN defects_json TEXT;
