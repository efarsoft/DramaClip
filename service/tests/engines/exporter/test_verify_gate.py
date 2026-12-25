"""交付判据（V 线）：成绩单 → 能不能交。三档结论（过 / 越界 / 未测）与话术都要能复算。

这是 agent 与 CI 唯一的判据入口，所以钉两件事：①阈值只从回执读，脚本里不许有数；
②「未测」不许伪装成通过，也不许和「越界」混成一句。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dramaclip.engines.exporter import verify_gate

#: 脚本在 repo 根 scripts/（测试文件在 service/tests/engines/exporter 四层下）。
REPO = Path(__file__).resolve().parents[4]


def receipt(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "version": 5,
        "checked_at": 1,
        "duration": {"pass": True, "measured_s": 61.0, "budget_s": 60.0, "tolerance_s": 4.8},
        "narration": {"pass": True, "has_audio": True, "expected": "many", "planned_segments": 12,
                      "floor": 2},
        "silence": {"pass": True, "mean_volume_db": -23.4, "threshold_db": -70.0},
        "freeze": {"pass": True, "max_freeze_s": 0.4, "threshold_s": 2.0},
        "loudness": {"status": "measured", "pass": True, "limit_lu": 0.5,
                     "measured_i": -14.1, "target_i": -14.0, "deviation_lu": 0.1},
        "safe_zone": {"pass": True, "reason": ""},
    }
    base.update(overrides)
    return base


def test_all_green_says_can_ship() -> None:
    result = verify_gate.verdict(receipt())
    assert result["ok"] is True
    assert result["failed"] == [] and result["untested"] == []
    assert verify_gate.describe(result)[-1] == "结论：可以交（验过的项目全部在界内）"


def test_one_red_blocks_and_names_measured_vs_threshold() -> None:
    """越界要同时给出实测与阈值——只说「静音没过」等于让人回头自己找数。"""
    result = verify_gate.verdict(
        receipt(silence={"pass": False, "mean_volume_db": -71.2, "threshold_db": -70.0})
    )
    assert result["ok"] is False
    line = next(item for item in result["failed"] if item["item"] == "silence")
    assert "-71.2" in line["detail"] and "-70" in line["detail"]
    assert any(text.startswith("结论：不能交") for text in verify_gate.describe(result))


def test_untested_is_not_a_failure_but_not_a_pass_either() -> None:
    """量不到（缺目标/缺 OCR）：不算越界，但结论必须是「判不了」，不许写通过。"""
    result = verify_gate.verdict(receipt(loudness=None))
    assert result["ok"] is False, "有未测项就不能回「能交」——判不了≠通过"
    assert result["failed"] == []
    assert {item["item"] for item in result["untested"]} == {"loudness"}
    lines = verify_gate.describe(result)
    assert any(text.startswith("未测：响度") for text in lines)
    assert any("未测不算通过" in text for text in lines)
    assert not any(text.startswith("结论：可以交") for text in lines)


def test_safe_zone_advisory_does_not_block_or_count_as_untested() -> None:
    """安全区是劝告项：pass=None 只进 advisories，不影响 ok、不进 untested。"""
    result = verify_gate.verdict(
        receipt(safe_zone={"pass": None, "reason": "字幕带底 0.93 进入平台底部互动区"})
    )
    assert result["ok"] is True, "其余五项全绿时安全区劝告不能让结论变不能交"
    assert result["untested"] == []
    assert [item["item"] for item in result["advisories"]] == ["safe_zone"]
    lines = verify_gate.describe(result)
    assert any(text.startswith("劝告：字幕安全区") for text in lines)
    assert any("不影响交付结论" in text for text in lines)
    assert not any(text.startswith("未测：") for text in lines)


def test_missing_receipt_counts_as_untested() -> None:
    """从未自检：五项硬判全列未测、ok=False（不能拿「没测」当交付）。"""
    result = verify_gate.verdict(None)
    assert result["ok"] is False
    assert len(result["untested"]) == len(verify_gate.WATCHED)
    assert result["advisories"] == []


def test_early_receipt_without_thresholds_still_renders() -> None:
    """老成绩单没有 threshold_*/floor/limit_lu：照实写「—」，不许 KeyError。"""
    result = verify_gate.verdict(receipt(silence={"pass": True, "mean_volume_db": -23.4}))
    line = next(item for item in result["checked"] if item["item"] == "silence")
    assert "—" in line["detail"]


def test_gate_reads_threshold_from_receipt(tmp_path: Path) -> None:
    """阈值换了（回执里写 1.0），判定跟着走——判据不在脚本里。"""
    loose = receipt(loudness={"status": "measured", "pass": True, "limit_lu": 1.0,
                              "measured_i": -14.8, "target_i": -14.0, "deviation_lu": 0.8})
    assert verify_gate.verdict(loose)["ok"] is True
    line = next(
        item["detail"]
        for item in verify_gate.verdict(loose)["checked"]
        if item["item"] == "loudness"
    )
    assert "≤1 LU" in line


@pytest.mark.parametrize("payload", [{"selfcheck": receipt()}, receipt()])
def test_cli_reads_receipt_file(tmp_path: Path, payload: dict[str, object]) -> None:
    """CLI 吃「整条记录」或「只有 selfcheck」两种 JSON 形状，退出码 0。"""
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "verify_export", REPO / "scripts" / "verify_export.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_export"] = module
    spec.loader.exec_module(module)
    receipt_file = tmp_path / "receipt.json"
    receipt_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    assert module.main(["--receipt", str(receipt_file)]) == 0


def test_cli_exit_codes(tmp_path: Path) -> None:
    """1=越界 / 2=判不了（有未测）：三档不许混。"""
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "verify_export_codes", REPO / "scripts" / "verify_export.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_export_codes"] = module
    spec.loader.exec_module(module)
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps(receipt(freeze={"pass": False, "max_freeze_s": 3.2, "threshold_s": 2.0})),
        encoding="utf-8",
    )
    assert module.main(["--receipt", str(bad)]) == 1
    partial = tmp_path / "partial.json"
    partial.write_text(json.dumps(receipt(loudness=None)), encoding="utf-8")
    assert module.main(["--receipt", str(partial)]) == 2
    advisory = tmp_path / "advisory.json"
    advisory.write_text(
        json.dumps(receipt(safe_zone={"pass": None, "reason": "字幕带底进入平台底部互动区"})),
        encoding="utf-8",
    )
    assert module.main(["--receipt", str(advisory)]) == 0, "安全区劝告不影响退出码"
