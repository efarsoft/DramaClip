# 方案草稿预览 + 槽位批注：落地设计（2026-11-30）

> 状态：**搁置**。2026-12-01 评估：当前主线首轮 6/6、零重写，瓶颈不在“缺审片入口”；草稿预览无配音，本身也判断不了最终质量。此设计留作形态参考，不落代码。

目标：在**不换渲染栈、不做真声预览**的前提下，让用户在导出前看到“这条方案剪出来是什么节奏”，并能把意见落到具体槽位/时间点，回写成新版本。

结论：预览复用 `encoder.export_plan`，把旁白段临时降级为原声、分辨率降到 540p、跳过 TTS 与成片质检；批注单独建表，槽位 id 为主键、时间点为辅；回写只改被点名槽，不整稿重写。

## 1. 草稿预览

### 1.1 为什么不是“真声预览”

真声预览要先跑 TTS，成本和最终导出接近；而且 TTS 缓存、音色克隆、时长回填会把“看节奏”变成“再出一次片”。草稿预览的职责是**看画面切点、段序、槽位密度**，不是验配音。因此：

- 旁白段 `audio` 临时改成 `original`，保留原片同期声，能听出剪辑节奏；
- 不跑 TTS、不烧字幕、不烧 AI 标注、不做成片自检；
- 540p / libx264，段缓存独立目录，不污染正式导出的 1080p 缓存。

真正的“带配音预览”仍走正式导出；草稿只解决“值不值得导”。

### 1.2 后端入口

新增 `dramaclip/flows/plan_preview.py`，只做三件事：

```python
def preview_plan(context, plan_row, plan_data) -> Path:
    """同一份 timeline 的低清画面草稿；缓存命中直接返回。"""
```

实现步骤：

1. `episode_paths`：`episodes_repo.list_by_project`，与导出同源。
2. 克隆方案：`plan_data.model_copy(deep=True)`，逐段 `segment.audio = "original"`，`subtitle_text = None`。不改 `timeline.start/end`、`transition`、`narration_id`。
3. 画布：取首集源画幅，按宽 540 等比算高，偶数化；调 `encoder.resolve_canvas` 保证不低于 480。
4. 工作目录：`context.work_dir / "preview" / plan_id`；产物：`context.data_dir / "outputs" / project_id / "preview" / f"{plan_id[:8]}_{digest[:8]}.mp4"`。
5. 调 `encoder.export_plan(...)`：
   - `tts_audio_by_segment={}`
   - `parallel=2`
   - `video_codec="libx264"`
   - `jitter_enabled=config.get_bool(settings, "export.dedup_jitter")`（与正式导出一致，切点才对得上）
   - `dialogue_zones` / `subtitle_bands` 按需传入（只影响抖动保护区，不烧字幕）
   - `burn_ai_label=False`、`burn_drama_name=None`
6. 写 `preview.meta.json`：`{digest, path, generated_at, width, height, plan_hash}`。

缓存键 `digest` 必须包含：

- `plan_data` 的稳定 JSON（`sort_keys=True`，排除 `audio_path/duration/compute/defects`）；
- 每个源集的 `path + size + mtime`；
- 预览宽高、`dedup_jitter` 开关、`ffmpeg` 版本。

任一变化重渲；`preview.meta.json` 的 `digest` 不一致即视为未命中。

### 1.3 API 与任务

新增 `narration.preview_plan`，异步任务（和导出共用 `job_store/notifier`）：

```json
// request
{"plan_id": "..."}
// response
{"job_id": "...", "cached": true, "path": "/abs/preview.mp4"}
```

- 缓存命中：同步返回 `cached=true` 与路径，不建 job。
- 未命中：建 `preview` job，返回 `job_id`；完成后 `narration.get_preview(plan_id)` 返回 `{path, digest, generated_at}`。
- 失败：job 失败原因原样回传；不写半成品，`.part` 不暴露。
- 预览文件不进 `exports` 表、不出现在出片记录；它是方案的附属产物。

### 1.4 前端入口

- `PlanCard` 底部加“看画面草稿”，仅 `status=ready` 且已分析时可用；点击后调 `preview_plan`。
- 新增 `DraftPreviewModal`，复用 `mediaUrl(path)` 与原生 `<video controls>`；标题注明“画面草稿（无配音）”。
- 播放器下方并排槽位列表：`序号 / 角色 / 时间窗 / 文案`；点某槽 `currentTime = 该槽累计起点`。
- 不显示安全区遮罩（草稿不验字幕落位）；后续要验再加。

## 2. 槽位/时间点批注

### 2.1 数据表

迁移 `030_plan_versions_and_annotations.sql`：

