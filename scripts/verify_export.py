"""成片交付判定（0.2.8 V 线）：读一条成片的成绩单，越界非零退出。

给 agent 与 CI 用的**唯一**判据入口：阈值一律来自成绩单（`tolerance_s` /
`threshold_db` / `threshold_s` / `floor` / `limit_lu`），本脚本一个数都不写死——
改阈值只改服务端 `selfcheck`，这里不跟版本。

用法（两种取数方式，二选一）：

  # 直接读桌面端的库（只读打开，不动用户的写连接）
  python scripts/verify_export.py --db data/data.db --export-id <export_id>

  # 或者喂一份回执 JSON（export.list 里某条记录的 selfcheck 字段，或整条记录）
  python scripts/verify_export.py --receipt receipt.json

退出码（三档，别把「测不出」读成「没过」）：
  0 = 五项硬判全部在界内，且没有未测项（安全区劝告不影响退出码）
  1 = 有项目越界（真失败），或这条成片从未自检
  2 = 没有越界但有「未测」：判不了，不许当成通过；也可能是取不到成绩单（库/记录/文件有问题）

输出是自述语气：验了什么、哪项没过（带实测与阈值）、哪项没测、哪些劝告、能不能交。
安全区是劝告项（遮罩为推断值、字幕跟随源字幕带）——只提示，不进未测也不改退出码。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "service"))

from dramaclip.engines.exporter import verify_gate  # noqa: E402


def _from_db(db_path: Path, export_id: str) -> dict[str, object] | None:
    if not db_path.is_file():
        return None
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, status, output_path, selfcheck FROM export_jobs WHERE id = ?",
            (export_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return _unpack(dict(row))


def _from_receipt(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "selfcheck" in data:
        inner = data.get("selfcheck")
        if isinstance(inner, str):
            return _unpack({**data, "selfcheck": inner})
        return {
            "id": data.get("id") or data.get("export_id") or "",
            "status": data.get("status") or "",
            "selfcheck": inner,
        }
    if isinstance(data, str):
        return _unpack({"selfcheck": data})
    return {"id": "", "status": "", "selfcheck": data}


def _unpack(row: dict[str, object]) -> dict[str, object]:
    """selfcheck 在库里是 JSON 文本；解析失败按「没有成绩单」处理（不猜）。"""
    raw = row.get("selfcheck")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    return {"id": row.get("id") or "", "status": row.get("status") or "", "selfcheck": raw}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="成片交付判定（读成绩单，不重算）")
    parser.add_argument("--db", help="data.db 路径（与 --export-id 一起用）")
    parser.add_argument("--export-id", help="要判定的成片 id")
    parser.add_argument("--receipt", help="回执 JSON（selfcheck 字段或整条记录）")
    args = parser.parse_args(argv)

    if args.receipt:
        record = _from_receipt(Path(args.receipt))
        source = f"回执 {args.receipt}"
    elif args.db and args.export_id:
        record = _from_db(Path(args.db), args.export_id)
        source = f"{args.db} 里的 {args.export_id}"
    else:
        parser.error("要么给 --db 与 --export-id，要么给 --receipt")
        return 2

    if record is None:
        print(f"取不到成绩单：{source}（库/记录不存在，或文件读不了）")
        return 2

    selfcheck = record.get("selfcheck")
    if not isinstance(selfcheck, dict):
        print(f"这条成片还没有成绩单：{source}——先跑「补测此片」（export.selfcheck）")
        return 1

    result = verify_gate.verdict(selfcheck)
    print(f"成片：{record.get('id') or source}")
    for line in verify_gate.describe(result):
        print(line)
    if result["failed"]:
        return 1
    return 2 if result["untested"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
