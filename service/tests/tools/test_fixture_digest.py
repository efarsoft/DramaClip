"""夹具校验值：换行无关、内容敏感；账上记的校验值必须与仓库里的夹具对得上。

2026-12-08 实锤：基线与签字账记的是本机 CRLF 文件的原始字节哈希，干净检出是 LF，
两道门在 CI 上必红、在写出夹具的机器上永远复现不出来——所以「账实相符」这条
必须在真实夹具上断言，CI 的检出形态才是它的主场。
"""

from __future__ import annotations

import json
from pathlib import Path

from tools.fixture_digest import fixture_digest

_FIXTURES = Path(__file__).resolve().parents[2] / "review_fixtures"


def test_digest_ignores_line_endings_but_sees_content(tmp_path: Path) -> None:
    text = '{"note": "中文",\n "samples": [1, 2]}'
    lf = tmp_path / "lf.json"
    crlf = tmp_path / "crlf.json"
    lf.write_bytes(text.encode("utf-8"))
    crlf.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    assert fixture_digest(lf) == fixture_digest(crlf)

    changed = tmp_path / "changed.json"
    changed.write_bytes(text.replace("中文", "中闻").encode("utf-8"))
    assert fixture_digest(changed) != fixture_digest(lf)


def test_recorded_hashes_match_the_fixtures_in_the_repo() -> None:
    golden = _FIXTURES / "quality_golden_v1.json"
    baseline = json.loads((_FIXTURES / "quality_baseline_v1.json").read_text(encoding="utf-8"))
    assert baseline["fixture_sha256"] == fixture_digest(golden)

    accepted = _FIXTURES / "rule_false_positive_v1.json"
    ledger = json.loads(
        (_FIXTURES / "rule_false_positive_review_v1.json").read_text(encoding="utf-8")
    )
    assert ledger["fixture_sha256"] == fixture_digest(accepted)

    packet = (_FIXTURES / "rule_false_positive_review_packet_v1.md").read_text(encoding="utf-8")
    assert fixture_digest(accepted) in packet
