# DramaClip 实施记录与端到端验证（2026-12-08）

> 承接：`docs/superpowers/analysis/2026-12-08-project-overall-analysis.md`
> 范围：本次实际执行的 5 项止血任务；含门禁实跑、端到端实跑与一次需要用户知晓的数据影响。
> 边界：未推送、未发布；付费 LLM 调用仅发生在隔离快照 `data/_e2e` 内，凭据来自本机既有 DeepSeek 配置。

---

## 0. 先读这条：对真实工作库造成的影响（必须知晓）

在摸索端到端脚本时，我**误把两次 `verify_e2e` 跑在了真实库 `data/` 上**（该脚本此前硬编码 `repo/data`）。脚本启动时的「服务中断清扫」把当时正在跑的任务判成了中断：

- 1 条 `analysis` 作业（`951c1507…`，项目「绝境守护家人」第 4 集，约 40%）被标记 `failed`，错误「服务中断」；
- 该项目的 7 集 `analyzing` 被复位为 `pending`；
- 之后真实库里又出现 1 条新 `analysis`（「全剧字幕热词挖掘 3/7 集」，12.9%）与 1 条 `narration`（39.1%），同样被清扫计为「服务中断」。

**当前真实库实况（16:45 只读）**：`jobs` 仅剩 2 条，均 `failed`（上述两条）；`episodes` 为 `done 47 / pending 7 / prescreened 27`。
**未受损**：项目、素材路径、已分析数据、方案与导出文件；被改的只有作业/集状态。
**恢复动作**：在桌面端点一次「智能分析」重跑这 7 集（ASR 已有缓存，主要重跑断句/场景/人物链）；narration 重掷即可。

根因已修：`scripts/verify_e2e.mjs` 现在必须显式 `--data-dir=` 才能指向快照库；默认仍是真实库，但本次之后所有验证都在 `data/_e2e` 隔离库执行。

---

## 1. 五项任务完成情况

| # | 任务 | 状态 | 证据 |
|---|---|---|---|
| 1 | 工作树按主题拆提交 | ✅ | 5 个主题提交 + 4 个收口提交，`git status` 仅剩技能临时目录 |
| 2 | 修三红门禁 | ✅ | `npm run test:core` **8/8**；docs/ruff/mypy 全绿 |
| 3 | LLM 失败可复盘 | ✅ | `finish_reason`/`raw_head`/`usage` 落地并经真实失败验证 |
| 4 | 启动对账 | ✅（代码既有，本轮验证） | 隔离副本实跑：1 running→failed、7 analyzing→pending、1 project→reset |
| 5 | 真跑端到端 | ⚠️ 部分 | `raw_clip` 真出片 1 条；`full_narration` 走到配音被算力卡住（见 §4） |

---

## 2. 提交清单（main，未推送）

```
ce74be90 fix(llm): SSE 请求显式 Accept text/event-stream
eb16444b test(e2e): 隔离数据目录、握手重试与长任务等待
63081c03 fix(net): 3.12 HTTPS 守卫只传 context，不再碰 check_hostname
ff34748c fix(llm): 截断根因收口——32K 预算、思考档可关、流式未收尾识别
c014144a fix(llm): 失败可复盘——finish_reason、原始响应头与截断预算
4f355ce5 docs(quality): 12-07 方案落档、门禁与工具链
2c2aafd2 fix(infra): 运行时/启动清扫/模型与导出链路收口
0d57193e refactor(narration): 退役字幕金句流，补位长剧情与计划 UI
93913346 feat(refine): 转写精修第二通道与 RPC 接线
59fd1bae feat(speaker): 说话人身份装配线收口
```

拆分依据：说话人装配 / 转写精修 / 模式退役与计划 UI / 基础设施与导出 / 文档与工具链。每项都带对应测试，最终 HEAD 通过 8/8 门禁。

---

## 3. 门禁实况（最终）

`npm run test:core`：**8/8**

- frontend lint / typecheck / core tests ✅
- agent skill links ✅
- docs file references ✅（修正 5 处引用 + `tools/` 路径口径）
- service ruff ✅
- service mypy ✅（`net.py` 3.12 `_context` 类型忽略）
- service core tests ✅（约 102s）

期间发现并修正的“假绿”来源：mypy 曾依赖旧缓存显示通过；在 259 文件全量重算后暴露 `net.py` 一处 `attr-defined`，已修。

---

## 4. 端到端实跑结果（隔离库 `data/_e2e`）

### 4.1 成功的一条：`raw_clip`（纯原片剪辑）

- 输入：`data/_e2e_src/1.mp4`（55s，来自既有素材，另存单集目录）
- 项目：`端到端验证`，1 集
- 链路：导入 → 自动分析（completed）→ `narration.plan_variants(raw_clip, K=1)` → `export.submit` → **completed**
- 结果：`export_jobs = 1`，服务错误日志 0
- 产物：`data/_e2e/outputs/0dea0b8245e14292a79a11ec6558ac83/端到端验证_raw_clip_e7031a.mp4`
- 客观参数：1080×1920、30fps、36.88s、40MB
- 抽帧检查：理发店场景、人物与字幕/水印正常，无黑屏（4 帧拼图已人工看过）

### 4.2 走到一半的一条：`full_narration`（LLM 解说 + TTS）

- 分析：**completed**（1 集；OCR/ASR/场景/人物识别都跑完）
- 编排：**completed**（修正预算后产出 1 条方案「理发店的三层谎」）
- 导出：进入**配音合成 2/8 段**，进度 8.8%，界面 ETA「约剩 1.3 小时」后我主动终止
- 根因（实测）：
  - `onnxruntime` 报 `CUDAExecutionProvider` 不可用（缺 `cudnn64_9.dll` + cuDNN 9/MSVC 运行库），TTS 自动落回 CPU；
  - 单个 17.73s 音频实测 `Total inference time: 869.30s`，`RTF 49.03`；
  - 8 段配音按此速率约 1.3 小时，整集/整剧不可接受。
- 结论：**full_narration 不是代码链路断了，是本机 TTS 算力路径没走 GPU。**

### 4.3 顺带证实的两条旧问题

1. **`characters` 仍为空**：新分析跑完「人物识别 1/1」后，`episode_analysis.characters` 仍是 `0` 字符——说话人装配仍未落库。
2. **LLM 截断可复盘了**：失败原文现在明确写 `LlmLengthExceeded: LLM 输出被截断（finish_reason=length；输出开头：…）`，并能看到原始响应头，不再只有「未返回有效 JSON」。

---

## 5. 下一步（按优先级）

1. **恢复真实库那 7 集**：桌面点「智能分析」重跑；narration 失败任务重掷。
2. **TTS 走 GPU**（决定“能不能发”）：
   - 装 cuDNN 9 + 对应 MSVC 运行库，确认 `CUDAExecutionProvider` 可用；
   - 或明确接受 CPU 长跑，并把 ETA/中断策略按 RTF≈49 校准；
   - 验收：同一条 55s 素材 full_narration 在 10 分钟内出片。
3. **说话人装配落库**：把人物识别的结果写进 `episode_analysis.characters`（当前链路只用于生成期临时映射）。
4. **e2e 常态化**：`node scripts/verify_e2e.mjs --data-dir=data/_e2e --project=<名> --modes=raw_clip` 作为 5 分钟冒烟；`full_narration` 在 GPU 就绪后再进。