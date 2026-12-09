"""配乐 worker 不许上游在进程内联网下载模型。

上游（钉死版本）的 initialize_service 开头按「主模型四件套」判在场——acestep-v15-turbo、
vae、Qwen3-Embedding-0.6B、acestep-5Hz-lm-1.7B——缺任何一个就整仓联网下载（数 GB，界面上
没有进度，国内走 ModelScope），下不动就判装载失败。我方只让用户下 DiT(SFT)/VAE/文本编码器
三件套，turbo 与 1.7B LM 生成时根本不装载；照上游预检逻辑写的替身实锤：三件套下齐后首次
生成会先去下载（2026-12-09 对照钉死版本源码逐行核对）。这里钉住：三件套齐 → 装载成功且
零下载；缺件 → 如实指路、仍零下载；上游换了预检接口 → 拒绝启动而不是放行下载。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from dramaclip.engines.music.workers import acestep_worker

# 上游预检模块的实名（worker 按这个名字导入并换掉其中的函数）
PRECHECK = "acestep.core.generation.handler.init_service_downloads"
# 上游 model_downloader.MAIN_MODEL_COMPONENTS：主模型四件套，缺一即触发整仓下载
MAIN_MODEL_COMPONENTS = ("acestep-v15-turbo", "vae", "Qwen3-Embedding-0.6B", "acestep-5Hz-lm-1.7B")
# 注册名 → 上游认的权重文件名（足够让「在场判据」给出真值）
WEIGHTS = {
    "acestep-v15-sft": "model.safetensors",
    "vae": "diffusion_pytorch_model.safetensors",
    "Qwen3-Embedding-0.6B": "model.safetensors",
}


def _contains_model_weights(path: Path) -> bool:
    return path.is_dir() and any(
        item.is_file() for item in path.iterdir() if item.suffix == ".safetensors"
    )


class _Upstream:
    """替身上游的状态：三件套落在哪、上游被要求联网下载了几次。"""

    def __init__(self, checkpoints: Path) -> None:
        self.checkpoints = checkpoints
        self.downloads: list[str] = []
        # 上游原装的「主模型在场」判据（worker 换掉之前留一份，用来证明场景成立）
        self.original_main_check: Callable[..., bool] = lambda *_args: True

    def install(self, name: str) -> None:
        folder = self.checkpoints / name
        folder.mkdir(parents=True)
        (folder / WEIGHTS[name]).write_bytes(b"")


def _fetch(
    ensure: Callable[..., tuple[bool, str]], label: str, prefer_source: str | None, *args: Any
) -> tuple[str, bool] | None:
    """上游的 ensure_*：缺件时联网下载；失败回「ERROR: Failed to download …」。"""
    success, msg = ensure(*args, prefer_source=prefer_source)
    if not success:
        return f"ERROR: Failed to download {label}: {msg}", False
    return None


class _FakeHandler:
    """照上游 initialize_service / _ensure_models_present 的控制流写：预检函数按模块名现查。"""

    def __init__(self) -> None:
        self.loaded: tuple[str, ...] = ()

    def initialize_service(
        self,
        project_root: str,
        config_path: str,
        device: str = "auto",
        use_flash_attention: bool = False,
        compile_model: bool = False,
        offload_to_cpu: bool = False,
        offload_dit_to_cpu: bool = False,
        quantization: str | None = None,
        prefer_source: str | None = None,
        use_mlx_dit: bool = True,
        vae_checkpoint: str | None = None,
    ) -> tuple[str, bool]:
        from acestep.model_downloader import get_checkpoints_dir

        failure = self._ensure_models_present(
            checkpoint_path=get_checkpoints_dir(), config_path=config_path,
            prefer_source=prefer_source, vae_variant=vae_checkpoint or "official",
        )
        if failure is not None:
            return failure
        self.loaded = (config_path, "vae", "Qwen3-Embedding-0.6B")
        return "ok", True

    @staticmethod
    def _ensure_models_present(
        *,
        checkpoint_path: Path,
        config_path: str,
        prefer_source: str | None,
        vae_variant: str | None,
    ) -> tuple[str, bool] | None:
        precheck = sys.modules[PRECHECK]
        if not precheck.check_main_model_exists(checkpoint_path):
            return _fetch(precheck.ensure_main_model, "main model", prefer_source, checkpoint_path)
        if not precheck.check_model_exists(config_path, checkpoint_path):
            return _fetch(
                precheck.ensure_dit_model, f"DiT model '{config_path}'", prefer_source,
                config_path, checkpoint_path,
            )
        if (
            vae_variant
            and vae_variant != precheck.DEFAULT_VAE_VARIANT
            and not precheck.check_vae_exists(vae_variant, checkpoint_path)
        ):
            return _fetch(
                precheck.ensure_vae_model, f"VAE variant '{vae_variant}'", prefer_source,
                vae_variant, checkpoint_path,
            )
        return None


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Upstream:
    """把替身上游塞进 sys.modules；worker 写的四个环境变量随用例还原。"""
    state = _Upstream(tmp_path / "checkpoints")

    def refuse(kind: str, *_args: Any, **_kwargs: Any) -> tuple[bool, str]:
        state.downloads.append(kind)
        return False, "模拟：模型仓库连不上"

    precheck = ModuleType(PRECHECK)
    for name, body in {
        "DEFAULT_VAE_VARIANT": "official",
        "check_main_model_exists": lambda checkpoints_dir=None: all(
            _contains_model_weights(Path(checkpoints_dir) / part) for part in MAIN_MODEL_COMPONENTS
        ),
        "check_model_exists": lambda name, checkpoints_dir=None: _contains_model_weights(
            Path(checkpoints_dir) / name
        ),
        "check_vae_exists": lambda variant, checkpoints_dir=None: _contains_model_weights(
            Path(checkpoints_dir) / variant
        ),
        "ensure_main_model": lambda *a, **k: refuse("main", *a, **k),
        "ensure_dit_model": lambda *a, **k: refuse("dit", *a, **k),
        "ensure_vae_model": lambda *a, **k: refuse("vae", *a, **k),
    }.items():
        setattr(precheck, name, body)
    state.original_main_check: Callable[..., bool] = precheck.check_main_model_exists

    downloader = ModuleType("acestep.model_downloader")
    downloader._contains_model_weights = _contains_model_weights
    downloader.get_checkpoints_dir = lambda: Path(os.environ["ACESTEP_CHECKPOINTS_DIR"])

    handler = ModuleType("acestep.handler")
    handler.AceStepHandler = _FakeHandler
    inference = ModuleType("acestep.inference")
    inference.GenerationConfig = type("GenerationConfig", (), {})
    inference.GenerationParams = type("GenerationParams", (), {})
    inference.generate_music = lambda *_args, **_kwargs: None
    llm = ModuleType("acestep.llm_inference")
    llm.LLMHandler = type("LLMHandler", (), {})
    torch = ModuleType("torch")
    torch.cuda = ModuleType("torch.cuda")
    torch.cuda.is_available = lambda: False
    packages = (
        "acestep", "acestep.core", "acestep.core.generation", "acestep.core.generation.handler",
    )
    for name, module in {
        **{name: ModuleType(name) for name in packages},
        PRECHECK: precheck,
        "acestep.model_downloader": downloader,
        "acestep.handler": handler,
        "acestep.inference": inference,
        "acestep.llm_inference": llm,
        "torch": torch,
        "torch.cuda": torch.cuda,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    for name in ("ACESTEP_CHECKPOINTS_DIR", "ACESTEP_PROJECT_ROOT", "TORCHAUDIO_USE_BACKEND",
                 "ACESTEP_DISABLE_TQDM"):
        monkeypatch.setenv(name, "probe")
    return state


def test_three_assets_load_and_upstream_never_downloads(upstream: _Upstream) -> None:
    """新用户下齐三件套（没有 turbo、没有 1.7B LM）：上游自己的判据是「主模型不齐」。"""
    for name in WEIGHTS:
        upstream.install(name)
    assert upstream.original_main_check(upstream.checkpoints) is False, (
        "场景成立：上游会判主模型缺件"
    )

    ctx = acestep_worker.setup({"checkpoints": str(upstream.checkpoints), "device": "auto"})

    assert upstream.downloads == [], "worker 进程里不许发起任何模型下载"
    assert ctx["handler"].loaded == ("acestep-v15-sft", "vae", "Qwen3-Embedding-0.6B")
    assert os.environ["ACESTEP_CHECKPOINTS_DIR"] == str(upstream.checkpoints)


@pytest.mark.parametrize(
    ("missing", "named"),
    [("acestep-v15-sft", "DiT 主模型"), ("vae", "主模型"), ("Qwen3-Embedding-0.6B", "主模型")],
)
def test_missing_asset_is_reported_without_download(
    upstream: _Upstream, missing: str, named: str
) -> None:
    """抽走任一件：如实报缺并指到配乐页，仍然不碰网络。"""
    for name in WEIGHTS:
        if name != missing:
            upstream.install(name)

    with pytest.raises(RuntimeError) as caught:
        acestep_worker.setup({"checkpoints": str(upstream.checkpoints), "device": "auto"})

    assert named in str(caught.value)
    assert "引擎中心 · 配乐 BGM" in str(caught.value)
    assert upstream.downloads == []


def test_setup_refuses_to_start_when_upstream_precheck_interface_changed(
    upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游换了预检结构：换不掉的那条下载路没人验过——拒绝启动，不放行。"""
    for name in WEIGHTS:
        upstream.install(name)
    monkeypatch.delattr(sys.modules[PRECHECK], "ensure_dit_model")

    with pytest.raises(RuntimeError, match="钉死版本不一致") as caught:
        acestep_worker.setup({"checkpoints": str(upstream.checkpoints), "device": "auto"})

    assert "ensure_dit_model" in str(caught.value)
    assert upstream.downloads == []
