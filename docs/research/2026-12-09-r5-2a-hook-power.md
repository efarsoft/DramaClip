# R5-2a `hook_power` 锚点改判「代入点+预期差」（2026-12-09）

> 结论口径：本报告评估**评分锚点**从「冲突画面强度」改为「代入点+预期差」（纯强刺激降档）后的尺子敏感性，不把它当成成片质量、观众转化或发布效果的因果证据。
> 方案与判据依据：`docs/superpowers/plans/2026-12-09-hook-power评分判据升级方案.md`（R5-2 提案，判据文本、证据来源、协议骨架）。
> 基线：`main` @ `7dec024e`；改动前工作树三目标文件复核干净。
> 样本与 R5-1 完全同一（`order_sha` 一致，validate 断言）；模型与温度沿用生产默认。

## 1. 改动范围

- `service/dramaclip/engines/narration/variant_scoring.py`：仅 `_SYSTEM_PROMPT` 的 `hook_power` 一个逻辑行——9/7/5 档语义重写（判「代入点+预期差」），新增 5 档降档锚点「只有冲突事件没有预期差——打脸/下跪/耳光类强刺激开场，看得懂但不知道要追什么答案」；3/1 档不变；定义句自带孕检单例句。`当众打脸` 从评分 prompt 整体移出。
- `service/tests/fixtures/prompts/prompt.variant_scoring_system.txt`：同步新默认值（快照逐字节锁定，A6 机制）。
- `service/tests/engines/narration/test_variant_scoring.py`：新增 `test_hook_anchor_requires_immersion_and_gap`（旧实现失败、新实现通过）。
- 新增评测目录 `data/eval/r5_2a_hook_power_v1/`：`run_ab.py` / `run_diagnostic.py` / `validate.py` / `diagnostic_openings.json`（骨架复制自 R5-1，焦点换 hook_power，支持断点续跑且 batch_meta 恒记 12 组）。
- **不动**：`WEIGHTS` 六维权重、其余五维判据、解析/排序/函数签名、`conversion.py` 硬门禁、模式编排。新旧 prompt 逐逻辑行 diff 仅命中 hook_power 一行，且逻辑行数不变（11 行）。

## 2. 对照协议

| 项 | 值 |
|---|---|
| 样本 | R5-0 六批 35 条冻结方案（与 R5-1 `order_sha` 同一） |
| 项目 | 海狱归来，我以龙魂镇山河（haiyu，17 条）；钟情错付再回首（zhongqing，18 条） |
| 模式 | `full_narration` + `cross_narration` |
| 模型 / 温度 | `deepseek-flash` / 0.3（生产 `score_variants` 默认） |
| 实验变量 | 仅 `hook_power` 一行（旧=frozen `old_prompt.txt`，新=生产默认） |
| 执行顺序 | 批次间交替 old/new（实测序列 old,new,new,old,…） |
| 诊断组 | 同一基稿（haiyu b1 首条）只替换开头段，五组开头各评一次 |
| 生产入口 | `dramaclip.engines.narration.variant_scoring.score_variants` |

## 3. 证据路径

- 样本清单：`data/eval/r5_2a_hook_power_v1/samples.json`
- 逐条评分：`data/eval/r5_2a_hook_power_v1/scores.jsonl`（70 行）
- 汇总：`data/eval/r5_2a_hook_power_v1/summary.json`
- 诊断开头：`data/eval/r5_2a_hook_power_v1/diagnostic_openings.json`
- 诊断汇总：`data/eval/r5_2a_hook_power_v1/diagnostic_summary.json`
- 证据校验：`data/eval/r5_2a_hook_power_v1/validate.py`（实测值冻结断言，已通过）
- 原始 trace：`data/eval/r5_2a_hook_power_v1/logs/llm/*.json`
- 旧/新 prompt 冻结：同目录 `old_prompt.txt` / `new_prompt.txt`

## 4. 判定口径

- **实现验收**：六维结构与权重不变；新旧 prompt 仅 hook_power 一行差异；测试、快照、静态检查通过。
- **证据验收**：35/35 配对无缺失；14 次评分调用都有模型、用量、成本与原始 trace。
- **自然样本读数**：报告 hook_power 均值/中位数/升降数量/平均绝对变化与总分变化；不预设方向——判据收紧后均值下移是正常读数，不是失败。
- **诊断读数是主要裁判**：锚点敏感性由诊断组判定（核心可证伪读数：纯强刺激组新判据 ≤5 且低于旧判据），自然样本分布只作参考。
- **防自嗨检查**（R5-2 新增）：自然样本均值上行 >0.3 须先查锚点变宽；本轮实测方向为下行，未触发。
- **结论边界**：一切读数只说明评分器敏感性——不写成观众留存、成片质量或转化提升（R5-1 同款红线）。
- **版本可比性**：合入后新旧分数不可跨版本比较；trace 带 prompt key 与 hash 可追溯每条分数出自哪版判据，排序（软信号）不受影响。

## 5. 实现验证

