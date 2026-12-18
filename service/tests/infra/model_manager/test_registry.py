"""registry v2：档位/评级元数据 + 状态探测。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.registry import ModelSpec, builtin_specs


def test_catalog_has_tier_metadata() -> None:
    specs = {spec.model_id: spec for spec in builtin_specs()}
    assert specs["audiocpp-kokoro"].tier == "fast"
    assert specs["audiocpp-moss-asr"].tier == "accurate"
    assert all(1 <= spec.speed <= 5 for spec in specs.values())
    assert all(1 <= spec.quality <= 5 for spec in specs.values())


def test_detect_status_not_installed(tmp_path: Path) -> None:
    spec = builtin_specs()[0]
    status = registry.detect_status(tmp_path / "models", spec)
    assert status["status"] == "not_installed"
    assert status["size_label"] != ""
    assert status["tier"] != ""


def test_detect_status_installed_via_weights(tmp_path: Path) -> None:
    spec = next(s for s in builtin_specs() if s.model_id == "audiocpp-kokoro")
    base = tmp_path / "models" / spec.placement
    base.mkdir(parents=True)
    (base / "model.gguf").write_bytes(b"x")
    status = registry.detect_status(tmp_path / "models", spec)
    assert status["status"] == "installed"


def test_find_returns_none_when_missing(tmp_path: Path) -> None:
    spec = builtin_specs()[0]
    assert registry.find(spec, tmp_path / "models") is None


def test_retired_engines_keep_no_catalog_row() -> None:
    retired = {"faster_whisper", "sensevoice", "paraformer", "fun_asr_nano"}
    assert [spec.model_id for spec in builtin_specs() if spec.engine in retired] == []
    assert "sherpa_melo" not in {spec.engine for spec in builtin_specs()}


def test_requirements_table_has_no_row_for_a_gone_engine() -> None:
    """体检判据表必须与「工厂真能加载本地模型」的引擎一一对应。"""
    from dramaclip.engines.analysis.runtime import supported as asr_supported
    from dramaclip.engines.tts.factory import _MODEL_DIRS
    from dramaclip.infra.model_manager.registry import _is_cloud

    local_tts = {engine for engine, relative in _MODEL_DIRS.items() if relative is not None}
    cloud = {spec.engine for spec in registry.builtin_specs() if _is_cloud(spec)}
    expected = (set(asr_supported()) | local_tts) - cloud
    assert set(registry._REQUIREMENTS) == expected


def test_a_source_less_spec_offers_no_download_source() -> None:
    spec = ModelSpec(
        model_id="manual-only",
        kind="tts",
        engine="audiocpp",
        repo_id="",
        placement="tts/manual-only",
        name="只能手工导入的模型",
    )
    assert spec.sources() == []


def test_required_files_prefers_the_assets_own_list() -> None:
    """资产自带清单优先于引擎级缺省值——同一引擎的不同资产文件名可以不同。"""
    own = next(s for s in builtin_specs() if s.model_id == "audiocpp-moss-asr")
    assert registry.required_files(own) == own.required_files
    assert registry.required_files(own) != registry.requirements("audiocpp")


def test_candidate_is_installed_only_with_companions(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    spec = next(s for s in builtin_specs() if s.model_id == "audiocpp-moss-asr")
    base = models_dir / spec.placement
    base.mkdir(parents=True)
    (base / "model.gguf").write_bytes(b"x")
    assert registry.detect_status(models_dir, spec, size="cached")["status"] == "not_installed"

    for need in registry.required_specs(spec):
        folder = models_dir / need.placement
        folder.mkdir(parents=True)
        (folder / "model.gguf").write_bytes(b"x")
    assert registry.detect_status(models_dir, spec, size="cached")["status"] == "installed"


def test_companion_models_are_hidden_from_the_asset_list(tmp_path: Path) -> None:
    ids = [item["model_id"] for item in registry.list_models(tmp_path / "models")]
    assert "audiocpp-qwen3-aligner" not in ids
    assert "audiocpp-nemotron-diarization" not in ids
    assert "audiocpp-moss-asr" in ids
