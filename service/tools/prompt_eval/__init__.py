"""提示词评测工具包：冻结样本 → 出稿 → 复述 → 盲评 → 结论页。

入口：
    python -m tools.prompt_eval samples --subset fast
    python -m tools.prompt_eval generate --run data/eval/runs/<时间戳>
    python -m tools.prompt_eval retell --run ...
    python -m tools.prompt_eval judge --run ... --judge <配置名>
    python -m tools.prompt_eval report --run ...

纯函数在 `core.py`（配对/聚合/判定线）、`score.py`（独立打分协议）；
读写与模型调用在 `cli.py`。所有产物落在运行目录，不进仓库。
"""

__all__ = ["cli", "core", "score"]
