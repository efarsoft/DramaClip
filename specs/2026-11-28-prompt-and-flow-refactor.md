# 提示词与流程机制重构方案（2026-11-28）

> 隶属总规划 `2026-11-28-prompt-system-master-plan.md`；本文为**架构细案**，排期与里程碑以总规划为准。

> 范围：LLM 提示词体系（生成 / 审查 / 评分 / 精炼 / 视觉）+ 规划与导出主流程的编排、闸门、重试、预算、可观测
> 不涉及：渲染与导出管线本体、九种模式的内容定义、模型选型、UI 视觉大改
> 前置：`flows/` 下沉已在进行（`api/narration_plans.py` 已拆为 `flows/narration.py` + `flows/plan_runner.py`），本方案在其之上继续，不重复造轮子

---

## 0. 方案摘要

**一句话：把"提示词"从散落的字符串常量，升级为"可声明、可组合、可版本、可评测"的程序；把"流程"从嵌套循环里的隐式约定，升级为"阶段图 + 策略表 + 预算账本"。**

四条主线：

1. **Prompt Program**：每个提示词 = 有序图层（角色 / 结构 / 规则 / 模式变体 / 风格卡 / 动态上下文），单一组装器渲染，静态前缀与动态内容分离（利于 provider 前缀缓存）。
2. **Rule & Gate 单一真相**：规则只写一份（id + 原文 + 适用范围 + 执行方式），生成侧注入与审查侧断言同源；审查覆盖不到的规则自动进"债清单"。
3. **Flow Stage Graph**：流程 = 阶段声明（输入/输出/重试/闸门/预算/检查点），三族流程（逐槽 / 剧本 / 整篇）共用一台执行器，差异只在配置。
4. **版本 + 评测 + 成本**：提示词有版本、有 diff；改提示词先跑黄金集回归；每次调用记 token 与费用；trace 可按"方案 → 版本 → 原文"回放。

---

## 1. 现状体检（有证据）

### 1.1 提示词面：9 个"可编辑"，实际约 15 个 LLM 入口

| 位置 | 提示词 | 可编辑 | 组装方式 |
|---|---|---|---|
| `semantic/genre` | 题材识别 | ✅ `prompt.genre_system` | 独立直调 |
| `semantic/conflict` | 冲突识别 | ✅ `prompt.conflict_system` | 独立直调 |
| `narration/angles` | 选题（正常） | ✅ `prompt.angles_system` | 独立直调 |
| `narration/angles` | 选题（零文案 `_REEL`） | ❌ | 独立直调 |
| `narration/scriptwriter` | 结构卡 | ✅ `prompt.scriptwriter_system` | 自拼串 A |
| 同上 | 基本功（全稿） | ✅ `prompt.scriptwriter_fundamentals` | 自拼串 A |
| 同上 | 题材强调 `genre_emphasis_block` | ❌ | 硬编码 |
| 同上 | 九模式变体 `_MODE_VARIANTS` | ❌ | 硬编码 |
| `narration/copywriter` | 逐槽结构 | ✅ `prompt.copywriter_system` | 自拼串 B |
| `narration/flow_writer` | 整篇线 system | ⚠️ 读 `prompt.flow_system`，**未登记**，UI 保存会被拒 | 自拼串 C |
| `narration/titles` | 标题 | ✅ `prompt.titles_system` | 独立直调 |
| `narration/retell` | 复述裁判 | ✅ `prompt.retell_system` | 独立直调 |
| `narration/variant_scoring` | 六维评分 | ✅ `prompt.variant_scoring_system` | 独立直调 |
| `narration/golden_lines` | 金句判定 | ❌ | 独立直调 |
| `analysis/llm_refine` | 转写精炼 | ❌ | 独立直调 |
| `vision/runtime` | 画面描述 | ❌ | 独立直调 |
| `tools/copy_ab_score` | 盲评尺子 | ❌ | 离线工具 |

问题一目了然：

