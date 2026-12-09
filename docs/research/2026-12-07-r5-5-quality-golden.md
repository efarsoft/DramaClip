# R5-5 质量黄金集与漂移门（2026-12-07）

## 1.  frozen 样本

- 版本库夹具：`service/review_fixtures/quality_golden_v1.json`，3 条真实短剧窗口：
  - 《莞城那条街》EP1 00:00–00:50；
  - 《全职妈妈的逆风翻盘》EP1 00:15–00:50；
  - 《全职妈妈的逆风翻盘》EP2 00:00–00:50。
- 参考通道：本机 faster-whisper medium 独立转写 + OCR 交叉校正 + 人工规范化；
  不是人工逐字听写，报告与夹具均明确标注。
- 预测通道：生产库冻结的 Paraformer `episode_analysis` 快照。
- 每条样本保存源签名、WAV SHA-256、参考/预测文本与词界、选段金标与预测。
- 原始 WAV 与未校正 trace 在 `data/eval/r5_5_golden_v1/`（本地证据，不入库）。

## 2. 指标与红基线

| 指标 | 读数 | 绝对阈值 | 判定 |
|---|---:|---:|---|
| CER | 0.0668 | ≤0.05 | fail |
| 词界中位误差 | 0.280s | ≤0.35s | pass |
| 词界 P95 | 1.270s | ≤0.80s | fail |
| 选段 recall@5 | 1.0000 | ≥0.60 | pass |

词界按相同词文本序列匹配块比较，共对齐 351 个词；选段逐样本 Top-5 后宏平均，8/8 命中。
当前质量仍未达标，不通过调整阈值伪装绿灯。

### 2.1 评测口径修正

- 选段 recall 旧实现把三条样本的预测全局截断为 Top-5，造成假红；现改为逐样本 Top-5 后宏平均。
- 生产预测旧夹具混入了窗口外段与时间轴坍缩段；现只保留完整落在冻结窗口内的有效段。
- “大哥：/老板：”是实际呼语，不再被误当说话人标签从预测文本删除。
- 参考文本同步剔除窗口外内容，保证 CER 同口径。

### 2.2 剩余真实缺陷

- 《莞城》EP1：CER 2.59%，主要为“地/的、儿、租/住”等少量识别差异；词界 P95 1.19s。
- 《全职妈妈》EP1：CER 1.60%，主要为“自己”重复；词界 P95 0.56s。
- 《全职妈妈》EP2：CER 15.85%，生产快照漏掉“我能怎么回 / 那你打算怎么办 / 又加 / 我想去看看 / 看什么 / 我跟你去”等句；词界 P95 1.668s。
- EP2 是当前红基线的主要来源，不能靠改参考或阈值消除。

### 2.3 当前生产链补跑（未采纳）

对同一三条 WAV 重跑当前 Paraformer → OCR 融合 → DeepSeek Flash 精炼：

- 精炼 3/3 成功，共 23,467 token（输入 2,947、输出 20,520）。
- 成本估算：空闲 ¥0.084274–¥0.084274，高峰 ¥0.168549（非账单）。
- 结果 CER 0.1224，差于旧冻结生产快照 0.0668，因此不更新预测、不重建更差基线。
- 证据：`data/eval/r5_5_golden_v1/current_refined.json`、`refine_summary.json`、`logs/llm/`。

## 3. 漂移门

- 冻结基线：`service/review_fixtures/quality_baseline_v1.json`。
- `quality_eval.py --check-baseline`：CI 只拦相对冻结基线退化；
  允许的增量为 CER +0.02、词界中位 +0.15s、P95 +0.30s、recall -0.10。
- 基线校验夹具 SHA-256；样本变化必须重新建立基线。
- `quality_eval.py --check`：严格绝对质量门；Release 在打包前执行，当前返回失败，因此会阻断发布，直到 CER/词界达到阈值。
- Windows CI 只跑漂移门；Release 另跑严格门，绝对红基线不再依赖口头人工门。

## 4. 验证

- `tests/tools/test_quality_eval.py`：27 passed。
- 加文档真值：35 passed。
- Ruff、Mypy、`git diff --check`：通过。
- `quality_eval.py --check-baseline`：通过（所有 delta 为 0）。
- `quality_eval.py --check`：按预期失败，证明没有隐瞒红基线。
