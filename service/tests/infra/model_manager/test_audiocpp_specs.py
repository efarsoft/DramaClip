"""audio.cpp GGUF 模型包登记：双源、白名单、落盘布局与体检/发现口径一致。"""

from __future__ import annotations

from pathlib import Path

from dramaclip.engines.tts import audiocpp_runtime
from dramaclip.engines.tts.factory import model_dir
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.infra.model_manager.registry import ModelSpec, builtin_specs

_EXPECTED = {
    "audiocpp-indextts2": ("index_tts2", "IndexTTS2.5-GGUF/index-tts2_5-f16.gguf"),
    "audiocpp-qwen3-tts": (
        "qwen3_tts",
        "Qwen3-TTS-12Hz-1.7B-Base-GGUF/qwen3-tts-12hz-1.7b-base-bf16.gguf",
    ),
    "audiocpp-kokoro": ("kokoro_tts", "Kokoro-82M-GGUF/kokoro-82m-bf16.gguf"),
    "audiocpp-cosyvoice3": ("cosyvoice3", "CosyVoice3-GGUF/cosyvoice3-f32.gguf"),
    "audiocpp-ming3-tts": ("ming3_tts", "ming-3.0-tts-0.5b-bf16.gguf"),
    "audiocpp-voxcpm2": ("voxcpm2", "VoxCPM2-GGUF/voxcpm2-q8_0.gguf"),
    "audiocpp-moss-tts-local": (
        "moss_tts_local",
        "MOSS-TTS-Local-v1.5-GGUF/moss-tts-local-v1.5-q8_0.gguf",
    ),
    "audiocpp-fireredtts3": (
        "fireredtts3",
        "FireRedTTS3-Instruct-GGUF/fireredtts3-instruct-q8_0.gguf",
    ),
    "audiocpp-dots-tts": (
        "dots_tts",
        "DotTTS-MF-GGUF/dots-tts-mf-q8_0.gguf",
    ),
}


def _spec(model_id: str) -> ModelSpec:
    found = [s for s in builtin_specs() if s.model_id == model_id]
    assert len(found) == 1, f"{model_id} 应恰好在册一条"
    return found[0]


def test_all_tts_families_registered_under_audiocpp() -> None:
    specs = [s for s in builtin_specs() if s.engine == "audiocpp" and s.kind == "tts"]
    assert {s.model_id for s in specs} == set(_EXPECTED)
    assert all(not s.required for s in specs)
    for model_id, (family, rel) in _EXPECTED.items():
        spec = _spec(model_id)
        assert spec.placement == f"tts/audiocpp/{family}"
        assert spec.download_files == (rel,)
        assert spec.required_files == (rel,)


def test_ace_step_registered_under_music() -> None:
    spec = _spec("audiocpp-ace-step")
    assert spec.kind == "music" and spec.engine == "audiocpp" and spec.required is True
    rel = "ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-q8_0.gguf"
    assert spec.placement == "music/audiocpp/ace_step"
    assert spec.download_files == (rel,)
    assert spec.required_files == (rel,)
    assert spec.sources() == [
        ("modelscope", "audio-cpp/audio.cpp-gguf"),
        ("hf_mirror", "audio-cpp/audio.cpp-gguf"),
        ("huggingface", "audio-cpp/audio.cpp-gguf"),
    ]


def test_ace_step_bf16_registered_as_optional_alternative() -> None:
    spec = _spec("audiocpp-ace-step-bf16")
    assert spec.kind == "music" and spec.engine == "audiocpp" and spec.required is False
    rel = "ACE-Step1.5-GGUF/turbo/ace-step-1.5-turbo-bf16.gguf"
    assert spec.placement == "music/audiocpp/ace_step_bf16"
    assert spec.download_files == (rel,)
    assert spec.required_files == (rel,)
    assert spec.size_label == "~9.4GB"
    assert [kind for kind, _repo in spec.sources()] == [
        "modelscope",
        "hf_mirror",
        "huggingface",
    ]


