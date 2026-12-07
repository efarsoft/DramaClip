# R5-2 VL `hook_strategy` 三态契约（2026-12-07）

> 本项只增加 VL 帧级策略标签与标题消费后缀，不上新模型、不实现钩子帧选择器、不提前造未使用的 UI。

## 1. 实现范围

- `engines/vision/runtime.py`
  - VL prompt 的逐帧 JSON 示例新增 `hook_strategy`。
  - 三态词表：`视觉悖论` / `身份快照` / `无`。
  - `parse_descriptions()` 始终输出 `hook_strategy`；缺字段或词表外值统一归一为 `无`。
  - 新增 `hook_label(frame)`：两策略返回 `（策略名）`，其余返回空串。
- `api/narration.py::generate_titles`
  - `visual_hooks` 行在画面描述后追加 `hook_label(frame)`。
  - 旧帧缺字段不会报错，也不会出现 `（无）` 后缀。
- 测试
  - 新建 `tests/engines/vision/test_hook_strategy.py`。
  - 新建 `tests/api/test_narration_hook_strategy.py`。
  - 同步 `tests/engines/vision/test_runtime.py` 的完整帧形状断言。

## 2. 三态语义

| 值 | 含义 |
|---|---|
| `视觉悖论` | 画面元素与常识/身份强烈反差，如盛装配狼狈、豪车配工装 |
| `身份快照` | 一眼读懂人物身份与处境的关系构图 |
| `无` | 不构成开场钩子；也是旧数据缺字段/非法值的兼容缺省 |

## 3. 兼容与验证

- vision/API 定向回归：**40 passed**。
- API 全量回归：**741 passed**。
- Ruff、Mypy：通过。
- 文档真值：**8 passed**；完整文档引用门禁被并行新增文档 `docs/2026-12-07-成片质量与使用体验评审.md:114` 的 `docs/07` 误引用阻挡。
- 真实旧帧兼容 smoke：备份库 `data/backups/backup-before-cleanup-1020.db` 中 **20 集、320 帧**均为旧格式，`hook_label` 全部返回空，没有误加后缀。
- 真实 VL 推理 smoke：**未执行**。本机 `vision.model=qwen3-vl-4b` 的 GGUF 与 mmproj 存在，但默认路径没有 `llama-server.exe`，无法启动真实推理；不把 parser 测试冒充真实模型验证。

## 4. 边界

- 本项不改变分析 RPC schema：`hook_strategy` 存在 `episode_analysis.visual_track` 的内部帧 JSON 中，不是新的 RPC 字段。
- 旧分析记录不需要强制重分析；缺字段按 `无` 兼容。
- 钩子帧选择器仍属于后续 v0.2.4 主线，本项只预留可消费字段。

## 5. 证据路径

- 代码：`service/dramaclip/engines/vision/runtime.py`、`service/dramaclip/api/narration.py`
- 测试：`service/tests/engines/vision/test_hook_strategy.py`、`service/tests/api/test_narration_hook_strategy.py`
- 路线图：`docs/superpowers/plans/2026-11-29-remediation-priority-roadmap.md`
