r"""只读参数台：把当前生效的剪辑阈值打成 Markdown 表（始终与代码同步）。

用法（仓库根）：
    .venv\Scripts\python.exe scripts\params_sheet.py
    .venv\Scripts\python.exe scripts\params_sheet.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "service"
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))


def main() -> int:
    parser = argparse.ArgumentParser(description="打印当前生效的剪辑阈值清单")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    from dramaclip.engines.narration import params

    rows = params.current_params()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(params.format_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())