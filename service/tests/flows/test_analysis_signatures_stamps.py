"""语义 stamp 与画面 stamp 分段判据：谁变了谁补跑，别的不陪跑。"""

from __future__ import annotations

from dramaclip.flows import analysis_signatures as sig


class _FakeCtx:
    """_raw_signature 被 monkeypatch 后不会触到真实文件，ctx 只带空设置占位。"""

    settings: dict = {}


def test_vision_stamp_follows_quality(monkeypatch) -> None:
    assert sig._vision_stamp({"vision.quality": "full"}).startswith("16x640-")
    assert sig._vision_stamp({"vision.quality": "fast"}).startswith("8x448-")
    assert sig._vision_stamp({"vision.quality": "off"}) == "off"
    assert sig._vision_stamp({}).startswith("16x640-")


def test_quality_change_does_not_disturb_semantic(monkeypatch) -> None:
    """画面档位变了：_vision_stale 真、_semantic_stale 假——语义层不陪跑。"""
    monkeypatch.setattr(sig, "_raw_signature", lambda ctx, ep: "RAW")
    monkeypatch.setattr(sig, "_llm_stamp", lambda settings: "abc")
    monkeypatch.setattr(sig, "_vision_stamp", lambda settings: "16x640")
    ctx = _FakeCtx()
    row_fast = {"source_signature": "RAW|abc|8x448"}
    assert sig._vision_stale(ctx, row_fast)
    assert not sig._semantic_stale(ctx, row_fast)


def test_legacy_two_segment_rows_do_not_rerun_vision(monkeypatch) -> None:
    """两段式签名（画面 stamp 上线前的存量）不触发画面重算：那些帧产自默认完整档。"""
    monkeypatch.setattr(sig, "_raw_signature", lambda ctx, ep: "RAW")
    monkeypatch.setattr(sig, "_llm_stamp", lambda settings: "abc")
    monkeypatch.setattr(sig, "_vision_stamp", lambda settings: "16x640")
    ctx = _FakeCtx()
    assert not sig._vision_stale(ctx, {"source_signature": "RAW|abc"})


def test_pre_stamp_rows_rerun_semantic_once(monkeypatch) -> None:
    """无 stamp 段的单段旧库：语义层按当前配置补跑一次（沿既有口径）。"""
    monkeypatch.setattr(sig, "_raw_signature", lambda ctx, ep: "RAW")
    monkeypatch.setattr(sig, "_llm_stamp", lambda settings: "abc")
    monkeypatch.setattr(sig, "_vision_stamp", lambda settings: "16x640")
    ctx = _FakeCtx()
    assert sig._semantic_stale(ctx, {"source_signature": "RAW"})
    assert not sig._semantic_stale(ctx, {"source_signature": "RAW|abc"})


def test_vision_stamp_includes_engine_identity() -> None:
    local = sig._vision_stamp({
        "vision.quality": "full",
        "vision.model": "qwen3-vl-4b",
    })
    other_model = sig._vision_stamp({
        "vision.quality": "full",
        "vision.model": "qwen3-vl-8b",
    })
    cloud = sig._vision_stamp({
        "vision.quality": "full",
        "vision.cloud": "1",
        "vision.cloud_base_url": "https://example.invalid/v1",
        "vision.cloud_model": "qwen3-vl-plus",
    })

    assert local.startswith("16x640-")
    assert local != other_model
    assert cloud.startswith("16x640-")
    assert cloud != local
    assert sig._vision_stamp({"vision.quality": "off"}) == "off"


def test_source_change_masks_both_stamps(monkeypatch) -> None:
    """源变了：两个 stamp 判据都让位给源失效——那是整集重算的事。"""
    monkeypatch.setattr(sig, "_raw_signature", lambda ctx, ep: "RAW2")
    monkeypatch.setattr(sig, "_llm_stamp", lambda settings: "abc")
    monkeypatch.setattr(sig, "_vision_stamp", lambda settings: "16x640")
    ctx = _FakeCtx()
    row = {"source_signature": "RAW|abc|8x448"}
    assert not sig._semantic_stale(ctx, row)
    assert not sig._vision_stale(ctx, row)