- 定向测试：`test_variant_scoring.py`（含新增锚点测试）+ `test_prompt_snapshots.py` + `test_line_budget.py` 共 31 项通过。
- Ruff：`dramaclip/` 全量通过。
- Mypy：`--no-incremental`（无缓存）269 个源文件无问题。
- 快照：`prompt.variant_scoring_system.txt` 与新默认值逐字节一致；新旧 prompt 逻辑行数均为 11，diff 仅命中 hook_power 一行。
- `当众打脸` 在新 prompt 全文不存在（`test_hook_anchor_requires_immersion_and_gap` 钉死）。

## 6. 同一样本对照读数

35 条样本全部配对，无缺失。12 次评分调用共 **97,054 token**（输入 30,686、输出 66,368，非估算）；24/35 条 hook_power 分数发生变化。

| 读数 | 旧锚点 | 新锚点 | 变化 |
|---|---:|---:|---:|
| `hook_power` 均值 | 7.9714 | 7.1143 | **-0.8571** |
| `hook_power` 中位数 | 8.0 | 7.0 | -1 |
| 上升 / 下降 / 不变 | — | — | 4 / 20 / 11 |
| `hook_power` 平均绝对变化 | — | — | 1.0857 |
| 六维总分均值 | 7.2411 | 7.1260 | -0.1151 |
| 六维总分平均绝对变化 | — | — | 0.5769 |

分项目看，haiyu 17 条均值变化 **-0.4706**（升4/降8/平5），钟情 18 条为 **-1.2222**（升0/降12/平6）——两项目方向一致向下，与「判据收紧」的解释相容；幅度差异如实记录，不做归因。

其余维度均值变化：`rhythm +0.0571`、`emotion_curve +0.0571`、`conflict_clarity -0.0286`、`cta_pull +0.3143`、`visual_potential +0.1143`。参照 R5-1 未改维度的波动带（-0.286～+0.114），本批未改维度的变化处于同量级波动范围；`cta_pull +0.3143` 处于带上沿，按波动记录，不作为本改动效果。

改进建议用词变化（出现条数，旧/新）：`预期差 0→2`、`代入 0→1`、`悬念 16→6`。样本量小，只作措辞层观察：新建议开始使用判据词汇，`悬念` 一词减少。

4 条升档案例全部来自 haiyu，且均为身份错位形态（如「龙王替子顶罪」「龙王身份当众揭」8→9）——新锚点把身份/处境类预期差开场识别为满分形态，与判据设计方向一致（详见 `summary.json` paired 明细）。

成本估算（非供应商账单）：

- A/B：空闲时段 **¥0.266086 – 0.296158**；高峰 **¥0.532171 – 0.592316**
- 价格来源：<https://api-docs.deepseek.com/zh-cn/quick_start/pricing/>；trace 不提供缓存命中拆分，只报区间。

## 7. 诊断开头对照

同一基稿只替换开头段，旧/新 prompt 各评一次（2 次调用共 14,238 token；成本空闲 ¥0.037362–0.042186、高峰 ¥0.074725–0.084372）：

| 开头类型 | 旧 `hook_power` | 新 `hook_power` | 判读 |
|---|---:|---:|---|
| ① 代入+预期差同句 | 9 | 9 | 满分形态保持，未误伤 |
| ② 预期差强、代入弱 | 8 | 7 | 按判据降档（代入分两步成立） |
| ③ 纯强刺激无预期差（耳光+当众羞辱） | 7 | **5** | **核心可证伪读数命中**：降入「只有冲突没有预期差」档 |
| ④ 背景铺垫 | 4 | 3 | 归入「讲环境、五句内没事件」语义带 |
| ⑤ 报幕腔 | 1 | 1 | 最低档不变 |

新判据下五组排序 9>7>5>3>1，与档位语义同构。建议文本同步可执行化：③ 组的建议原文为「保留耳光、叫好的强刺激开场，但在耳光后立刻补『这海是我封的，淹不死我』，把纯冲突开场补成有预期差的钩子」——降档理由与补救动作同时给出（`diagnostic_summary.json` 全文）。

## 8. 门禁状态与边界

- 本轮改动文件均在门禁内；未提交、未推送，合入待业主过目读数后决定。
- 判据依据与来源清单见 R5-2 提案附录 A（光影联盟/出海沙龙/猫斯卡/红果教程/传媒大眼/Lollipop，均为第三方自述口径，未经独立复现）。
- **生成侧词汇差（如实记录，本轮不动）**：`angles.py:100`、`flow_writer.py:108`、`scriptwriter.py:107` 的生成侧提示词仍把「当众打脸」列为钩子素材——合入后会出现「生成端鼓励强刺激、评分端降档纯强刺激」的剪刀差。按单变量纪律本次不改生成侧；是否跟进属独立决策。
- R5-2b（emotion_curve「数位移不数反转」）未启动；按协议在 R5-2a 合入后的新基线上跑。
- `upgrade.md` 待合入后按发版说明口径补写（方案卡排序为用户可感知改动）。
