-- 移除轻量预筛（场景/语音/能量/运动打分）。
-- 分数不进 ASR/OCR/选片/剪辑，放行长期按集序而非分数；维护整套状态、分数表、
-- RPC 与前端分支的成本高于其参考价值（业主 2026-12-26 裁决彻底移除）。
-- 历史 prescreened 集语义是「已轻筛但未精转」，统一退回待分析，可直接发起精转。
UPDATE episodes SET status = 'pending' WHERE status = 'prescreened';

DROP TABLE IF EXISTS episode_prescreen;

-- 预筛阈值与自动长尾开关随之退役（设置写入有 DEFAULTS 白名单，旧键不再被读取）。
DELETE FROM settings WHERE key IN (
  'analysis.prescreen_threshold',
  'analysis.prescreen_enabled'
);
