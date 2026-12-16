"""注释棘轮：注释与文档字符串里的历史标记只许降不许升，新文件必须为零。

规则见 docs/04-代码质量规约.md「注释规约」。台账在 comment_ratchet.json，
清理后在 service/ 下用 `python -m tools.comment_audit write-ledger` 重写。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import comment_audit as audit

REPO = Path(__file__).resolve().parents[3]


def test_classifier_agrees_with_shared_samples() -> None:
    """与桌面端 commentHygiene 测试共用同一份样本：两侧分类必须一致。"""
    samples = json.loads(
        (REPO / "service" / "tests" / "fixtures" / "comments" / "samples.json").read_text("utf-8")
    )
    wrong = [
        f"{sample['text']!r} 期望 {sample['cls']}，实得 {audit.classify(sample['text'])}"
        for sample in samples
        if audit.classify(sample["text"]) != sample["cls"]
    ]
    assert not wrong, "\n".join(wrong)


def test_scan_python_ignores_strings_and_pragmas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit, "REPO", tmp_path)
    path = tmp_path / "sample.py"
    path.write_text(
        '"""2026-12-16 模块"""\n'
        'TEXT = "2026-12-16"\n'
        "# 2026-12-16 注释\n"
        "VALUE = 1  # noqa: 2026-12-16\n",
        encoding="utf-8",
    )
    report = audit.scan_python(path)
    assert [(hit.line, hit.cls) for hit in report.hits if hit.cls != "CLEAN"] == [
        (1, "DATE"),
        (3, "DATE"),
    ]


def test_scan_python_tolerates_unparseable_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(audit, "REPO", tmp_path)
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n    # 2026-12-16\n", encoding="utf-8")
    report = audit.scan_python(path)
    assert any(hit.line == 2 and hit.cls == "DATE" for hit in report.hits)


def test_only_comments_changed_ignores_docstrings_and_comments() -> None:
    old = '"""old"""\nvalue = 1\n# old\n'
    new = '"""new"""\nvalue = 1\n# new\n'
    assert audit.only_comments_changed(old, new)
    assert not audit.only_comments_changed(old, '"""new"""\nvalue = 2\n')
    assert not audit.only_comments_changed("def broken(:", "def broken(:")


def test_history_markers_only_go_down() -> None:
    files = audit.load_ledger().get("files", {})
    assert isinstance(files, dict)
    current = audit.scores()
    problems: list[str] = []
    for path, score in sorted(current.items()):
        budget = files.get(path)
        if budget is None:
            problems.append(f"新出现 {score} 行历史标记：{path}")
        elif score > budget:
            problems.append(f"{path}：{score} 行，台账 {budget} 行（只许降不许升）")
        elif score < budget:
            problems.append(f"{path}：已降到 {score} 行，请把台账从 {budget} 下调")
    stale = sorted(set(files) - set(current))
    assert not stale, f"台账键已还清账（请删掉死键）：{stale}"
    assert not problems, "\n".join(problems)
