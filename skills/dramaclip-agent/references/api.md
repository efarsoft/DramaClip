# Agent 网关 API 参考

基址：`http://127.0.0.1:8340`（`--port` 可换）。除 `/health` 外全部要求
`Authorization: Bearer <AGENT_TOKEN>`。所有请求/响应均为 UTF-8 JSON。
MCP 客户端无需手写 HTTP：`service/tools/mcp_server.py` 把下表工具逐行映射为
`dramaclip_*` 工具（`dramaclip_produce_chain` 等），请求体与 HTTP 端点一致。

错误码：401 鉴权失败；404 未知端点；413 请求体超限（2MB）；422 业务校验失败（`error`
带人读原因）；503 LLM 未配置/不可达或网关并发已满；504 RPC 分发超时；
501 端点形态与网关形态不匹配（生产链端点仅桌面内建网关可用，独立 CLI 起则 501 如实报）。

## GET /health

无需 token。`{"ok": true, "service": "dramaclip-agent"}`

## POST /tools/audit_script

审查解说剧本。审计器规则：空钩、剧透、跨集因果、集号缺失、编造锚点、元叙述、
数字写法、人称切换等（hard=一票否决，soft=需人工复核）。不需要 LLM。

请求体：
```json
{
  "script": {
    "hook": "开场钩子",
    "segments": [{"episode": 1, "start": 0.0, "end": 12.5, "text": "该片段解说文案"}],
    "cta": "结尾引导语"
  },
  "transcript": [{"episode": 1, "start": 0.0, "end": 12.5, "speaker": "角色A", "text": "台词"}]
}
```
`transcript` 也可省略或为 `null`（跳过编造类检查，其余照查）。

响应：`{"target": "script", "passed": bool, "findings": [{rule_id, layer, severity,
passed, message, location, prompt_quote, needs_human}], "meta": {}}`

## POST /tools/audit_copy

审查逐槽文案。不需要 LLM。请求体：
```json
{
  "lines": [{"id": "s1", "text": "该槽位文案"}],
  "slots": [{"id": "s1", "task": "要做的事", "start": 0.0, "end": 12.5, "lines": "区间内台词"}],
  "mode": "dialogue_narration"
}
```

`mode` 使用八个基础模式 id 之一：`raw_clip`、`intro_narration`、`cross_narration`、
`dialogue_narration`、`full_narration`、`long_story`、`dual_host_chat`、`inner_monologue`。
该轻量审查不解析模板卡覆盖；不确定时可省略。当前规则不再设置整行字数硬上限，只检查
收尾句长度、CTA 是否独立成句、数字读法、槽位覆盖和元叙述等。

响应：同 audit_script（`target: "copy"`）。常用 rule_id：
`COPY_COVER_ALL_IDS`（槽位全覆盖）、`COPY_SENTENCE_LENGTH`（收尾句过长）、
`COPY_CTA_NOT_STANDALONE`（导看动作没有独立成句）、`COPY_NUMERALS_RESIDUE`（数字未中文化）。

## POST /tools/draft_titles

六类句式候选标题 ×8 + 发布文案 + 话题标签（一次 LLM 往返产出三样）。
需要 `llm.*` 配置（见 SKILL.md「配置 LLM」），否则 503。

请求体：
```json
{"narration_texts": ["解说文案第一段", "第二段"], "timeout_s": 120}
```

响应：
```json
{
  "titles": [{"text": "标题", "selected": true}, {"text": "…", "selected": false}],
  "caption": "发布文案（1~2 句钩子短句）",
  "tags": ["题材情绪标签", "高流量行为标签"]
}
```

第一 selected 标题即封面字层用的那条。

## POST /tools/retell_check

闭卷复述测试：让无上下文 LLM 模拟「只听一遍」复述主线，检查可懂度与感受流卡点。
软质检，不阻塞出片；需要 `llm.*` 配置。

请求体：`{"text": "要质检的解说稿纯文本"}`（必须非空）

响应（关键字段）：
```json
{
  "retell": "复述全文",
  "answers": {"protagonist": "…", "goal": "…", "transfer": "…", "unresolved": "…"},
  "confusions": [{"quote": "旁白内卡点原句", "issue": "unclear", "note": "…"}],
  "ungrounded": [],
  "passed": true,
  "reasons": [],
  "goal_gap": "",
  "suspense_gap": "",
  "flat": [],
  "spoiler": ""
}
```
只有能在旁白原文找到的卡点才计入阈值；`passed` 为代码 verdict。

