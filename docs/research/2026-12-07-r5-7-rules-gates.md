# R5-7 D 系列规则与门禁（2026-12-07）

## 1. D 系列状态

| 项 | 当前状态 | 本项动作 |
|---|---|---|
| D1 硬门禁范围 | 9 个 hard 检查 / 8 条唯一硬规则 | 只保留机械可判且需整稿重做的规则；元叙述在两个表面出现按一条规则计 |
| D2 覆盖矩阵 | 30 条检查，覆盖缺口全为 0 | 修复 `rule_coverage.py` 对已删除 `PROMPT_QUOTES` 的遗留导入 |
| D3 风格分级 | 钩子空泛形态改为 soft + 需人工 | `STRUCT_HOOK_FACT` 不再硬拒，提示词与快照同步 |
| D4 确定性修复 | 数字、句首元叙述、段内复读已有后处理 | 保留；跨段复读修复失败仍 hard，不削弱既有控制 |
| D5 迁移原则 | 提示词默认与渲染快照锁定 | 更新受本项影响的快照，未改无关提示词 |
| D6 覆盖语义 | 既有分层覆盖 | 不变 |
| D7 平台 CTA | 既有平台发布包 | 不变 |
| D8 流程统一 | 既有执行器与三份配置 | 不变 |
| D9/D10 去重 | 既有创作级去重 | 不变 |
| D11 规则唯一 | 精确/近似重复守卫 | 复跑通过 |

## 2. 硬规则读数

- R5-7 前：10 个 hard 检查、9 条唯一硬规则。
- R5-7 后：9 个 hard 检查、8 条唯一硬规则。
- soft：20 → 21；总检查数 30，不新增规则。
- 覆盖矩阵：有生成无审查 0、审查引用不存在原文 0、无原文锚点 0、注册未进模板 0。

## 3. 误伤抽检门

- 冻结 50 条真实 `status=ready` copy 方案，来自 R5-0 六批与 M0 冻结集；
  覆盖 full/cross/intro/ultra_short 模式。
- 另冻结 1 条从 M0 已接受 `dialogue_narration` 方案的 `plan_data` 还原的 script 样本，
  专门覆盖 `review_script` 与 D3 `STRUCT_HOOK_FACT`。
- 夹具：`service/review_fixtures/rule_false_positive_v1.json` 与
  `service/review_fixtures/rule_false_positive_script_v1.json`。
- 工具：`service/tools/rule_false_positive.py --check`；同时报告 copy/script 覆盖数。
- 读数：script 1 条 hard 误伤 0；D3 由 script 回放与专项回归覆盖。当前 copy 夹具在后续
  `copy_audit` 规则演进后有 26/50 hard 误伤，默认组合门为 fail，需单独处理。
- 证据边界：这是生产已接受方案的自动回放，不等同人工逐条听审；script 样本由已接受
  `plan_data` 还原，也不是原始 LLM JSON 的逐字副本。
- 人工审件：`service/review_fixtures/rule_false_positive_review_packet_v1.md`。
- 签字账：`service/review_fixtures/rule_false_positive_review_v1.json`，当前 50 条全部 `pending`；
  script 自动回归样本不混入人工签字账。
- 签字门：`python tools/rule_false_positive_review.py check`；缺 `reviewer`/`reviewed_at`、待审项、
  非法决策、夹具哈希漂移或人工误伤率 >5% 均不放行。Release 工作流已接入此门。
- 当前状态：script 覆盖已补齐；copy 门在当前规则下仍红；人工签字未完成。不得把 script
  0 误伤写成 copy 门通过，也不得把自动回放写成人工验收通过。

## 4. 回滚纪律

- 硬检查数只降不升，唯一硬规则 ≤8 由测试守卫。
- 误伤率 >5% 或样本不足 50 条时 CI 失败。
- 若后续出现回归，恢复本项改动的 severity、提示词与快照；不得用放宽阈值掩盖退化。

## 5. 验证

- R5-7 与签字门定向：117 passed。
- `rule_coverage --strict`：通过。
- `rule_false_positive.py --check`：script 样本 0 硬误伤；默认组合门因 copy 26/50 误伤失败。
- `tests/tools/test_rule_false_positive.py`：7 passed，覆盖 D3 soft、混合夹具计数与真实 script 夹具。
- Ruff、Mypy、`git diff --check`：通过。
- 最终 `npm run test:core`：8/8。通过项为前端 lint、typecheck、core tests、skill links、
  文档引用、service Ruff、service Mypy、service core tests。
- 修复记录：拆分 `analysis.py`/`models.py`/`export.py`/`flows/narration.py` 超帽职责，
  补 Nano 许可台账与 `narration.set_cta` 池分类，增强 `worksDetail` 两条测试的等待；
  未放宽行帽棘轮，也未修改并行改动的业务语义。