- **可见面与实际面不一致**：用户以为能改全部，实际最重的"整篇线"（`flow_style`）系统提示词根本存不进去——`flows` 读 `prompt.flow_system`，但 `llm_prompts.SPECS` 没有这个键，`prompts.save` 直接报 `-32001`。
- **同一质量概念有 2~3 份措辞**：复述"听不懂"的修法在 `flows/narration.py` 与 `flow_writer._RETELL_FIX_BY_ISSUE` 各写一份；"题材强调"是硬编码，用户改不了，也不能按项目覆盖。
- **三条自拼串路径**（`scriptwriter` / `copywriter` / `flow_writer`）各自 `+` 拼接，同一层（如基本功）在不同路径的插入位置、覆盖语义、是否叠加 mode 后缀都不同（`copywriter.py:80-91` 特判了 mode）。

### 1.2 规则面：24 条规则，审查只覆盖一部分

- `prompt_rules.RULE_TEXTS` 有 24 条，`audit.py` + `copy_audit.py` 引用了约 20 条；
- 但生成模板里真正"逐字插入"的只有少数几条（结构卡、基本功、模式变体是整段 prose，规则以自然语言混在段落里）；
- 结果：**"四种动作""压力—选择—代价""半句钩""信息差"这类承诺，只有生成侧 prose，没有审查侧断言**。它们靠模型自觉，无法量化，也无法 A/B。

### 1.3 流程面：策略散落在五层，错误靠字符串猜

| 策略 | 现值 | 位置 |
|---|---|---|
| 选题重试 | 2 次 | `angles._ATTEMPTS` |
| 剧本重试 | 3 次 + 退避 15/30s | `scriptwriter` / `flow_writer._MAX_ATTEMPTS` |
| 逐槽重试 | `_ATTEMPTS`（含收束补救） | `copywriter` |
| 语义拒稿预算 | 2 次（整篇线四闸共享） | `flow_writer._MAX_SEMANTIC_REJECTS` |
| audit 硬闸重掷 | "不限次"（在 attempts 循环内） | `flow_writer._audit_hard` |
| 复述重写 | 1 轮 + 择优 | `flows/narration._rewrite_copy_until_retellable` |
| 相似度避重 | 1 次重写 | `flows/plan_runner._plan_one` |
| 变体间隔 | 固定 3s | `plan_runner._VARIANT_GAP_S`（注释：占测试四成）|
| 连续失败熔断 | 3 条 | `plan_runner` |
| 致命错误判定 | `"401" in msg or "403" in msg or "磁盘" in msg` | `plan_runner:304-311` |
| 重叠上限 | 60% | `overlap.OVERLAP_LIMIT` |
| 评分线 | 8 干净 / 7 拒 | `flow_writer._JUDGE_*` |

这套策略本身有真实事故背书（都是被真机教育出来的），**问题不在值，在于没有一个地方能同时看到它们**：调一次"复述更严"要改 3 个文件；算一次"最坏成本"要心算 `3×2×2`；`429` 的瞬时/额度两种语义被同一个子串判断吞掉。

### 1.4 运行上下文靠"下划线伪键"偷渡

`flows/narration._inject_run_settings` 往 `settings` 里塞 `_project_name` / `_genre` / `_style_directives` / `_prior_texts_json`；`plan_runner` 再塞 `_style_directives` 的空串抑制。`settings` 本该是"用户配置"，现在同时是"本次运行上下文"，任何读 `settings` 的引擎都隐式依赖这几个键，且无法类型检查。

### 1.5 观测面：trace 有原文，但没有账

- `dump_trace` 落 system/user，**能回放**——这是很好的底子；
- 但 trace 文件名是时间戳，方案记录里没有 `trace_id`；没有 token usage；没有"这条方案由哪个提示词版本产生"；
- 因此"改提示词 → 看效果"只能靠人肉翻 JSON。

### 1.6 已有资产（应先用起来，不要另起炉灶）

- `tools/copy_ab.py` + `copy_ab_core.py` + `copy_ab_score.py`：已能冻结样本、A/B 出稿、盲评、校准裁判——**但未跟踪**，有丢失风险。
- `tools/review_ab.py` + `review_ab_core.py`：评审协议分趟对照实验。
- `service/review_fixtures/`：现成标注样本。
- `tools/quality_eval.py`：ASR/选段指标 + 漂移门禁（但**不覆盖文案质量**）。
- `tests/api/test_prompts.py`：已有"结构卡与基本功不重叠""逐字回默认不算覆盖"等好测试。