## 生产链端点（无人值守；仅桌面内建网关可用）

以下端点复用服务内 RPC `Router`（与桌面端同一份库函数，契约零漂移）。独立 CLI
（`tools/agent_server.py`）没有生产运行时（无 `AppContext`/job_store），调用会
返回 **501**，响应形如
`{"error": "独立 CLI 不承载生产运行时", "reason": "not_implemented_in_this_gateway"}`——
如实不可用，不静默假绿。

白名单方法（`_PRODUCTION_CHAIN_METHODS`）限制网关只透传读/提交面，不代理
`settings.update`/`system.shutdown` 等改全局状态的端点。

素材与数据边界：网关不上传、不复制、不接管源视频；分析/规划/出片只读取当前项目已导入
的集与本地数据目录。云端 ASR/LLM/TTS 是否外发取决于用户已配置的引擎。出片前会做音色
能力预检：模型固定音色不支持克隆，参考音色需可克隆模型；预检不过会在提交前拒绝。
出片可能因 AIGC 信息、配音参考、磁盘或媒体文件缺失而拒绝/失败，必须以 job/export 终态为准。

### POST /tools/list_projects

列出本机项目，供外部 Agent 在不知道 `project_id` 时发现目标剧。请求体必须为空对象
`{}`，响应原样保留 `project.list` 的数组形状：

```json
[{"id": "p1", "name": "示例剧", "source_path": "D:\\Media\\示例剧"}]
```

### POST /tools/get_project

读取单个项目的设置与已登记剧集；只读，不扫描目录、不启动分析。请求体：

```json
{"project_id": "p1"}
```

响应为 `{"project": {...}, "episodes": [...]}`；项目不存在时返回 422 与 RPC 错误码。

### POST /tools/list_modes

读取当前可用的内置模式、模板卡、用户模板与模式覆盖。请求体为空对象 `{}`，响应即
`modes.meta.list` 的对象形状：

```json
{
  "modes": [{"mode": "raw_clip", "label": "纯原片剪辑", "needs": []}],
  "builtin_templates": [{"id": "t_a0000001", "base": "dialogue_narration", "label": "单冲突高密版"}],
  "templates": []
}
```

`produce_chain.modes` 可传基础模式 id，也可传这里返回的模板卡 id；已归档模板不会作为
新方案候选。该端点只读，不开放模式设置写入。

### POST /tools/list_analysis_episodes

读取项目各集的分析状态与计数摘要。请求体：

```json
{"project_id": "p1"}
```

响应为 `{"episodes": [...]}`，每集包含 `episode_id`、`episode_number`、`status`、
`asr_segment_count`、`scene_count`、`highlight_count`，可能附带 `genre`、`clipping`、
`peak_dbfs`。该端点只做列表摘要，不返回完整 ASR、高光、冲突分或画面轨；需要逐句证据时
再调用 `/tools/get_analysis_episode`。

### POST /tools/get_analysis_episode

读取单集分析详情。请求体：

```json
{"episode_id": "ep1"}
```

响应为 `analysis.episode_detail` 的对象形状，包含 `asr_segments`、`highlights`、
`conflict_scores`、`visual_track` 与 `characters`。单集数据仍可能较长，应按具体集查询，
不要为了浏览列表循环拉取全部剧集详情。

### POST /tools/get_story_understanding

读取项目已生成的故事理解证据层。请求体：

```json
{"project_id": "p1"}
```

响应为：

```json
{
  "present": true,
  "stale": false,
  "model": "evidence-v1",
  "created_at": 1767000000000,
  "payload": {"schema": "story-understanding-v1", "llm_used": false}
}
```

未生成时 `present=false`；`stale=true` 表示分析快照或人物映射已变化。该端点只读，不会调用
`analysis.rebuild_story_understanding`，也不会导出 Markdown/JSON 文件。

### POST /tools/produce_chain

生产链一条龙：`analysis.start` → 等待分析终态 → `narration.plan_variants` → 等待规划终态。
`auto_export` 默认 `false`，此时只到方案为止；显式开启才自动调用批量导出（最多 3 条）。

