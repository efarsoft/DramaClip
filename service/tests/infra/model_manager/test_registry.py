"""registry v2：档位/评级元数据 + 状态探测。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.registry import ModelSpec, builtin_specs

#: 四档 whisper 上游仓库的文件清单（2026-12-08 逐仓量自官方仓与 ModelScope 镜像，两源
#: 同形；镜像另多一个平台自带的 configuration.json）。判据里出现清单之外的文件名，新用户
#: 下完就永远过不了体检——large-v3 被要求 vocabulary.txt（它带的是 .json）是这么来的。
_UPSTREAM_WHISPER_FILES = {
    "faster-whisper-base": {"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"},
    "faster-whisper-small": {"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"},
    "faster-whisper-medium": {"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"},
    "faster-whisper-large-v3": {
        "config.json",
        "model.bin",
        "preprocessor_config.json",
        "tokenizer.json",
        "vocabulary.json",
    },
}


def test_catalog_has_tier_metadata() -> None:
    specs = {spec.model_id: spec for spec in builtin_specs()}
    assert specs["faster-whisper-base"].tier == "fast"
    assert specs["faster-whisper-small"].tier == "balanced"
    assert specs["faster-whisper-large-v3"].tier == "accurate"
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


def test_dropped_engine_keeps_no_catalog_row() -> None:
    """撤下的引擎不能留一行在清单里：留了就是资产库上一行永远点不动下载的「缺模型」。"""
    assert [spec.model_id for spec in builtin_specs() if spec.engine == "sherpa_melo"] == []


def test_requirements_table_has_no_row_for_a_gone_engine() -> None:
    """体检判据表必须与「工厂真能加载本地模型」的引擎一一对应。

    撤引擎时漏删这里一行：那行永远匹配不到任何资产，是死配置。
    加引擎时漏配这里一行：``requirements()`` 对查不到的引擎交空表，体检的
    「必需文件」一项就没有东西可查——零判据等于永远通过，就绪成了白送的。
    """
    from dramaclip.engines.analysis.runtime import supported as asr_supported
    from dramaclip.engines.tts.factory import _MODEL_DIRS
    from dramaclip.infra.model_manager.registry import _is_cloud

    local_tts = {engine for engine, relative in _MODEL_DIRS.items() if relative is not None}
    # 云端引擎（无本地资产）按设计不进必需文件表——判据只管「本地要加载文件」的引擎
    cloud = {
        spec.engine
        for spec in registry.builtin_specs()
        if _is_cloud(spec)
    }
    # fun_asr_nano 是独立精修通道：走 llama-funasr 二进制，不构建 AsrEngine，因此不在
    # runtime.supported() 里；但它有真实本地资产，必需文件表必须为它留一行。
    standalone = {"fun_asr_nano"}
    expected = (set(asr_supported()) | local_tts | standalone) - cloud
    assert set(registry._REQUIREMENTS) == expected


def test_a_source_less_spec_offers_no_download_source() -> None:
    """空 ``repo_id`` 的登记项必须交出空表：让调用方明确拒绝，而不是拼个不存在的 URL。

    清单里如今没有这种行（原先是 sherpa-melo-zh），所以判据按类型本身验，
    等下一只「只能手工导入」的资产登记进来时它照得住。
    """
    spec = ModelSpec(
        model_id="manual-only",
        kind="tts",
        engine="audiocpp",
        repo_id="",
        placement="tts/manual-only",
        name="只能手工导入的模型",
    )
    assert spec.sources() == []


@pytest.mark.parametrize("model_id", sorted(_UPSTREAM_WHISPER_FILES))
def test_required_files_are_all_shipped_upstream(model_id: str) -> None:
    """必需文件必须是上游真发的：判据里有上游没有的文件，下载完成后永远过不了体检，
    界面上显示不完整、选不了生效。"""
    spec = next(s for s in builtin_specs() if s.model_id == model_id)
    assert set(registry.required_files(spec)) <= _UPSTREAM_WHISPER_FILES[model_id]


def test_required_files_prefers_the_assets_own_list() -> None:
    """资产自带清单优先于引擎级缺省值——同一引擎的不同资产文件名可以不同。"""
    own = next(s for s in builtin_specs() if s.model_id == "faster-whisper-large-v3")
    shared = next(s for s in builtin_specs() if s.model_id == "faster-whisper-medium")
    assert "vocabulary.json" in registry.required_files(own)
    assert registry.required_files(shared) == registry.requirements("faster_whisper")

