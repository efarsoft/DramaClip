# 工程蓝图：文件 / 代码 / 结构（2026-11-28）

> 隶属总规划 `2026-11-28-prompt-system-master-plan.md`。
> 本文回答"落在哪些文件、长什么样、按什么顺序改、怎么保证不变质"。
> 约束：**不改 RPC 旧语义、不改渲染字节、不引入新框架**；所有新结构都必须能在测试里被单独驱动。

---

## 1. 目标结构（改完之后的目录）

```
service/dramaclip/
├── runtime/                    # 新增：与传输/接口无关的运行时容器
│   ├── context.py              # AppContext（自 api/context.py 迁出）
│   └── jobs.py                 # launch_threaded_job（自 api/job_runner.py 迁出）
├── prompts/                    # 新增：提示词数据层（叶子包，不 import engines/api）
│   ├── model.py                # Layer / PromptDoc / Rendered
│   ├── template.py             # 安全占位替换 + 模板 lint
│   ├── rules.py                # RuleSpec 注册表（只有文本与元数据）
│   ├── store.py                # PromptStore 协议 + 只读 SettingsStore + 内存实现
│   ├── assemble.py             # render(doc, scope, store, variables) -> Rendered
│   ├── catalog.py              # 全部 PromptDoc 的登记处（唯一入口）
│   └── docs/                   # 12 个入口，一个文件一个 PromptDoc
│       ├── angles.py  copy_slot.py  copy_script.py  flow.py
│       ├── titles.py  retell.py      judge.py       golden.py
│       ├── genre.py   conflict.py    refine.py      vision.py
├── engines/
│   ├── narration/
│   │   ├── checks.py           # check_id → 可执行检查（包装 audit/copy_audit）
│   │   ├── quality_policy.py   # 所有阈值/动作的唯一出处
│   │   └── dedup/
│   │       ├── fingerprint.py  # 方案/角度指纹
│   │       ├── intra.py        # 稿内近义句、收尾分类、信息增量、机制重复
│   │       └── batch.py        # 批内注册表、历史窗口、择优
│   └── semantic/
│       └── errors.py           # 类型化 LLM 异常（从 llm_client 拆出）
├── flows/
│   ├── stage.py                # StageSpec / FlowSpec / StageExecutor
│   ├── budget.py               # Budget / BudgetLedger
│   ├── quality.py              # 缺陷采集器（把 ReviewReport 映射成 defects）
│   ├── narration.py            # 现有（改：去重接线、RunContext 适配）
│   ├── plan_runner.py          # 现有（改：落库带 defects/fingerprint/version）
│   └── analysis_job.py         # 现有（改：只换 context import）
├── infra/storage/repos/
│   ├── plans.py                # 改：三列 + create 参数
│   └── prompt_versions.py      # 新增：版本读写/激活
├── api/
│   ├── context.py              # 改：re-export runtime.context（兼容）
│   ├── job_runner.py           # 改：re-export runtime.jobs（兼容）
│   └── prompts.py              # 改：新增 layer/history/diff/activate
└── transport/ …                # 不动
```

**分层规则（改完后）**

```
transport → api → flows → engines → prompts / infra
                    ↘ runtime（被 api/flows 引用，不引用它们）
```

- `prompts/` 是**叶子**：只依赖 stdlib；引擎与流都可以读它。
- `runtime/` 只依赖 `infra` 与 `transport`；**不再出现 flows → api 的反向依赖**。
- `api/context.py`、`api/job_runner.py` 保留 `from ... import *` 式 re-export，旧 import 路径继续可用。

---

## 2. `prompts` 包：模型与组装

### 2.1 `prompts/model.py`

```python
class LayerKind(StrEnum):
    STATIC = "static"      # 角色/任务/结构，可被 provider 前缀缓存
    DYNAMIC = "dynamic"    # 转写/角度/槽位/旧稿
    RULES = "rules"        # 规则组，按 mode 过滤后逐条渲染
    PROMPT_REF = "prompt_ref"

@dataclass(frozen=True)
class Layer:
    id: str
    kind: LayerKind
    text: str = ""
    ref: str = ""                       # RULES 的组名 / PROMPT_REF 的 key
    applies_modes: tuple[str, ...] = () # 空 = 全部
    cacheable: bool = True
    trim_priority: int = 0              # 动态层超预算时的裁剪顺序

@dataclass(frozen=True)
class PromptDoc:
    key: str
    title: str
    stage: str                          # angles|write|audit|judge|refine|vision
    family: tuple[str, ...]             # slot|script|flow|shared
    modes: tuple[str, ...]              # 空 = 全部
    output_schema: str                  # 与 protocol/schemas 对齐
    layers: tuple[Layer, ...]
    variables: tuple[str, ...]
    max_chars: int
```

