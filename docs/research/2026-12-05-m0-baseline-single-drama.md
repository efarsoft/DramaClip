# M0 冻结基线·首批三批读数（2026-12-05，B2）

> 口径：`data/eval/baseline/summary.json`（tier=baseline，三批 run.json 为证据链）。
> 工具链：`tools.eval_plan run`（B1 元数据机制自动落盘）+ 手工聚合。
> 结论边界：本文件只报告这批读数与口径偏离，不写跨项目规律（claim 层未达）。

## 1. 冻结口径

| 项 | 值 |
|---|---|
| 模型 | deepseek-flash（api.deepseek.com，engine_configs 启用配置） |
| prompt_hash | `6680a281f19fdec2`（三批一致） |
| input_hash | `0fba673de0dedc77`（三批一致，含冻结角度文件字节） |
| 项目 | 莞城那条街（done 15 集，全量参与） |
| 模式 × K | full_narration + cross_narration × 3 |
| 裁判 | 双裁（judge2 温度 0.3） |
| 批次数 | 3（约 9 分钟/批，串行） |

## 2. 核心读数（n=18 方案）

| 读数 | 值 |
|---|---|
| 复述通过率（裁判1） | **16/18 = 88.9%** |
| 复述通过率（裁判2） | 14/18 = 77.8% |
| 严格双裁通过 | **13/18 = 72.2%** |
| 单方案 token（均值） | **24,999**（逐批 25,290 / 19,799 / 29,907） |
| 总 token | 449,981 |
| 落库缺陷 | 0/18（defects_json 全空，24/24 ready） |
| 失败阶段 | 无失败方案 |

逐批 pass@1（裁判1）：b1 4/6、b2 6/6、b3 6/6。b1 明显低于后两批——同一冻结口径下批间波动存在，正是"重复多批"要暴露的量。

## 3. 口径偏离与疑点（如实记录）

1. **单剧**：B2 原定两部剧各 10 集；库内只有一部 done=15 的剧。已按单剧多批执行，第二部剧入库后需补跑同口径批。
2. **overlap_max 逐位相同**：四批同 variant 的 overlap 值完全一致，与 text_sha 全异（18 份文本互不相同）矛盾——口径待查，本报告不据此下结论。
3. **批内 6 < 18**：B1 的 baseline 硬校验按批设计，各批自标 smoke 是设计内行为；tier=baseline 由聚合文件承载并附三批 run 证据。
4. **硬违反读数的局限**：内联审计 hard 失败会带规则原句重掷，成功重掷不留 defect 记录——"0 落库缺陷"≠"零硬违反"，只是"无落库缺陷"。

## 4. 复现

```
python -m tools.eval_plan run \
  --db data/eval/baseline/b1/data.db \
  --project 99321d511d334828824d8b727cd38e11 \
  --modes full_narration,cross_narration --k 3 --judges 2 \
  --angles data/eval/baseline/b1/out/angles.json \
  --out <新批目录>
```

库副本含 secrets.key（均在 git 忽略的 data/ 内）；密钥经生产同一条解密链装配，不落日志。