def test_dual_source_modelscope_first() -> None:
    for model_id in _EXPECTED:
        spec = _spec(model_id)
        assert spec.sources() == [
            ("modelscope", spec.ms_repo),
            ("hf_mirror", spec.repo_id),
            ("huggingface", spec.repo_id),
        ], model_id
        assert spec.ms_repo == spec.repo_id, model_id


def test_allowlist_only_keeps_registered_gguf() -> None:
    spec = _spec("audiocpp-indextts2")
    rel = spec.download_files[0]
    files = [
        (rel, 4547359840, "0" * 64, ""),
        ("IndexTTS2.5-GGUF/index-tts2_5-q8_0.gguf", 3502960096, "1" * 64, ""),
        ("Kokoro-82M-GGUF/kokoro-82m-bf16.gguf", 211956384, "2" * 64, ""),
    ]
    picked = downloader._apply_download_allowlist(spec, files)
    assert [item[0] for item in picked] == [rel]
    with_missing = [item for item in files if item[0] != rel]
    try:
        downloader._apply_download_allowlist(spec, with_missing)
    except RuntimeError as exc:
        assert rel in str(exc)
    else:
        raise AssertionError("白名单文件不在仓库里时必须当场失败")


def test_landing_layout_matches_engine_discovery(tmp_path: Path) -> None:
    models = tmp_path / "models"
    for model_id, (family, rel) in _EXPECTED.items():
        spec = _spec(model_id)
        dest = downloader._dest(models, spec, rel)
        assert dest == models / spec.placement / rel
        assert dest.is_relative_to(models / "tts" / "audiocpp" / family)
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"GGUF")
        discovered = audiocpp_runtime.discover_models(model_dir(models, "audiocpp"))
        assert discovered[family] == dest


def test_detect_status_and_verify_on_landed_file(tmp_path: Path) -> None:
    models = tmp_path / "models"
    for model_id, (_family, rel) in _EXPECTED.items():
        spec = _spec(model_id)
        assert registry.detect_status(models, spec)["status"] == "not_installed"
        dest = downloader._dest(models, spec, rel)
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"GGUF")
        assert registry.detect_status(models, spec)["status"] == "installed"
        assert registry.missing_requirements(models / spec.placement, spec.required_files) == []
        report = registry.verify(models, spec)
        assert report["ok"] is True, (model_id, report)


def test_engine_requirement_holds_for_flat_and_repo_subdir(tmp_path: Path) -> None:
    required = registry.requirements("audiocpp")
    assert required == ("*/*.gguf",)
    root = tmp_path / "index_tts2"
    root.mkdir()
    assert registry.missing_requirements(root, required) == ["*/*.gguf"]
    nested = root / "IndexTTS2.5-GGUF"
    nested.mkdir()
    (nested / "index-tts2_5-f16.gguf").write_bytes(b"GGUF")
    assert registry.missing_requirements(root, required) == []


def test_download_parts_adds_only_the_missing_companions(tmp_path: Path) -> None:
    """下载候选时把还没落盘的伴随模型一并下；伴随模型已在盘上就不再下，伴着自己不单独下。"""
    models_dir = tmp_path / "models"
    spec = downloader.spec_by_id("audiocpp-moss-asr")
    assert spec is not None
    assert [part.model_id for part in downloader.download_parts(spec, models_dir)] == [
        "audiocpp-moss-asr",
        "audiocpp-qwen3-aligner",
    ]
    need = downloader.spec_by_id("audiocpp-qwen3-aligner")
    assert need is not None
    folder = models_dir / need.placement
    folder.mkdir(parents=True)
    (folder / "weights.gguf").write_bytes(b"GGUF")
    assert [part.model_id for part in downloader.download_parts(spec, models_dir)] == [
        "audiocpp-moss-asr"
    ]
    assert [part.model_id for part in downloader.download_parts(need, models_dir)] == [
        "audiocpp-qwen3-aligner"
    ]