```sql
ALTER TABLE narration_plans ADD COLUMN parent_plan_id TEXT;
ALTER TABLE narration_plans ADD COLUMN change_note TEXT;

CREATE TABLE plan_annotations (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  slot_id TEXT,              -- 主定位：narration_texts.id；空=整条方案级
  at_s REAL,                 -- 辅定位：草稿播放器内的秒；不参与渲染
  note TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',  -- open / resolved
  created_at INTEGER NOT NULL,
  resolved_at INTEGER
);
CREATE INDEX idx_plan_annotations_plan ON plan_annotations(plan_id, status);
```

`parent_plan_id` / `change_note` 只为修订链服务，不强制旧行回填；`plans_repo.create` 增两个可选参数，`_row_to_dict` 原样带出。

`slot_id` 是权威定位；`at_s` 只用于“在这句的 1.2 秒处”这种细粒度，换版本后允许失效。批注不写进 `plan_data`，避免文案 JSON 被 UI 状态污染。

### 2.2 API

```text
narration.add_annotation   {plan_id, slot_id?, at_s?, note} -> annotation
narration.list_annotations {plan_id} -> [annotation]
narration.set_annotation   {annotation_id, status} -> annotation
narration.revise_plan      {plan_id, annotation_ids?} -> {job_id}
```

约束：

- `note` 非空、≤500 字；`slot_id` 必须存在于该方案，否则报 `-32306`；
- `at_s` 可为空；给了就钳到该槽时间窗内；
- `revise_plan` 不传 `annotation_ids` 时取该方案全部 `open` 批注；没有可执行批注直接拒绝，不空跑。

### 2.3 回写成新版本

新增 `flows/plan_revision.py`：

1. 读方案行与 `PlanData`；读 open 批注，按 `slot_id` 分组；无槽位的批注按 `at_s` 映射到累计时间窗最近的槽。
2. 用方案现有字段重建 `AngleBrief`：`name=plan_row["angle"]`、`reason=plan_row["angle_reason"]`、`arc=plan.arc`、`spine=plan.spine`、`episode_numbers` 从 `episode_ids` 反查集号；再包成 `_Variant(angle_block=angles.prompt_block(brief, mode=plan.mode), spine=plan.spine, ...)`。
3. `_casting_for(context, episodes, variant)` 拿 `material`。
4. 调 `copywriter.write_plan_copy(plan, material, settings, mode_label=..., angle_block=..., rewrite_notes=合并后的批注, target_ids=target_ids)`。现有 `partial=True` 只输出目标槽，未点名槽原样保留。
5. 对被改动的槽清空 `audio_path/duration`（旧配音对应旧文案，不能复用）；未改槽保留。
6. 跑 `_retell_gate` 留痕；不通过不自动全稿重写，把失败原因挂到新方案 `defects`。
7. `plans_repo.create(...)` 落新行，`parent_plan_id=旧 plan_id`、`change_note="按批注修订 N 槽"`、`batch_id=新 job_id`；旧行不改。
8. 旧方案的批注标记 `resolved`（仅在新行成功落库后）；失败保持 open。

### 2.4 前端交互

- 草稿播放器右侧批注面板：输入框 + “加到当前槽”；已有批注显示“待改/已解决”，可单条删除或标记解决。
- 方案卡加“按批注改（N）”；只对 `open` 批注计数，0 时禁用。
- 新方案卡显示“由 v1 修订 · 改了 2 槽”，点开对比旧版槽位文本。
- “重掷此条”保留：换角度、换取材；批注修订是“不换故事，只改表达”，两个入口文案要分开，避免用户混淆。

## 3. 兼容与边界

- 不做旧数据迁移：`plan_annotations` 新表，旧方案没有批注就是空列表。
- 预览是附属产物，不改变 `narration_plans.status`，不阻塞导出。
- 草稿预览无配音、无字幕、无 AI 标注，UI 必须写明，不能冒充成片。
- 剧本驱动 `dialogue_narration` 同样可预览、可批注；回写时槽位由剧本定义，`target_ids` 仍按 `NarrationText.id` 走，不按位置套角色。

## 4. 验收

- 同一方案连续点两次预览，第二次命中缓存，不重跑 ffmpeg。
- 改一句文案或换一个源文件，缓存失效并重渲。
- 草稿的段序/切点与正式导出同一 `timeline`；不出现第二套时间轴。
- 批注能落到具体槽；`revise_plan` 只改被点名槽，其他槽文本与音频路径不变。
- 新方案有 `parent_plan_id`，旧方案字节不变；失败修订不产生半成品行。
- 全量 `pytest --ignore=tests/eval`、`ruff check` 通过。

## 5. 实施顺序

1. 迁移 + `plan_annotations` 仓储/API（纯后端，可先测）。
2. `plan_preview.py` + `narration.preview_plan` + 缓存（先 CLI/API 验证，再接 UI）。
3. `DraftPreviewModal` + 槽位列表 + 批注面板。
4. `plan_revision.py` + `revise_plan` + 新旧版本对比。
5. 真实项目跑一条：预览 → 标 2 槽 → 修订 → 只改 2 槽 → 导出验证。