---

## 2. 目标与非目标

**目标**

1. 任意提示词的任意一层，都能在不改代码的前提下按"全局 / 项目 / 模式"覆盖，且能在 UI 看到"最终生效的完整提示词 + 每层来源"。
2. 每条质量规则只有一份原文；生成与审查同源；覆盖不到的自动暴露。
3. 一次规划的最坏成本可预估、可设上限、可中断；错误按类型处置，不靠字符串。
4. 提示词有版本、有 diff、有回放、有回归；改完能证明"没变差"。
5. 流程可断点续跑，失败只重做缺的那一条，不重跑整批。

**非目标**

- 不做提示词 DSL 编译器（Python dataclass + 文本文件足够）。
- 不重写九模式内容，不调现有阈值（只把值搬到一个地方）。
- 不改 RPC 方法语义（新增查询方法可以，旧方法保持兼容）。
- 不引入云 prompt 管理平台（本地优先不变）。

---

## 3. 方案一：Prompt Program（声明式 + 分层 + 可版本）

### 3.1 数据模型

```python
@dataclass(frozen=True)
class Layer:
    id: str                 # "role" | "structure" | "rules" | "mode_variant" | "dynamic" ...
    kind: Literal["static", "dynamic", "rules_ref", "prompt_ref"]
    text: str = ""          # inline 默认文本
    ref: str = ""           # rules_ref 的规则组名 / prompt_ref 的 prompt key
    cacheable: bool = True  # 静态前缀可被 provider 前缀缓存
    trim_priority: int = 0  # 动态层超预算时的裁剪顺序（越大越先裁）

@dataclass(frozen=True)
class PromptDoc:
    key: str                # "narration.copy"
    title: str
    stage: str              # "angles" | "write" | "audit" | "judge" | "refine" | "vision"
    family: tuple[str, ...] # ("slot",) / ("script",) / ("flow",) / ("shared",)
    modes: tuple[str, ...]  # 适用模式；空 = 全部
    output_schema: str      # "narration.copy.v1"（与 protocol/schemas 对齐）
    layers: tuple[Layer, ...]
    variables: tuple[str, ...]  # 必须由调用方提供的变量名，缺一个就报错
    max_chars: int
```

目录：`service/dramaclip/prompts/`

```
prompts/
  catalog.py            # PromptDoc 注册表（唯一入口）
  docs/
    angles.py           # role/structure/rules/mode_variant
    copy_slot.py
    copy_script.py
    flow.py             # 整篇线（补登记）
    retell.py
    judge.py
    titles.py
    genre.py
    conflict.py
    refine.py
    vision.py
  rules.py              # RuleSpec 注册表（见方案二）
  assemble.py           # render(doc, ctx, vars) → (system, user)
  budget.py             # token 预算与裁剪
```

### 3.2 组装器

```python
def render(doc, ctx, *, vars) -> Rendered:
    missing = set(doc.variables) - set(vars)
    if missing:
        raise PromptVarMissing(doc.key, missing)
    parts = []
    for layer in doc.layers:
        if not applies(layer, ctx):      # mode/platform 过滤
            continue
        text = effective_text(doc.key, layer, ctx)   # 作用域解析：默认 → 全局 → 项目 → 模式
        parts.append(text)
    system, user = split_static_dynamic(parts)       # 静态在前，动态在后
    budget.fit(system, user, ctx.token_budget, doc.layers)  # 超预算按 trim_priority 裁
    return Rendered(system, user, version=ctx.prompt_version(doc.key))
```

关键点：