def test_every_asr_candidate_lists_modelscope_first() -> None:
    """有 ModelScope 镜像的识别候选与伴随模型一律 ModelScope 优先；HF 独有项自动从 hf_mirror 起。"""
    checked = 0
    hf_only: set[str] = set()
    for spec in builtin_specs():
        if spec.kind != "asr" or spec.engine != "audiocpp" or not spec.repo_id:
            continue
        checked += 1
        if not spec.ms_repo:
            hf_only.add(spec.model_id)
            assert downloader.source_chain("auto", spec)[0][0] == "hf_mirror", spec.model_id
            continue
        assert spec.sources()[0] == ("modelscope", spec.ms_repo), spec.model_id
        assert downloader.source_chain("auto", spec)[0][0] == "modelscope", spec.model_id
        assert downloader.source_chain("hf_mirror", spec)[0][0] == "hf_mirror", spec.model_id
    assert hf_only == set()
    assert checked >= 8


def test_whisper_candidate_uses_modelscope_mirror_and_reuses_diarization_companion(
    tmp_path: Path,
) -> None:
    spec = _spec("audiocpp-whisper-large-v3-turbo")
    assert spec.placement == "asr/audiocpp/whisper_large_v3_turbo"
    assert spec.requires == ("audiocpp-nemotron-diarization",)
    assert spec.ms_files == ("whisper-large-v3-turbo-q8_0.gguf",)
    assert spec.sources() == [
        ("modelscope", "efarsoft/whisper-large-v3-turbo-audiocpp-gguf"),
        ("hf_mirror", "amx-community/whisper-large-v3-turbo-GGUF"),
        ("huggingface", "amx-community/whisper-large-v3-turbo-GGUF"),
    ]
    assert audiocpp_runtime.ASR_DIRS["whisper_large_v3_turbo"] == ("crisperwhisper", "asr")
    models_dir = tmp_path / "models"
    assert [part.model_id for part in downloader.download_parts(spec, models_dir)] == [
        "audiocpp-whisper-large-v3-turbo",
        "audiocpp-nemotron-diarization",
    ]
    dest = downloader._dest(models_dir, spec, spec.download_files[0])
    assert dest == models_dir / spec.placement / "whisper-large-v3-turbo-q8_0.gguf"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"GGUF")
    assert registry.detect_status(models_dir, spec)["status"] == "not_installed", (
        "缺分离伴随不算装齐"
    )
    companion = downloader._dest(
        models_dir,
        _spec("audiocpp-nemotron-diarization"),
        "nemotron-3-diarization-q8_0.gguf",
    )
    companion.parent.mkdir(parents=True, exist_ok=True)
    companion.write_bytes(b"GGUF")
    assert registry.detect_status(models_dir, spec)["status"] == "installed"
    assert registry.verify(models_dir, spec)["ok"] is True


def test_modelscope_mirror_may_use_a_different_file_name(tmp_path: Path) -> None:
    """SenseVoice 两个源的文件名不同：按源取各自己的白名单；落盘任一名字都算必需文件齐全。"""
    spec = _spec("audiocpp-sensevoice-asr")
    assert spec.ms_files == ("sensevoice-small-q8.gguf",)
    assert spec.download_files == ("sensevoice-small-q8-audiocpp-v1.gguf",)
    assert registry.required_files(spec) == ("sensevoice-small-q8*.gguf",)
    ms_files = [(spec.ms_files[0], 254208320, "0" * 64, "")]
    picked = downloader._apply_download_allowlist(spec, ms_files, wanted_files=spec.ms_files)
    assert [item[0] for item in picked] == [spec.ms_files[0]]
    hf_files = [(spec.download_files[0], 254211200, "1" * 64, "")]
    picked = downloader._apply_download_allowlist(spec, hf_files)
    assert [item[0] for item in picked] == [spec.download_files[0]]
    required = registry.required_files(spec)
    for name in (spec.ms_files[0], spec.download_files[0]):
        folder = tmp_path / name
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"GGUF")
        assert registry.missing_requirements(folder, required) == [], name