### 2.2 `prompts/template.py`

现有模板混用了两种占位：规则 `{no_fabrication}` 与 JSON 字面量 `{"hook": …}`。为**保证字节等价**，替换规则固定为：

1. 先替换显式变量 `{{var}}`（新语法，只在新写的层里用）；
2. 再替换规则 id `{rule_id}`（规则名来自 `RuleSpec`，与现有 `assemble` 完全一致）；
3. 其余花括号**原样保留**（JSON 示例不受影响）。

```python
_RULE_TOKEN = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
def fill(text, *, variables, rules) -> str:
    for name, value in variables.items():
        text = text.replace("{{" + name + "}}", str(value))
    return _RULE_TOKEN.sub(lambda m: rules.get(m.group(1), m.group(0)), text)
```

`lint(text, doc)`：扫描既不是规则 id、也不像 JSON 键的 `{token}`，只告警，不阻断（迁移期靠快照测试把关）。

### 2.3 `prompts/assemble.py`

```python
def render(doc, *, mode="", scope=Scope(), store, variables) -> Rendered:
    used = []
    for layer in doc.layers:
        if layer.applies_modes and mode not in layer.applies_modes:
            continue
        raw = _layer_text(doc, layer, scope, store)
        used.append((layer, raw))
    system_parts = [t for l, t in used if l.cacheable and l.kind is not LayerKind.DYNAMIC]
    user_parts   = [t for l, t in used if l.kind is LayerKind.DYNAMIC]
    system = "\n".join(system_parts).strip()
    user = "\n".join(user_parts).strip()
    return Rendered(system=system, user=user, meta={"layers": [l.id for l,_ in used]})
```

- `_layer_text` 的优先级：`scope（project/mode）` → `global 版本` → `layer.text` 默认；**按层合并**，不整串替换。
- 迁移期每个 `PromptDoc` 只有一两个层（把现有整串塞进 `layer.text`），保证字节一致；之后再拆层。
- 预算裁剪（`prompts/budget.py` 或复用 `flows/budget.py`）只作用于 DYNAMIC 层：先裁旧稿，再裁画面轨，最后裁转写；裁剪必写日志。

### 2.4 `prompts/rules.py`

```python
@dataclass(frozen=True)
class RuleSpec:
    id: str
    text: str
    group: str
    applies_modes: tuple[str, ...] = ()
    surface: Literal["generation", "audit", "both"] = "both"
    enforcement: Literal["deterministic", "llm", "human"] = "deterministic"
    severity: Literal["hard", "soft"] = "soft"
    action: Literal["reject", "rewrite", "annotate"] = "annotate"
    check_id: str = ""

RULES: dict[str, RuleSpec] = {...}          # 由现有 RULE_TEXTS + 分级表生成
def block(group: str, mode: str) -> str:    # 生成侧注入用
    ...
```

迁移期 `RULES[id].text == RULE_TEXTS[id]`，用测试钉死；`prompt_rules.RULE_TEXTS` 改为从 `rules.RULES` 派生，避免两份。

### 2.5 `prompts/store.py`

```python
class PromptStore(Protocol):
    def effective(self, key: str, layer_id: str, scope: Scope) -> str | None: ...

class SettingsStore:            # 只读 dict（引擎侧零 DB 依赖）
class VersionStore:             # 生产实现：查 prompt_versions（infra 适配）
class MemoryStore:              # 测试
```

引擎不再直接读 `settings["prompt.xxx"]`，改传 `SettingsStore`；`llm_prompts.system_override` 保留为兼容薄封装。

### 2.6 `prompts/catalog.py`

```python
DOCS: dict[str, PromptDoc] = {...}   # 12 个入口
def get(key: str) -> PromptDoc
def list_docs() -> list[PromptDoc]
```

登记完整性测试：`catalog` 的 key 集合 == `llm_prompts.SPECS` 的 key 集合 ∪ 新增 5 个隐藏键。

---

## 3. 数据模型与迁移（`029`）

