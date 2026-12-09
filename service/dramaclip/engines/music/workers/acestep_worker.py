"""acestep 配乐生成 worker：在隔离 venv（music-venv，Python 3.11 + torch 2.7.1 + acestep）内运行。

协议（stdout 逐行 JSON，stdin 同；与 kokoro_worker 同构）：
  就绪行: {"ready": true, "requested": ..., "device": "cuda"|"cpu",
           "fallback": bool, "reason": "", "lm": bool}
  请求:   {"id": "...", "kwargs": {"caption": ..., "duration_s": 120, "bpm": 110,
                                   "out_dir": "路径"}}
  应答:   {"id": "...", "ok": true, "path": "产物wav", "device": "cuda"}
      或  {"id": "...", "ok": false, "error": "..."}

venv 进程不能 import dramaclip——本文件自包含。核心拆成 ``setup()`` /
``generate_one()`` 两个纯函数：协议循环只是薄壳，主进程 inproc 路径
（engines/music/engine.py）经 importlib 直接加载本文件复用同一份逻辑。

上游对接（acestep 1.5，MIT）：``AceStepHandler.initialize_service`` 按
``ACESTEP_CHECKPOINTS_DIR`` 下的注册名子目录装载（acestep-v15-sft / vae /
Qwen3-Embedding-0.6B / 可选 acestep-5Hz-lm-0.6B）——目录由主进程以 Windows
junction 预先映射（engine._ensure_checkpoints_view），worker 只认 config 给的根。
上游装载前会按它自己的「主模型四件套」预检、缺件就地联网下载；我方只下三件套，
worker 启动时先把这条下载路封死（``_keep_upstream_offline``）。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# 上游在 VAE 缺省档按 <checkpoints>/vae 找官方解码器；text encoder 目录名同样
# 被上游硬编码。LM 不装时 thinking 组全关，纯 DiT 路径出曲。
_DIT_NAME = "acestep-v15-sft"
_LM_NAME = "acestep-5Hz-lm-0.6B"

#: SFT（非 turbo）的扩散步数：上游口径 turbo=8、base 系 32–100，取下限保速度
_INFERENCE_STEPS = 32

# 上游 initialize_service 的预检模块（钉死版本）：里面的函数按模块全局名被查找
_UPSTREAM_PRECHECK = "acestep.core.generation.handler.init_service_downloads"
_UPSTREAM_PRECHECK_NAMES = (
    "check_main_model_exists",
    "ensure_main_model",
    "ensure_dit_model",
    "ensure_vae_model",
)
# 上游「主模型」里生成时真正装载的共用件（DiT 由紧跟其后的 check_model_exists 单独判）
_SHARED_COMPONENTS = ("vae", "Qwen3-Embedding-0.6B")


def _probe_device(requested: str) -> tuple[str, str]:
    """cuda 单线是有意：music-venv 钉 torch 2.7.1+cu128，无 xpu 轮（music_runtime
    变体只有 cuda/cpu）——与 tts 侧 probe_torch 的全链探针语义不同，不并单源。"""
    if requested == "cpu":
        return "cpu", ""
    import torch  # noqa: PLC0415

    if not torch.cuda.is_available():
        return "cpu", "torch.cuda.is_available() = False"
    try:
        (torch.ones(4, device="cuda") * 2).sum().item()
        return "cuda", ""
    except Exception as exc:  # noqa: BLE001 - 任何 CUDA 故障都按不可用处理
        torch.cuda.empty_cache()
        return "cpu", f"{type(exc).__name__}: {exc}"


def _keep_upstream_offline() -> None:
    """封掉上游的「缺件就地联网下载」，在场判据换成我方三件套。

    上游 initialize_service 开头按「主模型四件套」判在场（acestep-v15-turbo / vae /
    Qwen3-Embedding-0.6B / acestep-5Hz-lm-1.7B），缺任何一个就在进程内整仓联网下载：
    数 GB、界面上没有任何进度、国内走 ModelScope，下不动就直接判装载失败。我方按资产
    登记表只下 DiT(SFT)/VAE/文本编码器——turbo 与 1.7B LM 生成时根本不装载——模型下载
    只走引擎中心。预检函数按模块全局名被查找，换掉即生效；名字对不上说明上游换了结构，
    那份行为没人验过，宁可起不来也不放行下载。
    """
    import importlib  # noqa: PLC0415

    precheck: Any = importlib.import_module(_UPSTREAM_PRECHECK)
    downloader: Any = importlib.import_module("acestep.model_downloader")
    has_weights = getattr(downloader, "_contains_model_weights", None)
    changed = [
        name for name in _UPSTREAM_PRECHECK_NAMES if not callable(getattr(precheck, name, None))
    ]
    if changed or not callable(has_weights):
        lost = [*changed, *([] if callable(has_weights) else ["_contains_model_weights"])]
        raise RuntimeError(
            f"ACE-Step 上游的预检接口与钉死版本不一致（缺 {', '.join(lost)}），"
            "已拒绝启动：请升级 DramaClip 后重试"
        )
    def shared_present(checkpoints_dir: Any = None) -> bool:
        root = Path(str(checkpoints_dir))
        return all(has_weights(root / name) for name in _SHARED_COMPONENTS)

    def report_missing(component: str, *_args: Any, **_kwargs: Any) -> tuple[bool, str]:
        return False, f"{component}缺件：请到「引擎中心 · 配乐 BGM」页下载或修复模型资产"

    precheck.check_main_model_exists = shared_present
    precheck.ensure_main_model = lambda *_args, **_kwargs: report_missing("主模型")
    precheck.ensure_dit_model = lambda *_args, **_kwargs: report_missing("DiT 主模型")
    precheck.ensure_vae_model = lambda *_args, **_kwargs: report_missing("VAE")


def setup(cfg: dict[str, Any]) -> dict[str, Any]:
    """装载模型（一次常驻）。返回会话上下文：handler/llm/device/lm 开关。"""
    checkpoints = Path(str(cfg["checkpoints"]))
    requested = str(cfg.get("device") or "auto")

    # 环境变量必须在 import acestep 之前就位（上游模块级读一次）
    os.environ["ACESTEP_CHECKPOINTS_DIR"] = str(checkpoints)
    os.environ.setdefault("ACESTEP_PROJECT_ROOT", str(checkpoints.parent))
    os.environ["TORCHAUDIO_USE_BACKEND"] = "ffmpeg"
    os.environ["ACESTEP_DISABLE_TQDM"] = "1"

    from acestep.handler import AceStepHandler  # noqa: PLC0415
    from acestep.inference import (  # noqa: PLC0415,F401
        GenerationConfig,
        GenerationParams,
        generate_music,
    )
    from acestep.llm_inference import LLMHandler  # noqa: PLC0415

    device, probe_reason = _probe_device(requested)
    no_cuda = probe_reason.startswith("torch.cuda.is_available")
    fallback = bool(probe_reason) and requested != "cpu" and not no_cuda
    reason = probe_reason if fallback else ""
    if requested == "cuda" and device != "cuda":
        raise RuntimeError(f"请求 CUDA 但探针失败：{probe_reason or '未知原因'}")

    _keep_upstream_offline()
    handler = AceStepHandler()
    _msg, ok = handler.initialize_service(
        project_root=str(checkpoints.parent),
        config_path=_DIT_NAME,
        device=device,
        vae_checkpoint=None,  # 缺省 official = <checkpoints>/vae（junction 已映射）
    )
    if not ok:
        raise RuntimeError(f"ACE-Step 装载失败：{_msg}")

    lm_ready = False
    lm = LLMHandler()
    if (checkpoints / _LM_NAME / "model.safetensors").is_file():
        try:
            _lm_msg, lm_ok = lm.initialize(
                checkpoint_dir=str(checkpoints),
                lm_model_path=_LM_NAME,
                backend="pt",
                device=device,
            )
            lm_ready = bool(lm_ok)
        except Exception as exc:  # noqa: BLE001 - LM 失败降级纯 DiT 出曲，不炸会话
            print(f">> LM 初始化失败，降级纯 DiT：{str(exc)[:160]}", file=sys.stderr)
    return {
        "handler": handler,
        "llm": lm,
        "llm_ready": lm_ready,
        "device": device,
        "requested": requested,
        "fallback": fallback,
        "reason": reason,
    }


def generate_one(ctx: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """单曲生成：caption+时长+bpm → wav 落盘。返回 {"path", "device"}。"""
    from acestep.inference import (  # noqa: PLC0415
        GenerationConfig,
        GenerationParams,
        generate_music,
    )

    lm_ready = bool(ctx.get("llm_ready"))
    out_dir = Path(str(kwargs["out_dir"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    params = GenerationParams(
        caption=str(kwargs["caption"]),
        lyrics="[Instrumental]",
        instrumental=True,
        duration=float(kwargs["duration_s"]),
        bpm=(int(kwargs["bpm"]) if kwargs.get("bpm") else None),
        vocal_language="unknown",
        inference_steps=_INFERENCE_STEPS,
        thinking=lm_ready,
        use_cot_metas=lm_ready,
        use_cot_caption=lm_ready,
        use_cot_language=lm_ready,
    )
    config = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=True)
    result = generate_music(
        ctx["handler"], ctx["llm"], params, config, save_dir=str(out_dir),
    )
    if not result.success:
        raise RuntimeError(str(result.error or "生成失败（上游未给出原因）"))
    for audio in result.audios:
        path = str(audio.get("path") or "")
        if path and Path(path).is_file():
            return {"path": path, "device": str(ctx.get("device") or "")}
    raise RuntimeError("生成完成但没有产物文件（上游 audios 为空）")


def main() -> int:
    cfg = json.loads(sys.argv[1])
    real_stdout = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def _emit(obj: dict[str, Any]) -> None:
        os.write(real_stdout, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    try:
        ctx = setup(cfg)
    except Exception as exc:  # noqa: BLE001 - 依赖/模型缺失要说清，而不是静默退进程
        _emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1
    _emit({
        "ready": True,
        "requested": ctx.get("requested"),
        "device": ctx.get("device"),
        "fallback": ctx.get("fallback"),
        "reason": ctx.get("reason"),
        "lm": ctx.get("llm_ready"),
    })
    request: dict[str, Any] = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            produced = generate_one(ctx, request["kwargs"])
            _emit({"id": request.get("id"), "ok": True, **produced})
        except Exception as exc:  # noqa: BLE001 - 单次生成失败按应答回传，不炸 worker
            _emit({
                "id": request.get("id"),
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