请求体：
```json
{
  "project_id": "p1",
  "modes": ["full_narration", "dialogue_narration"],
  "k": 3,
  "auto_export": false,
  "max_exports": 3,
  "analysis_timeout_s": 3600,
  "plan_timeout_s": 3600
}
```
- `auto_export=true` 时必须显式给 `max_exports`（整数 1..3）；缺省/越界按 422 拒绝
- `analysis_timeout_s` / `plan_timeout_s` 缺省 3600 秒，最小 5
- 本请求是长连接阻塞轮询，客户端 HTTP 超时需覆盖两个阶段（MCP 桥接默认 7200 秒）

`auto_export=false` 响应：
```json
{
  "ok": true,
  "project_id": "p1",
  "analysis_job_id": "j_...",
  "analysis_stage": "started",
  "plan_job_id": "j_...",
  "batch_id": "j_plan",
  "plan_status": "completed",
  "modes": ["full_narration", "dialogue_narration"],
  "k": 3,
  "export_submitted": false,
  "hint": "分析与规划均已到终态；本端点未执行 export.submit。需要成片时，先用 narration.list_plans 取 plan_id，再单独调用 export.submit。"
}
```

`auto_export=true` 响应在以上字段基础上增加：
```json
{
  "export_submitted": true,
  "summary": {
    "accepted": 2, "submitted": 1, "deduped": 1, "skipped": 0,
    "rejected": 0, "failed_transient": 0, "failed_fatal": 0
  },
  "exports": [{"plan_id": "p1", "export_id": "e1", "job_id": "j_export"}],
  "skipped": [],
  "rejected": [],
  "failures": [],
  "stop_reason": null
}
```
规划 job 部分失败但已有方案落库时按部分成功导出，并附 `plan_warning`；只有零方案且错误
属不可恢复类型时才整体报错（HTTP 非 2xx）。`ok` 取决于规划终态、致命失败数与停止原因。

### POST /tools/list_plans

取项目方案列表，供无人值守脚本选择 `plan_id`。请求体
`{"project_id": "p1", "batch_id": "b1"}`（`batch_id` 可省略），响应原样保留
`narration.list_plans` 的 JSON 数组形状，不包第二层对象。

### POST /tools/get_plan

读取单条方案详情、文案槽位、门禁标注与成本账。请求体 `{"plan_id": "plan_1"}`，
响应为 `{"plan": {...}, "cost": {"copy_llm_calls": 1, "tts_calls": 12}}`。

### POST /tools/publish_pack

读取方案的发布物料：候选标题、简介、标签、CTA 与发布前自查清单。请求体
`{"plan_id": "plan_1"}`，响应字段与桌面端发布物料页一致；该端点只读，不会改写标题或
发布状态。

### POST /tools/list_exports

列出项目的导出记录与自检结果。请求体 `{"project_id": "p1"}`，响应原样保留
`export.list` 的 JSON 数组形状。需要单条完整记录时使用 `/tools/export_status`。

### POST /tools/export_submit

按 `plan_id` 提交出片，复用 `export.submit` 的方案校验、去重、拒绝原因与执行池。
请求体：`{"plan_ids": ["plan_1", "plan_2"]}`

响应：`{"exports": [{"plan_id": "...", "export_id": "...", "job_id": "..."}],
"rejected": [{"plan_id": "...", "reason": "..."}]}`。
提交后使用 `/tools/job_status` 或 `/tools/export_status` 轮询；端点不承诺渲染成功，
终态与自检以 job/export 记录为准。

### POST /tools/list_jobs

列出最近的后台任务。请求体可省略，也可传：

```json
{"limit": 50, "active_only": false}
```

`limit` 为 1..200 的整数，服务端默认 50；`active_only=true` 时只返回未进入终态的任务。
响应为 `{"jobs": [...], "server_time_ms": 1767000000000}`。该端点只开放查询，不提供
`jobs.cancel`、清理历史或重试操作。

### POST /tools/job_status

查某条 job（分析/规划/出片）状态与进度。请求体 `{"job_id": "j_..."}`，
响应即 `jobs.get` 结果（`{"job": {...}}`）；终态为 completed / failed / cancelled。

### POST /tools/export_status

查某条出片记录终态与自检。请求体 `{"export_id": "e_..."}`，响应即 `export.get` 的
单条导出记录（`selfcheck` 贴图等 JSON 列已还原为对象）。完成渲染不等于可交：按
`dramaclip-produce` 的自检判据读取 `selfcheck` 五项硬判（duration / narration /
silence / freeze / loudness）加安全区劝告（safe_zone，只提示、不影响交付结论），不得跳过。