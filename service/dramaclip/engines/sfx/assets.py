"""转场音效（0.2.8 E2）：随包素材定位。

三条纪律：

1. **只用随包素材**：素材由 `tools/make_sfx.py` 自己合成（见该文件首段），
   没有第三方权利，也就不需要许可登记。
2. **缺素材不降级成别的音**：`asset_path` 找不到就返回 None，调用方据此
   整条不配音效并留痕——不许拿别的文件顶替。
3. **只在三个位置**：开场第一段、金句/CTA 出现、cue 切换点；不提供音量滑杆
   （响度在素材生成时就落到 −26 LUFS 附近，见 `tools/make_sfx.py::TARGET_LUFS`）。
"""

from __future__ import annotations

from pathlib import Path

from dramaclip.infra.paths import resolve_resources_dir

#: 事件种类 → 素材文件名。open/cue 共用一次「呼」，cta 是那声「叮」。
_ASSET_FILES = {
    "open": "whoosh.wav",
    "cue": "whoosh.wav",
    "cta": "ding.wav",
}


def assets_dir() -> Path:
    return resolve_resources_dir() / "sfx"


def asset_path(kind: str, base: Path | None = None) -> Path | None:
    """取某类事件的素材；缺失或未知种类返回 None（不抛、不替换）。"""
    name = _ASSET_FILES.get(kind)
    if name is None:
        return None
    candidate = (base or assets_dir()) / name
    return candidate if candidate.is_file() else None


def missing_kinds(base: Path | None = None) -> list[str]:
    """缺素材的事件种类（去重、稳定顺序）——用于开关可见性与回执文案。"""
    missing: list[str] = []
    for kind in _ASSET_FILES:
        if asset_path(kind, base) is None and kind not in missing:
            missing.append(kind)
    return missing


def available(base: Path | None = None) -> bool:
    return not missing_kinds(base)