- **作用域按层合并**，不是整串替换。用户只改"模式变体"这一层，结构卡和规则不受影响。
- **静态/动态分离**：role + structure + rules 放 system 前置（可被前缀缓存），角度/转写/槽位/既往稿放 user。当前 `build_flow_request` 已基本这么做，把它变成通用约定。
- **变量显式声明**：缺变量直接报错，不再靠 `settings.get("_xxx", "")` 静默兜底。
- **预算**：静态层超限 → 直接报配置错（不让用户配出必炸的提示词）；动态层超限 → 按 `trim_priority` 裁（先裁既往稿基准，再裁画面轨，最后才裁转写，并记录裁剪日志）。

### 3.3 覆盖与版本

新表（迁移 027）：

```sql
CREATE TABLE prompt_versions (
  id TEXT PRIMARY KEY,            -- ulid
  key TEXT NOT NULL,
  scope_type TEXT NOT NULL,       -- global | project | mode
  scope_id TEXT NOT NULL DEFAULT '',
  layer_id TEXT NOT NULL DEFAULT '',   -- 空 = 整篇（兼容旧全量覆盖）
  text TEXT NOT NULL,
  base_version_id TEXT,           -- 父版本，null = 代码默认
  note TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  active INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX prompt_active_one ON prompt_versions(key, scope_type, scope_id, layer_id) WHERE active=1;
```

兼容：旧 `settings` 里的 `prompt.*` 全量覆盖，启动时迁移成 `scope=global, layer_id=''` 的版本，之后正常走新路径。`prompts.save` 保留旧签名（写整篇），新增 `prompts.save_layer` / `prompts.history` / `prompts.diff` / `prompts.activate`。

---

## 4. 方案二：Rule & Gate 单一真相

### 4.1 RuleSpec

```python
@dataclass(frozen=True)
class RuleSpec:
    id: str                       # "no_same_ending_adjacent"
    text: str                     # 给模型看的原文（唯一一份）
    group: str                    # "fundamentals" | "copy" | "structure" | "hook"
    applies_to: tuple[str, ...]   # 模式/族；空 = 全部
    surface: Literal["generation", "audit", "both"]
    enforcement: Literal["deterministic", "llm", "human"]
    severity: Literal["hard", "soft"]
    action: Literal["reject", "rewrite", "annotate"]
    check_id: str = ""            # deterministic 时必须指向已注册 check
```

- **生成侧**：`Layer(kind="rules_ref", ref="fundamentals")` → 组装器按 `applies_to` 过滤后逐条渲染，不再把规则混在整段 prose 里。
- **审查侧**：`audit`/`copy_audit` 遍历同一个注册表，按 `check_id` 执行；`prompt_quote` 永远等于 `rule.text`，不可能漂移。
- **债清单**：`tools/rule_coverage.py` 输出三张表——①有生成无审查 ②有审查无生成 ③无 check 的 deterministic 规则。CI 里允许存在，但数量只能降不能升（棘轮）。

### 4.2 Gate 策略表

新建 `engines/narration/quality_policy.py`，唯一存放阈值与动作：

```python
POLICY = {
  "overlap_max":       0.60,   # 同模式兄弟取材重叠
  "similarity_3gram":  0.72,   # 跨稿表达相似
  "retell_pass":       1,      # 复述通过布尔
  "judge_clean":       8.0,
  "judge_reject":      7.0,
  "rewrite_max":       1,      # 复述驱动重写轮数
  "attempts": {"angles": 2, "script": 3, "copy": 2, "flow": 3},
  "semantic_rejects":  2,
  "variant_gap_s":     3.0,
  "consecutive_fail":  3,
}
```

`flows`、`flow_writer`、`copywriter`、`angles` 全部读这张表；UI 加"质量策略"只读面板（首版只读，后续再决定是否开放）。测试断言"policy 每项至少被一个模块引用"，防死键。

### 4.3 确定性优先

当前逐槽族的闸链是"复述（LLM）→ 评分（LLM）→ 重写（LLM）→ 再复述（LLM）"，最坏一次方案 4 次 LLM。建议顺序改为：

```
0 成本：槽位覆盖 / 行长 / 元叙述 / 人物一致 / 时间轴 / 素材锚定 / 集号跳跃 / 重叠
   ↓ 全过
1 次 LLM：复述（只喂旁白 + 原声摘录）
   ↓ 不达标
0 成本：按卡点做确定性收束（删修饰、拆句、补目标句模板）
   ↓ 仍不达标
1 次 LLM：带卡点重写（仅在预算允许时）
```