> 现有迁移排到 `028`，所以本批为 `029_prompt_system.sql`。

```sql
-- 方案缺陷 / 指纹 / 提示词版本
ALTER TABLE narration_plans ADD COLUMN defects_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE narration_plans ADD COLUMN fingerprint_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE narration_plans ADD COLUMN prompt_version TEXT NOT NULL DEFAULT '';

-- 提示词版本：同 (key, scope, layer) 只允许一个 active
CREATE TABLE prompt_versions (
  id TEXT PRIMARY KEY,
  key TEXT NOT NULL,
  scope_type TEXT NOT NULL DEFAULT 'global',   -- global | project | mode
  scope_id TEXT NOT NULL DEFAULT '',
  layer_id TEXT NOT NULL DEFAULT '',            -- '' = 整篇（兼容旧覆盖）
  text TEXT NOT NULL,
  base_version_id TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  active INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX prompt_versions_active
  ON prompt_versions(key, scope_type, scope_id, layer_id) WHERE active = 1;
CREATE INDEX prompt_versions_key ON prompt_versions(key, created_at DESC);

-- 规划检查点：断点续跑只补空洞
CREATE TABLE plan_runs (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  project_id TEXT NOT NULL,
  mode TEXT NOT NULL,
  variant_index INTEGER NOT NULL,
  angle_name TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL,                 -- angle_selected|drafted|gated|persisted|failed
  attempts_json TEXT NOT NULL DEFAULT '{}',
  trace_id TEXT NOT NULL DEFAULT '',
  prompt_version TEXT NOT NULL DEFAULT '',
  cost_json TEXT NOT NULL DEFAULT '{}',
  updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX plan_runs_slot ON plan_runs(job_id, mode, variant_index);
```

迁移旧覆盖（同批完成，避免两套读法）：

```sql
INSERT INTO prompt_versions (id, key, scope_type, scope_id, layer_id, text, note, created_at, active)
SELECT lower(hex(randomblob(16))), key, 'global', '', '', value, 'migrated', strftime('%s','now'), 1
FROM settings WHERE key LIKE 'prompt.%';

DELETE FROM settings WHERE key LIKE 'prompt.%';
```

> 迁移前自动备份 `data.db`（现有备份机制已具备）；迁移测试断言"旧键 N 条 → 新版本 N 条 + settings 0 条"。

`repos/plans.py` 改动：

```python
_COLUMNS = (..., "defects_json", "fingerprint_json", "prompt_version")

def create(..., *, defects: list[dict] | None = None,
           fingerprint: dict | None = None, prompt_version: str = "") -> dict
```

---

## 4. 去重与质量：代码落点

### 4.1 `engines/narration/dedup/fingerprint.py`

```python
@dataclass(frozen=True)
class PlanFingerprint:
    anchors: frozenset[str]
    entities: frozenset[str]
    structure: tuple[str, str, str, str]
    head: str

def of_plan(plan: PlanData, *, card: str = "") -> PlanFingerprint
def jaccard(a: frozenset[str], b: frozenset[str]) -> float
```

- 锚点：`f"{episode_id}:{int(start)}-{int(end)}"`（秒取整，容忍 1s 抖动）；
- 实体：从旁白文本抽 `人名/称呼/金额/物件`，复用 `numerals` 与既有实体正则，不新增模型；
- 结构：`(arc, strategy_card, opening_type, ending_type)`；
- 头部：前 12 字归一化。

### 4.2 `engines/narration/dedup/batch.py`

```python
class BatchIndex:
    def add(plan, fp) -> None
    def conflict(fp) -> Conflict | None      # 返回最强冲突项与类型
    def recent(project_id, mode, limit=30)   # 历史窗口
```

冲突类型：`anchor` / `structure` / `head` / `lexical` / `entity`。
`flows/plan_runner` 在**角度阶段**与**落库前**各调一次。

### 4.3 `engines/narration/dedup/intra.py`

```python
def near_duplicate_lines(texts) -> list[tuple[int, int, float]]
def ending_types(texts) -> list[str]          # question|turn|suspense|summary
def info_gain(texts, entities) -> list[bool]
def mechanism_flags(texts) -> dict[str, int]  # 五类信号计数
```

全部纯函数，用 `review_fixtures` 和新增 10 条小样本做表驱动测试。

### 4.4 `engines/narration/quality_policy.py`

