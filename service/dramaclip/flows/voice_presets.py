"""内置音色卡（0.2.8 A-M4）：随包的清单 + 首次启动登记。

三条纪律：

1. **清单是唯一真相**：卡名、来路、标签、许可都写在 `resources/voice-seeds/manifest.json`，
   不散进代码常量——用户能直接打开文件看「这台机器上出厂给了哪些嗓子」。
2. **只登记一次、不覆盖**：按稳定 id（`builtin-zf036`）判「有没有」，有就跳过；
   用户改过名、归档过这张卡，重启都不该被改回去。
3. **没有样本就不上架**：清单里写了但样本文件缺，那张卡不建，只留一条 warn——
   「本地为真源」这句话对内置卡同样成立，缺真源的条目不算音色。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext
from dramaclip.flows import voice_library
from dramaclip.infra.paths import resolve_resources_dir
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo

#: 清单文件名（与样本同目录）。
MANIFEST_NAME = "manifest.json"
#: 首发张数区间（方案 §9 A-M4「8–10 张起步」）：低于 8 是没做完，多于 10 是没人耳过。
MIN_BUILTIN = 8
MAX_BUILTIN = 10


@dataclass(frozen=True)
class Preset:
    """清单里的一条。`voice` 是引擎自己的音色名（`preset.local` 的 payload）。"""

    id: str
    name: str
    engine: str
    kind: str
    voice: str
    mode: str
    gender: str
    tags: tuple[str, ...]
    seed: str


def seeds_dir(base: Path | None = None) -> Path:
    return (base or resolve_resources_dir()) / "voice-seeds"


def _require(item: dict[str, Any], key: str, where: str) -> str:
    value = str(item.get(key) or "").strip()
    if not value:
        raise ValueError(f"内置音色清单缺字段 {key}（{where}）")
    return value


def load_manifest(base: Path | None = None) -> list[Preset]:
    """读并校验清单。**校验放在读的时候**：坏一条就整份报错，不许跳过坏条目装没事。

    报错点是启动时的 warn 与单测——一张卡的名字写空、形态写成 `preset.cloud`，
    都该当场看见，而不是等用户挑到那张卡听见别的嗓子。
    """
    raw = _raw(base)
    items = raw.get("presets") or []
    presets: list[Preset] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        where = f"第 {index + 1} 条"
        preset_id = _require(item, "id", where)
        if preset_id in seen:
            raise ValueError(f"内置音色 id 重复: {preset_id}")
        seen.add(preset_id)
        kind = _require(item, "kind", where)
        if kind not in ("reference", "preset.local"):
            raise ValueError(
                f"内置音色的形态只能是 reference 或 preset.local（{preset_id} 写的是 {kind}）"
                "——云端预设会被供应商下线，内置卡担保不了它"
            )
        presets.append(
            Preset(
                id=preset_id,
                name=_require(item, "name", where),
                engine=_require(item, "engine", where),
                kind=kind,
                voice=_require(item, "voice", where),
                mode=_require(item, "mode", where),
                gender=str(item.get("gender") or ""),
                tags=tuple(str(tag) for tag in item.get("tags") or ()),
                seed=_require(item, "seed", where),
            )
        )
    return presets


def _raw(base: Path | None = None) -> dict[str, Any]:
    return _raw_cached(str(base or resolve_resources_dir()))


@lru_cache(maxsize=4)
def _raw_cached(root: str) -> dict[str, Any]:
    path = Path(root) / "voice-seeds" / MANIFEST_NAME
    if not path.is_file():
        raise ValueError(f"找不到内置音色清单: {path}")
    return dict(json.loads(path.read_text(encoding="utf-8")))


@lru_cache(maxsize=4)
def _manifest_cached(root: str) -> tuple[Preset, ...]:
    return tuple(load_manifest(Path(root)))


def manifest(base: Path | None = None) -> tuple[Preset, ...]:
    return _manifest_cached(str(base or resolve_resources_dir()))


def origin_note(preset_id: str) -> str:
    """卡的来源与许可一行话（UI 直接印在卡上）；不是内置卡或查不到就给空串。

    只在 `describe` 里被内置卡命中，读的是启动时已读过的清单（带缓存），
    所以列表接口不会因为「每张卡读一次 JSON」变慢。
    """
    try:
        preset = next((item for item in manifest() if item.id == preset_id), None)
        if preset is None:
            return ""
        license_info = dict(_raw().get("license") or {})
    except (OSError, ValueError):
        return ""
    mode = "直用（模型自带音色）" if preset.mode == "direct" else "克隆样本"
    parts = [str(license_info.get("model") or ""), str(license_info.get("license") or ""), mode]
    return " · ".join(part for part in parts if part)


def seed_builtins(context: AppContext, base: Path | None = None) -> dict[str, Any]:
    """把清单里还没登记的卡建出来：复制样本 → 算内容摘要 → 质检 → 建行。

    幂等：id 已在库里（不管被改过名、被归档）就跳过——内置卡是出厂赠品，不是
    每次启动都要覆盖的模板。样本缺的那一条只留 warn，不挡其它卡。
    """
    created: list[str] = []
    skipped: list[str] = []
    missing: list[str] = []
    for preset in manifest(base):
        if profiles_repo.get(context.conn, preset.id) is not None:
            skipped.append(preset.id)
            continue
        source = seeds_dir(base) / preset.seed
        if not source.is_file():
            missing.append(preset.seed)
            continue
        target = voice_library.sample_path(context.data_dir, preset.id)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        relative = str(target.relative_to(Path(context.data_dir))).replace("\\", "/")
        profiles_repo.create(
            context.conn,
            name=preset.name,
            engine=preset.engine,
            kind=preset.kind,
            payload=preset.voice,
            source="builtin",
            fingerprint=voice_library.fingerprint_of(target),
            qc=voice_library.qc_of(target),
            sample_path=relative,
            profile_id=preset.id,
        )
        created.append(preset.id)
    if missing:
        context.notifier.log(
            "warn",
            f"内置音色缺样本文件：{'、'.join(sorted(set(missing)))}（这几张没有上架，"
            "其余照常；重装或补回 resources/voice-seeds/ 即可）",
        )
    if created:
        context.notifier.log("info", f"已上架 {len(created)} 张内置音色卡")
    return {"created": len(created), "ids": created, "skipped": skipped, "missing": missing}


def bootstrap(context: AppContext, base: Path | None = None) -> dict[str, Any]:
    """启动时的音色库两件事：上架内置卡、把旧设置回填成卡。

    两件都**不许挡住启动**：音色库坏一份清单，用户还是要能开分析、能出片。
    失败只留 warn，下一次启动还会再来一遍（两条都幂等）。
    """
    out: dict[str, Any] = {"builtin": 0, "migrated": 0}
    try:
        out["builtin"] = seed_builtins(context, base)["created"]
    except (OSError, ValueError) as exc:
        context.notifier.log(
            "warn", f"内置音色没上架（{type(exc).__name__}: {exc}），库里只有已有的卡"
        )
    try:
        out["migrated"] = int(voice_library.migrate_legacy(context).get("created") or 0)
    except (OSError, ValueError) as exc:
        context.notifier.log("warn", f"旧音色设置没回填成卡（{type(exc).__name__}: {exc}）")
    return out
