-- 2026-12-07 业主裁决：字幕金句流（subtitle_flow）完全下线。
-- 它的全部差异化只是「把字幕换成一句金句」——该能力归字幕预设（karaoke-pop 等
-- climax 档）承载，撑不起一个独立模式。它与纯原片剪辑并列只会让用户以为
-- 「要不要加字」是两个产品选择。
-- 编排器 modes_w9、PlanMode 枚举值、自检期望、前端入口一并删除；本迁移把存量
-- 方案行删掉——留着只会是一张无法再生成、消费分支也已删除的死方案卡。
-- 历史推荐缓存（projects.settings 的 mode_recommendation）不在此删：
-- mode_recommend 读时净化并回写。
DELETE FROM narration_plans WHERE narration_mode = 'subtitle_flow';
