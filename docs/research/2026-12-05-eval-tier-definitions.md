# 评测分层口径：smoke / baseline / claim（2026-12-05，B1）

> 背景：历史上六批 M0 记录使用了不同 rubric、不同样本量（n=1~10），部分被称作"基线"。
> 本文件之后，"基线"一词只用于满足 baseline 条件的批次；历史批次按 smoke 口径解读。
> 工具侧入口：`tools/eval_plan.py run --tier`，`run.json` 自动写入分层元数据。

## 1. 三档定义

| 层级 | 样本量 | 裁判 | prompt/输入 | 能下的结论 | 不能下的结论 |
|---|---|---|---|---|---|
| **smoke** | 不限（常见 1~10 条） | 单裁或双裁 | 不限 | 链路能跑通、成本量级、明显翻车的回归 | 任何质量水平结论、任何跨批比较 |
| **baseline** | ≥18 条方案 | 双裁（judge2 必跑） | 固定项目 + 固定 `llm.model` + 固定 `prompt_hash` + 固定 `input_hash` | 同口径批次间的分数漂移（变好/变坏） | 跨项目、跨题材的"规律" |
| **claim** | ≥ 2 个独立 baseline 批次 | 双裁 | 跨项目/跨题材覆盖 | 写进文档的"规律"（如"某模式开篇钩子稳定偏弱"） | 单批次即宣布的任何规律 |

硬校验由工具执行（fail-closed）：

- `--tier baseline`：`--judges >= 2` 必须满足，否则当场拒绝；
- `--tier claim`：双裁条件同上，且必须附 `--claim-evidence`（引用的具体 baseline 批次目录/报告路径）；
- `--tier smoke` 无硬校验——它是默认档，跑链路用。

## 2. run.json 字段（任一批次必须能回答四问）

| 字段 | 含义 | 答不上时 |
|---|---|---|
| `model` | 写稿与裁判用的 `llm.model` | 进 `missing`，不编造 |
| `prompt_hash` | 全部登记提示词（key + 实际生效文本，覆盖优先）的 sha256 前 16 位 | 构造失败当场炸，不静默 |
| `input_hash` | 项目 + 模式/份数 + 集行版本（id/source_signature/analyzed_at）+ 冻结角度文件字节 | 同上 |
| `sample_size` | 方案条数 | — |
| `total_tokens` / `tokens_per_plan` | llm trace 汇总 | trace 缺失进 `missing` |
| `pass_at_1` | 裁判1通过率 + 双裁严格通过数 | 单裁时 `strict_dual: null` |
| `missing` | 本批答不了的四问项，显式列出 | — |

四问：**用了什么模型、什么 prompt、多少样本、花了多少**。任一 run 的 `run.json` 答不全的项，必须出现在 `missing` 里——"缺什么"本身也是记录的一部分。

## 3. 历史批次解读口径

- 2026-09-22 ~ 2026-11-30 的六~十一批 M0 记录：rubric 各批不同、样本量 1~10，**全部按 smoke 口径解读**——它们证明了链路与成本，不构成质量基线。
- 2026-11-30 第四批（复述 6/6、硬违反 0/6）：n=6 且属单批脏树结果，仍是 smoke 口径的强信号，不与旧批次直接排序。
- 首个 baseline 批次待 B2 冻结协议后产生（固定两部剧各 10 集、两个模式、K=3、双裁、≥18 条）。

## 4. 工具行为

- `tools/eval_plan.py run` 在批结束自动写 `<out>/run.json`（覆盖同名旧文件）；
- `_prompt_hash`：任一登记项的覆盖文本改变即变；读取失败当场失败；
- `_input_hash`：集转写产物变化（`analyzed_at`）、源文件变化（`source_signature`）、角度文件变化任一发生即变；
- 分层校验在碰库之前执行，不合格直接 `SystemExit`。
