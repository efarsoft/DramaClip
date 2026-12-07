# R5-6 生产链无人值守接口（2026-12-07）

## 1. 接口补齐

既有 `produce_chain` 保持 R2-5 契约：只等待分析与规划终态，不自动出片。
本项新增两个 Agent HTTP 端点，均复用统一 JSON-RPC dispatcher：

- `POST /tools/list_plans`：透传 `narration.list_plans`，保留数组结果形状；
  支持 `project_id` 与可选 `batch_id`。
- `POST /tools/export_submit`：透传 `export.submit` 的 `plan_ids`，
  复用方案校验、去重、拒绝原因与执行池。

完整无人值守序列：

```text
produce_chain → list_plans → export_submit → job_status/export_status
```

## 2. 边界

- 不另造业务语义：分析、规划、出片仍由原 RPC 方法执行。
- 白名单不开放 `settings.update`、`system.shutdown` 等全局状态方法。
- 独立 CLI 无生产运行时，生产链端点继续如实返回 501。
- 网关不上传或复制源视频；只读取当前项目已导入素材与本地数据目录。
- 云端 ASR/LLM/TTS 是否外发取决于用户配置。
- 提交出片不等于渲染成功；AIGC、配音、磁盘、媒体缺失等均以 job/export 终态为准。

## 3. 验证

- Agent 生命周期、HTTP 边界、生产链、独立 CLI 专项：37 passed。
- Ruff、Mypy、skill 导出检查、`git diff --check`：通过。
- 回归覆盖数组透传、`plan_ids` 原样传递、参数缺失、独立 CLI 501、
  白名单、dispatcher 忙/超时映射。
