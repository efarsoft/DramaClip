"""转场音效素材定位（0.2.8 E2）：随包两段、缺了就说缺，不拿别的顶替。

素材是 `tools/make_sfx.py` 自己合成的（没有第三方权利），所以这里的门禁不是
许可而是**体积与在盘**：随包的东西必须真的在包里，且别悄悄长胖。
"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.sfx import assets as sfx_assets

#: 随包素材总预算：方案写「随包 <1MB」。
_BUDGET_BYTES = 1024 * 1024


def test_repo_ships_both_assets_within_budget() -> None:
    missing = sfx_assets.missing_kinds()
    assert missing == [], f"随包素材缺失：{missing}"
    total = sum(
        (sfx_assets.assets_dir() / name).stat().st_size
        for name in ("whoosh.wav", "ding.wav")
    )
    assert total < _BUDGET_BYTES, f"两段素材 {total} 字节，超出随包预算"
    assert sfx_assets.available() is True


def test_missing_asset_reports_the_kind_instead_of_borrowing_one(tmp_path: Path) -> None:
    """缺 ding 时只有 cta 报缺：open/cue 的 whoosh 还在，不许顺手顶上。"""
    (tmp_path / "whoosh.wav").write_bytes(b"whoosh")
    assert sfx_assets.missing_kinds(tmp_path) == ["cta"]
    assert sfx_assets.asset_path("cta", tmp_path) is None
    assert sfx_assets.asset_path("open", tmp_path) == tmp_path / "whoosh.wav"
    assert sfx_assets.available(tmp_path) is False


def test_unknown_kind_returns_none(tmp_path: Path) -> None:
    assert sfx_assets.asset_path("explosion", tmp_path) is None