```python
@dataclass(frozen=True)
class Policy:
    overlap_max: float = 0.60
    anchor_jaccard: float = 0.50
    entity_jaccard: float = 0.80
    body_dice: float = 0.78
    head_dice: float = 0.82
    intra_sentence: float = 0.80
    max_attempts: Mapping[str, int] = ...
    semantic_rejects: int = 2
    variant_gap_s: float = 3.0
POLICY = Policy()
```

`overlap.py`、`diversity.py`、`flow_writer`、`plan_runner` 改为读 `POLICY`；旧常量保留为 `POLICY.x` 的别名（一个版本后删）。

---

## 5. 流程：阶段图与预算

### 5.1 `flows/budget.py`

```python
@dataclass(frozen=True)
class Budget:
    max_calls: int = 6
    max_tokens: int = 60_000
    deadline_s: float = 1800

class BudgetLedger:
    def reserve(self, estimate: int) -> None      # 超限抛 BudgetExhausted
    def charge(self, usage: Usage | None) -> None # 无 usage 用估算并标 estimated
    def snapshot(self) -> dict
```

### 5.2 `flows/stage.py`

```python
@dataclass(frozen=True)
class StageSpec:
    key: str
    handler: str
    attempts: int = 1
    retry_on: tuple[type[Exception], ...] = ()
    backoff: tuple[float, ...] = ()
    on_exhausted: Literal["fail", "accept_with_notes", "skip"] = "fail"
    checkpoint: bool = False

@dataclass(frozen=True)
class FlowSpec:
    key: str
    stages: tuple[StageSpec, ...]

class StageExecutor:
    def run(self, flow, ctx, initial: dict) -> FlowResult
```

**渐进策略**：第一版三族各只声明一个 `legacy` 阶段（内部直接调现有函数），先把预算、检查点、错误分类跑通；行为和现在逐字节一致。之后再拆 `select_angle / build / write / gate / persist`。

### 5.3 `flows/quality.py`（缺陷采集器）

```python
def collect(plan: PlanData, *, mode: str, settings, retell=None) -> list[dict]:
    """把 audit / copy_audit / retell / intra 的结论统一成 defects。
    {"rule_id","severity","message","location","action"}
    """
```

- 剧本族：直接调 `audit_script(plan.model_dump())`（确定性、便宜，重跑一次不触发 LLM）；
- 逐槽族：用 `plan.narration_texts` 与 `brief` 还原 slots 后调 `review_copy`；
- 复述：用 `_retell_gate` 的返回值，不重复调用；
- **只记录，不改变是否落库**——首版绝不新增硬门禁。

### 5.4 `runtime/` 迁移（纯搬移）

- `api/context.py` → `runtime/context.py`；`gateway` 字段类型改 `GatewayLike | None`（Protocol），去掉对 `api.agent_gateway` 的依赖。
- `api/job_runner.py` → `runtime/jobs.py`。
- 两个旧文件改为 `from dramaclip.runtime.context import AppContext, llm_trace_dir` 的 re-export，附 `__all__`。
- 验收：`python -c "import dramaclip.flows.plan_runner"` 不触发 `dramaclip.api.*`；`rg "from dramaclip.api" service/dramaclip/flows` 为空。

---

## 6. 协议与 UI 接线

### 6.1 `protocol/schemas/prompts.json` 扩展（只增字段/方法）

| 方法 | 入参 | 出参 |
|---|---|---|
| `prompts.list`（兼容） | — | 增加 `layers[]`、`effective`、`version`、`history_count` |
| `prompts.save_layer` | `key, layer_id, text, scope_type?, scope_id?` | `{ok, version_id}` |
| `prompts.history` | `key, scope_type?, scope_id?` | `{versions:[{id,text,note,created_at,active}]}` |
| `prompts.diff` | `from_id, to_id` | `{unified_diff}` |
| `prompts.activate` | `version_id` | `{ok}` |

旧 `prompts.save/reset` 语义不变：`save` = 写 `layer_id=''` 的全局版本；`reset` = 删该 key 全部 active 版本。

### 6.2 桌面端

- 现有提示词卡改为列表 + 详情：**生效文本**（带层来源角标）、历史、diff、恢复默认/回滚；
- 新增只读"质量策略"面板（阈值来自 `quality_policy`，经 `system.health` 或新 `quality.policy` 方法暴露）；
- 方案卡增加"本条成本 / 缺陷数 / 相似度"角标（读 `defects_json`、`cost`）。