收益：把"必然能机器判"的问题挡在付费调用之前；最坏 LLM 次数从 4 降到 2；卡点收束从"让模型自由发挥"变成"可预期的小手术"。

---

## 5. 方案三：Flow Stage Graph（显式流程）

### 5.1 StageSpec + FlowSpec

```python
@dataclass(frozen=True)
class StageSpec:
    key: str
    prompt: str | None            # PromptDoc key
    input_schema: str
    output_schema: str
    attempts: int
    retry_on: tuple[type[Exception], ...]
    backoff: tuple[float, ...]    # 15, 30…
    gates: tuple[str, ...]        # RuleSpec id / policy key
    budget: Budget                # calls / tokens / seconds
    checkpoint: bool
    on_exhausted: Literal["fail", "accept_with_notes", "skip"]

@dataclass(frozen=True)
class FlowSpec:
    key: str                      # "narration.slot" | "narration.script" | "narration.flow"
    stages: tuple[StageSpec, ...]
    family: str
    modes: tuple[str, ...]
```

三族流程变成同一执行器下的三份配置：

| 阶段 | 逐槽族 | 剧本族 | 整篇族 |
|---|---|---|---|
| select_angle | 共享 | 共享 | 共享 |
| build | 编排器 | 跨集取材 | 选集 |
| write | copywriter | script_driver | flow_writer |
| gates | 确定性 → 复述 → 重写 | audit 硬闸 → 语义闸 | 同上，预算共享 |
| persist → score → presynth | 共享 | 共享 | 共享 |

差异（复述重写只在逐槽族、audit 不限次只在剧本族）从"代码里的 if"变成"配置里的 `on_exhausted` 与 `attempts`"，**并且集中可测**。

### 5.2 RunContext 取代下划线伪键

```python
@dataclass
class RunContext:
    project_id: str
    project_name: str
    genre: str
    settings: Mapping[str, str]        # 只放用户配置
    style_directives: str
    speaker_mapping: Mapping[str, str]
    prior_texts: list[str]
    budget: "BudgetLedger"
    trace_id: str
```

- 引擎签名从 `(settings)` 改为 `(ctx)`（或 `(ctx, params)`）；`ctx.settings` 仍可取配置，但 `_project_name` 这类不再存在。
- 兼容期提供 `RunContext.from_legacy(settings)` 读旧键，迁移完成后删除。

### 5.3 错误分类

`llm_client` 抛出类型化异常：

```
LlmError
├── LlmAuthError(401/403)         → 不可恢复，停批
├── LlmQuotaError(额度耗尽)        → 不可恢复，停批
├── LlmRateLimited(retry_after)   → 可恢复，按 retry_after 退避
├── LlmTimeout / LlmNetwork       → 可恢复
├── LlmBadResponse(schema)        → 重试 1 次，仍坏 → 记失败
└── LlmContentFiltered           → 不重试，换角度
```

`plan_runner` 的 `"401" in msg` 整段删除，改 `except LlmAuthError: raise`。

### 5.4 预算账本

```python
class BudgetLedger:
    max_calls: int; max_tokens: int; deadline: float
    def charge(self, usage: Usage) -> None: ...
    def exhausted(self) -> bool: ...
```

- 每个 LLM 调用前 `reserve()`，返回后 `charge(usage)`；超限抛 `BudgetExhausted`，由 stage 按 `on_exhausted` 处置（**不算失败**，方案标"预算耗尽，建议重掷"）。
- 批次级软上限：规划前用历史均值 × 条数估一次，超阈值在 UI 二次确认。
- 预合成、评分这类尾部阶段单独计账，不占成稿预算。

### 5.5 检查点与续跑

新增 `plan_runs`（或复用 `plans` 的草稿态）：

```
plan_runs(job_id, project_id, mode, variant_index, angle_name,
          state,           -- angle_selected / drafted / gated / persisted / failed
          attempt_json,    -- 每轮闸结论
          trace_id, prompt_version, cost_json, updated_at)
```

