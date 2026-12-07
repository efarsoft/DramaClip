# R5-3 IAA 话术库与发布包统一（2026-12-07）

> 静态话术由用户显式自选，默认无话术；不按片单付费性自动分支，不修改标题 LLM 的违禁词门禁。

## 1. 服务端

- `publish_pack.CTA_VARIANTS` 新增两档：
  - `iaa_free`：免费看全集，点主页链接一次追完
  - `paid_suspense`：结局反转已更新，点链接解锁全集
- `build_pack(..., cta_id=None)` 返回 `cta_id / cta_line / cta_options`，并把话术合并到总文案与逐平台文案。
- 新增 `narration.set_cta`：校验词表、合并写 `publish_meta`，不覆盖已有 caption/tags。
- 重生成标题保留已选 `cta_id`。
- 错误码使用未占用的 `-32307`。

## 2. 协议与前端

- `PublishMeta` 增加可选 `cta_id`。
- `PlatformPack` 增加 `cta_id / cta_line / cta_options`。
- `METHOD_NAMES` 与 narration schema 增加 `narration.set_cta`。
- 平台发布包区增加话术下拉框，保存后重拉发布包。
- `buildPublishCopy(pack)` 改为单参，两个复制面都消费服务端 `publish_pack` 快照。

## 3. 验证

- 服务端发布包/CTA/契约专项：23 passed。
- 前端发布包与详情页：24 passed。
- TypeScript、ESLint、Ruff、Mypy、差异检查：通过。
- `titles._BANNED_PHRASES` 未修改，静态话术在标题门禁之后追加。

## 4. 证据

- 服务端：`service/dramaclip/engines/narration/publish_pack.py`、`service/dramaclip/api/narration.py`
- 协议：`protocol/ts/index.ts`、`protocol/schemas/narration.json`
- 前端：`desktop/src/features/works/PlatformPackSection.tsx`、`PublishChecklistSection.tsx`、`publishCopy.ts`
- 测试：`service/tests/api/test_narration_cta.py`、`desktop/src/features/works/__tests__/publishCopy.test.ts`
