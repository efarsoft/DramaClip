# 两个 AI 视频项目对我们有哪几处真能抄（2026-11-30）

结论先说：这两个项目值得参考的不是 “再做一个生成器”，而是两套**工程约束**——motlab 的 “预览和成片必须由同一份场景代码渲染”，v2 的 “配方进 git、素材进内容仓、每次改动可回滚”。DramaClip 已经有配方（`PlanData`）和素材（TTS / 导出），缺的是**版本血缘**和**可在画面上留批注的审片层**。

## 1. motlab：场景即代码，预览即成片

它的核心不是 AI 生成画面，而是把每个镜头写成一个 canvas 页面：



* 页面契约只有 `renderAt(t)`、`window.TOTAL`、`window.ready`；画面是时间的纯函数，预览、静帧、导出走同一套绘制。

* 审片器直接 iframe 跑真实页面，用户可在帧上画框、点选、铅笔标注，批注落到 `selection.json`，agent 按编号处理。

* 导出在无头 Chrome 里用 WebCodecs 在页面内编码，三场景并行，ffmpeg 只做拼接 / 音轨 / 色彩标签。

* 版本并排比较，改一版不用重开工程。

来源：[https://github.com/staryone/motlab](https://github.com/staryone/motlab)、[https://raw.githubusercontent.com/staryone/motlab/main/DESIGN.md](https://raw.githubusercontent.com/staryone/motlab/main/DESIGN.md)

**对 DramaClip 可抄的：**



1. **单一渲染真相源**：现在方案的 `timeline + narration_texts` 是配方，导出走 ffmpeg；但规划期没有 “用同一份配方先渲一个低清预览” 的入口。可以加一个低清草稿预览，画面窗、旁白窗、转场全部从 `PlanData` 生成，避免 “卡片上看着对、导出才发现节奏不对”。

2. **批注要结构化落到槽位 / 时间点**：`selection.json` 的价值不是画框，是 “用户指的是哪一帧、哪一句”。DramaClip 的批注应落到 `plan_id + slot_id + 时间点`，重掷时直接变成 `target_ids`，而不是让用户再描述一遍。

3. **版本并排**：同一角度的多次重掷并排看文本 / 时间轴差异，比 “列表里多了一条” 有用。

**不该抄的：** 把 Python/ffmpeg/TTS 管线换成浏览器渲染。我们的重资产在 TTS、字幕、导出质检，不在 canvas；换栈会把已经稳定的音画同步推倒重来。

## 2. v2：配方与素材分家，版本只增不改

v2 把视频项目拆成两层：



* git 只存 “配方”：代码、cut list、转写、prompt、lockfile。

* 二进制素材进自己的内容仓，按 sha256 只存一份；`assets.json` 由 git 跟踪，记录路径到哈希的映射。

* 一次保存叫 commit，`commit.json` 记录 prompt、带时间码的改动摘要、assemble 命令、ffmpeg 版本、render 路径；恢复旧版后自动保存为新版本，历史只向前走。

* `v2 diff` 把每个版本渲好的视频并排播放，支持在时间线上留评论，给下一版当输入。

来源：[https://github.com/agentnativeinc/v2](https://github.com/agentnativeinc/v2)、[https://raw.githubusercontent.com/agentnativeinc/v2/main/docs/decisions.md](https://raw.githubusercontent.com/agentnativeinc/v2/main/docs/decisions.md)

**对 DramaClip 可抄的：**



1. **重掷要有血缘，不是新开一条**：现在 `exclude_plan_ids` 只把旧角度名排除，新方案落在新批次，旧方案还在，但两者没有父子关系。应记录 `parent_plan_id`、`change_note`、本次改动的槽位 / 事实、生成 trace id。这样 “为什么重掷、改了什么、有没有更好” 才有证据。

2. **配方和产物分开存**：`plan_data` 是配方；配音文件、导出 mp4 是产物。产物按内容哈希登记，恢复旧版时校验字节，不重复存。现在的 `audio_path` 是路径，路径一变就失去 “这一版到底用的哪条音”。

3. **审片评论带时间码**：v2 的 `0:04-0:09 这里太拖` 比一句 “整体再紧凑点” 可执行。DramaClip 可把评论落到槽位时间窗，重写时只改被点名的槽。

**不该抄的：** 通用 git CLI / 完整内容仓。我们有 SQLite 和应用内 UI，直接做两张表（版本、批注）比引入一套 CLI 更轻；也不需要在应用里再实现 git 的 diff 算法。

## 3. 落到 DramaClip 的优先级



| 优先级 | 做什么                                                          | 为什么先做                                         | 落点                                           |
| --- | ------------------------------------------------------------ | --------------------------------------------- | -------------------------------------------- |
| P0  | 方案版本血缘：`parent_plan_id`、`change_note`、`prompt_trace_id`、产物哈希 | 现在重掷不可追溯，无法判断新版是否真的更好；改动小，先让数据可信              | `narration_plans` 加列；`plan_runner` 重掷路径写入    |
| P1  | 结构化审片批注：`plan_id + slot_id + start/end + text + status`      | 自动复述闸只能判 “听不懂”，判不了 “这里节奏拖 / 这句不像人话”；批注直接喂局部重写 | 新表 + API + 方案卡 / 时间轴 UI；重掷读批注生成 `target_ids` |
| P2  | 低清草稿预览：同一份 `PlanData` 渲 360p/540p，含占位或实测旁白                   | 把 “文本审片” 升级成 “画面审片”，但不用换渲染栈                   | 复用 ffmpeg 导出链，新增 preview 产物与缓存               |

P0/P1 是低成本高确定性；P2 是体验跃迁但工程量大。**不建议**先做 “浏览器内渲染” 或 “通用视频 git”，那会把当前最贵的 TTS / 音画同步优势丢掉。

## 4. 验收口径



* 任一重掷方案都能指回父方案，父方案字节不变；能列出改动的槽位、事实与文案差异。

* 每条批注都能定位到具体方案、槽位、时间窗；重掷只重写被点名槽，不整稿重生成。

* 草稿预览与最终导出使用同一份 `timeline` 和同一批 `narration_texts`，不存在第二套时间轴。

* 产物按内容哈希登记，同一音频 / 视频不重复存；恢复旧版后字节校验通过。