- 致命错误停批后，`failed` 之外的 `persisted` 保留；"继续本批"只补 `angle_selected/drafted` 的空洞，不重跑已落库方案。
- 与导出"段缓存 + 签名"的思路对齐：**能复用的绝不重算**。

---

## 6. 方案四：评测与版本闭环

### 6.1 三层评测

| 层 | 内容 | 成本 | 触发 |
|---|---|---|---|
| L0 确定性 | 规则违反率、长度合规、覆盖集、重叠、元叙述 | 0 | 每次提交 |
| L1 离线夹具 | `review_fixtures` + 冻结样本跑复述/评分 | 中 | 改提示词/模型/阈值 |
| L2 盲评 A/B | `copy_ab` 双稿盲评 + 独立打分校准 | 高 | 版本晋级前 |

### 6.2 黄金集

- 首批：3 部剧 × 3 个核心模式（逐槽 / 剧本 / 整篇）× 3 条 = 27 条，人工打三维（想看下去 / 听得懂 / 不违和）。
- 数据集入库（脱敏，不进仓库）：`data/eval/<name>/`；索引进 SQLite，便于 CI 只跑 `--subset fast`。
- 判定线写死在 `tools/prompt_eval/policy.py`，不事后挑口径（沿用 `copy_ab_core` 的做法）。

### 6.3 回放

trace 增加结构化头：

```json
{"trace_id":"...", "plan_id":"...", "prompt_key":"narration.copy",
 "prompt_version":"pv_01J...", "model":"...", "params":{...},
 "usage":{"prompt_tokens":..., "completion_tokens":...},
 "system":"...", "user":"..."}
```

`prompt_eval replay --trace <id> --version <pv>` 用同一输入跑新版本，输出 diff 与新指标——**这是提示词迭代最值钱的能力**。

### 6.4 晋级规则（建议）

新版本必须同时满足：

1. L0 无回归（规则违反率不升、平均长度不超上限）；
2. L1 复述通过率 ≥ 基线 + 5pp，或六维均分 ≥ 基线 + 0.3；
3. L2 盲评胜率 ≥ 55%（样本 ≥ 30 对），且裁判校准一致率 ≥ 70%；
4. 成本不升超 15%。

不满足 → 留在"候选版本"，不切换活动指针。

### 6.5 A/B 与发布数据打通（可选后置）

批次创建时按比例分配 A/B 版本，`plans` 记 `prompt_version`；导出与发布数据本来就有 `mode/arc/angle/platform`，加一列即可在本地看"版本 × 留存"。这是把"提示词优化"从主观审美变成数据决策的最后一环，但不影响主流程。

---

## 7. 方案五：成本与可观测

- `llm_client` 解析响应 `usage`（OpenAI 兼容均有），累计到 `RunContext.budget` 与 trace；
- `plans` 表增 `cost_json`（calls/prompt_tokens/completion_tokens/估算金额）；
- UI：方案卡显示"本条成本"，批次头显示"本批累计 / 预估"；
- 本地质量看板（只读）：阶段失败率、复述通过率、评分分布、重写触发率、成本分位；
- 日志面板增加"提示词版本"筛选。

---

## 8. 迁移计划（6 阶段，可独立验收）