---

## 7. 测试矩阵（每项都要能在 CI 单跑）

| 文件 | 覆盖 | 类型 |
|---|---|---|
| `tests/prompts/test_snapshots.py` | 12 个入口 system/user 逐字节 | 快照 |
| `tests/prompts/test_layering.py` | global/project/mode 合并顺序、缺变量报错 | 单测 |
| `tests/prompts/test_catalog.py` | 登记完整、key 与 SPECS 对齐 | 单测 |
| `tests/test_rule_unique.py` | 同一规则只出现一次、同义 Dice ≤0.85 | CI 守卫 |
| `tests/test_rule_coverage.py` | 生成↔审查双向覆盖、无孤儿 check | CI 守卫 |
| `tests/test_quality_policy.py` | 每个阈值有正/反用例 | 参数化 |
| `tests/flows/test_budget.py` | 预估、超限、标注 estimated | 单测 |
| `tests/flows/test_stage.py` | legacy 阶段输出与旧路径一致 | 等价性 |
| `tests/flows/test_quality_collect.py` | audit/copy/retell → defects 映射 | 单测 |
| `tests/engines/test_dedup_intra.py` | 近义句/收尾/增量/机制 10 例 | 表驱动 |
| `tests/engines/test_fingerprint.py` | 对称性、阈值边界、秒取整 | 单测 |
| `tests/infra/test_migration_029.py` | 旧库升级、覆盖迁移条数 | 迁移 |
| `tests/api/test_prompts.py`（扩） | 新 RPC + 旧语义兼容 | API |

Windows 专属用例打 `@pytest.mark.windows`（路径、编码、COM），进 W7 的 CI 子集。

---

## 8. 实施顺序（按可回滚的最小步）

| 步 | 内容 | 改动面 | 回滚 |
|---|---|---|---|
| 1 | 迁移 029 + `plans` 三列 + `create` 参数（默认空） | 新增列/参数，无读方 | 删列不触发（SQLite 可留） |
| 2 | `flows/quality.collect` + `plan_runner` 落库写入 | 只写不读 | 关 `quality.collect` 开关 |
| 3 | `llm_client` usage + trace 头 | 只增字段 | 无需回滚 |
| 4 | `prompts/` 包（catalog 只有 1 个入口：剧本链） | 新增包，旧路径不动 | 切回旧函数 |
| 5 | 逐入口迁移 + 快照全绿 | 每入口一次提交 | 单入口回退 |
| 6 | `quality_policy` 搬移（纯搬，不改值） | 引用替换 | 别名保留 |
| 7 | `dedup/intra` + 批索引（先只记录冲突，不拒） | 旁路 | 开关 |
| 8 | 去重闸门开启（先选题期，后成稿期） | 行为变化 | 阈值放宽/关闸 |
| 9 | `runtime` 搬移 + 反依赖清零 | 纯搬 | re-export 兜底 |
| 10 | `stage/budget` legacy 版 | 执行器替换 | 开关切旧 runner |

---

## 9. 第一天的具体清单（可以直接开工）

1. 写 `029_prompt_system.sql`（三列 + 两张表 + 覆盖迁移）；
2. `repos/plans.py` 扩 `_COLUMNS` 与 `create(...)` 可选参数；
3. `flows/quality.py`：先只接 `audit_script`（剧本族）与 `retell`，逐槽族留 TODO；
4. `flows/plan_runner.py`：`plans_repo.create` 传 `defects`（空列表兜底）；
5. `tests/infra/test_migration_029.py` + `tests/flows/test_quality_collect.py`；
6. 跑 `ruff` / `mypy` / 相关 pytest，出 diff 与测试结果。

> 这六步不改变任何生成行为，只是让"每条方案的缺陷"第一次有了落点。

---

## 10. 边界（明确不做）

- 不把 `prompts` 做成插件系统或远程配置；不做模板语言。
- 不在首版把 `flows` 三族拆成十几个阶段——先 legacy 单阶段跑通预算与检查点。
- 不为去重引入 embedding 模型；先用锚点/实体/结构/3-gram 四件套，够用再谈。
- 不改 `api` 的方法名与既有返回字段；只增不改。
- 不让 `engines` 依赖 `api`/`flows`；`prompts` 不依赖任何业务模块。