| 阶段 | 内容 | 工期 | 验收 |
|---|---|---|---|
| **P0 收口** | 提交 `flows/` 与 `tools/copy_ab*`（当前未跟踪，先入库）；补登记 5 个隐藏提示词；跑全量门禁 | 0.5~1d | 工作树干净；`prompts.list` 覆盖全部可编辑入口；`flow_style` 可保存 |
| **P1 目录化** | `prompts/` 目录 + `PromptDoc` + `assemble.render`；三条路径切到新组装器，**逐字等价**（快照测试锁字节） | 2~3d | 9 个提示词渲染结果与改造前逐字节一致；现有测试零改动通过 |
| **P2 规则同源** | `RuleSpec` 注册表；生成侧 `rules_ref`、审查侧按 id 取原文；`rule_coverage` 棘轮 | 3~4d | 审查覆盖规则数 ≥ 现状；债清单可打印；无"有审查无原文" |
| **P3 策略与预算** | `quality_policy.py` 集中阈值；`RunContext` 替换伪键；类型化异常；`BudgetLedger` | 3~4d | 改一个阈值只动一处；401/429 分类测试；超预算不误标失败 |
| **P4 阶段图** | `StageSpec/FlowSpec` + 统一执行器；三族改为配置；`plan_runs` 检查点 + 续跑 | 4~6d | 三族行为与改造前一致；致命停批后可"只补缺的" |
| **P5 版本与评测** | `prompt_versions` + history/diff/activate；`prompt_eval` 提升 `copy_ab`；replay | 4~6d | 改提示词先出回归报告；可按方案回放；UI 显示层来源与 diff |

依赖：P1 需 P0 完成；P2/P3 可并行；P4 依赖 P3；P5 依赖 P1。

**关键迁移原则：字节等价优先于"更漂亮"。** 先用快照测试把现有渲染结果钉死，再重构；任何变化都必须由 A/B 证明，而不是"读起来更顺"。

---

## 9. 风险与回退

| 风险 | 表现 | 处置 |
|---|---|---|
| 提示词重组改变模型行为 | 分数/复述漂移 | P1 锁字节；P2 起每次改动跑 L0+L1 |
| 抽象过度 | 为了"通用"造出难懂的 DSL | 只用 dataclass + 纯文本，不做编译器；配置不超过 5 个概念 |
| 版本表膨胀 | 几十个版本 | 每 key 保留 50 个，其余归档 JSON；diff 用行级 |
| 旧覆盖迁移丢配置 | 用户改了提示词升级后没了 | 启动迁移 + 回滚开关；迁移前后打印条数 |
| 预算过紧误伤 | 正常方案被判"耗尽" | 首版预算 = 历史 P95 × 1.5；只告警不拦，观察一版再收紧 |
| 与 `flows` 并行改动冲突 | 合并冲突 | P1 以 `flows/` 合入后的 main 为基线 |

---

## 10. 本周就能做的 6 件事（不等大重构）

1. **先入库**：`flows/`、`tools/copy_ab*.py`、`review_ab*.py` 都是未跟踪状态，先把它们提交，避免丢失。
2. **补登记隐藏提示词**：`prompt.flow_system`、零文案选题、`llm_refine`、`golden_lines`、`vision_describe` 进 `SPECS`，UI 立刻可改（注意 `flow_style` 用户最可能想调）。
3. **规则覆盖矩阵**：写 `tools/rule_coverage.py`，打印"有生成无审查 / 有审查无生成"，先把债量化。
4. **成本入账**：`llm_client` 记 `usage`，trace 加 `usage` 与 `prompt_key`；先只记录，不拦。
5. **致命错误去字符串**：`plan_runner:304-311` 改类型判断（`llm_client` 已有 `LlmUnavailable` 可扩展）。
6. **阈值集中**：先建 `quality_policy.py` 把现有常量搬过去（纯搬移，零行为变化），再谈调整。

---

## 附：建议的目标形态（一屏）

```
narration 规划
  ├─ PromptDoc(catalog) ── assemble.render ── Budget.fit ── Rendered(system,user,version)
  │      └─ Layer: role | structure | rules_ref | mode_variant | style | dynamic
  ├─ RunContext(project, genre, style, speakers, prior, budget, trace_id)
  ├─ FlowSpec
  │      ├─ Stage(select_angle)  attempts=2  gates=[]
  │      ├─ Stage(build)         attempts=1  gates=[deterministic:*]
  │      ├─ Stage(write)         attempts=policy  gates=[]
  │      ├─ Stage(quality_gate)  deterministic → retell(llm) → rewrite(llm)
  │      ├─ Stage(persist+checkpoint)
  │      ├─ Stage(score)         on_exhausted=accept_with_notes
  │      └─ Stage(presynth)      fire-and-forget
  └─ RuleSpec(单一真相) ── generation(rules_ref) / audit(check_id) / coverage matrix
```
