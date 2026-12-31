"""AI 备选封面（可选增强）：云端 OpenAI 兼容图片模型生成去字/扩图/备选封面。

默认封面仍是真实帧 + 标题字层；本模块只产出额外候选，列进 `.publish.json` 的
`ai_covers` 供人工确认后选用。启用开关即引擎中心图片生成配置的启用项；未配置时
状态记 disabled，不产生网络请求。

产物带模型、提示词与 AI 生成标记；成图按 9:16 裁切并叠同一套标题字层，尺寸校验
通过才进候选。结果清单落 `covers/exports/{export_id}.ai_covers.json`，重复归档命中
缓存不重复调用接口（避免重复计费）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from dramaclip.engines.image_gen import cloud as image_cloud
from dramaclip.infra.ffmpeg import cover as ffmpeg_cover
from dramaclip.infra.ffmpeg import runner as ffmpeg_runner
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.infra.storage.repos import plans as plans_repo

_LOGGER = logging.getLogger("dramaclip.export_ai_covers")

SCHEMA = "dramaclip.ai_covers.v1"
_CONFIG_DOMAIN = "image_gen"
_COVER_SIZE = (1080, 1920)
_COMPOSITION_VF = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"

#: 两版候选：去字扩图（clean）与备选构图（poster）。均不要求模型画文字，
#: 标题字层由本地 ffmpeg 统一叠加，避免中文错字。
_PROMPTS: tuple[tuple[str, str], ...] = (
    (
        "clean",
        "Clean up this vertical short-drama frame for a publishing cover: remove all "
        "subtitles, captions, watermarks and logos; keep the same characters, faces, "
        "clothing, lighting and cinematic style; extend the image naturally to a full "
        "9:16 vertical composition. Do not add any text or lettering.",
    ),
    (
        "poster",
        "Turn this vertical short-drama frame into an alternative cinematic poster-style "
        "publishing cover: remove all subtitles, captions, watermarks and logos; keep the "
        "same characters and story mood, strengthen lighting contrast and composition, "
        "fill a 9:16 vertical frame. Do not add any text or lettering.",
    ),
)


def _load_endpoint(context: Any) -> dict[str, str] | None:
    """读取已启用的图片生成配置（含密钥），未配置或不完整返回 None。"""
    conn = getattr(context, "conn", None)
    if conn is None:
        return None
    try:
        rows = configs_repo.list_by_domain(conn, _CONFIG_DOMAIN)
    except Exception:  # noqa: BLE001 - 读取失败按未配置处理，不挡归档
        _LOGGER.debug("读取图片生成配置失败", exc_info=True)
        return None
    for row in rows:
        if row.get("enabled") != 1:
            continue
        base_url = str(row.get("base_url") or "").strip()
        model = str(row.get("model") or "").strip()
        if not base_url or not model:
            continue
        try:
            api_key = str(configs_repo.get_secret(conn, str(row["id"])) or "").strip()
        except Exception:  # noqa: BLE001 - 密钥读取失败跳过该条
            _LOGGER.debug("读取图片生成密钥失败 id=%s", row.get("id"), exc_info=True)
            continue
        if api_key:
            return {"base_url": base_url, "api_key": api_key, "model": model}
    return None


class AiCoverError(ValueError):
    """AI 备选封面读取或选用校验失败；消息原文直接呈现给用户。"""


def _manifest_path(context: Any, export_id: str) -> Path | None:
    """AI 备选封面清单路径；缺少数据目录返回 None。"""
    data_dir = getattr(context, "data_dir", None)
    if data_dir is None:
        return None
    return Path(data_dir) / "covers" / "exports" / f"{export_id}.ai_covers.json"


def _read_manifest(path: Path) -> dict[str, Any] | None:
    """读取已落盘清单（schema 校验）；损坏或缺失返回 None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    return data


def _cached_manifest(path: Path) -> dict[str, Any] | None:
    """命中已落盘的生成清单：ready 需候选文件仍在；skipped 也复用以免反复计费。"""
    data = _read_manifest(path)
    if data is None:
        return None
    status = str(data.get("status") or "")
    if status not in {"ready", "skipped"}:
        return None
    if status == "ready":
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        for item in candidates:
            if not isinstance(item, dict):
                return None
            candidate_path = str(item.get("path") or "")
            if not candidate_path or not Path(candidate_path).is_file():
                return None
    return data


def read_ai_covers(context: Any, export_id: str, row: dict[str, Any]) -> dict[str, Any]:
    """读取该成片的 AI 备选封面清单；未生成时按配置如实返回 disabled / pending。"""
    path = _manifest_path(context, export_id)
    manifest = _read_manifest(path) if path is not None else None
    if manifest is not None:
        candidates = manifest.get("candidates") or []
        if manifest.get("status") == "ready":
            alive = [
                item
                for item in candidates
                if isinstance(item, dict)
                and str(item.get("path") or "")
                and Path(str(item["path"])).is_file()
            ]
            if not alive:
                return {
                    "status": "skipped",
                    "reason": "AI 备选封面候选文件缺失",
                    "candidates": [],
                }
            if len(alive) != len(candidates):
                manifest = {**manifest, "candidates": alive}
        selected = str(manifest.get("selected") or "").strip()
        if selected and not any(
            isinstance(item, dict) and item.get("id") == selected
            for item in manifest.get("candidates") or []
        ):
            manifest = {**manifest, "selected": None}
        return manifest
    if _load_endpoint(context) is None:
        return {
            "status": "disabled",
            "reason": "未配置云端图片模型（引擎中心启用「封面图片生成」后生效）",
            "candidates": [],
        }
    if path is None:
        return {"status": "skipped", "reason": "缺少数据目录", "candidates": []}
    return {
        "status": "pending",
        "reason": "配置已启用，导出成片归档时会生成 AI 备选封面",
        "candidates": [],
    }


def _sync_sidecar_ai_covers(
    row: dict[str, Any], manifest: dict[str, Any], export_id: str
) -> None:
    """把选用结果同步到成片旁 .publish.json（保留 covers 等既有字段）。"""
    output_path = str(row.get("output_path") or "").strip()
    if not output_path:
        return
    sidecar = Path(output_path).with_suffix(".publish.json")
    if not sidecar.is_file():
        return
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(payload, dict):
        return
    payload["ai_covers"] = manifest
    try:
        sidecar.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        _LOGGER.debug("写回发布物料 AI 封面选用失败 export_id=%s", export_id, exc_info=True)


def select_ai_cover(
    context: Any, export_id: str, row: dict[str, Any], candidate_id: str
) -> dict[str, Any]:
    """选用或取消选用 AI 候选封面；不改默认平台封面，无效候选拒绝。"""
    path = _manifest_path(context, export_id)
    manifest = _read_manifest(path) if path is not None else None
    if path is None or manifest is None:
        raise AiCoverError("尚未生成 AI 备选封面清单，请先导出成片生成")
    target = candidate_id.strip()
    candidates = [
        item for item in manifest.get("candidates") or [] if isinstance(item, dict)
    ]
    if target:
        matched = next(
            (item for item in candidates if str(item.get("id") or "") == target), None
        )
        if matched is None:
            raise AiCoverError(f"AI 候选封面不存在：{target}")
        candidate_path = str(matched.get("path") or "")
        if not candidate_path or not Path(candidate_path).is_file():
            raise AiCoverError(f"AI 候选封面文件缺失：{target}")
    manifest = {**manifest, "selected": target or None, "candidates": candidates}
    try:
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        raise AiCoverError(f"AI 封面清单写入失败：{exc}") from exc
    _sync_sidecar_ai_covers(row, manifest, export_id)
    return manifest


def _plan_title(context: Any, row: dict[str, Any]) -> str | None:
    """取方案第一条候选标题作为标题字层（读不到返回 None）。"""
    plan_id = str(row.get("narration_plan_id") or "").strip()
    if not plan_id:
        return None
    try:
        plan_row = plans_repo.get(context.conn, plan_id)
    except Exception:  # noqa: BLE001 - 标题只是增强层
        return None
    if plan_row is None:
        return None
    titles = plan_row.get("titles") or []
    if not titles:
        return None
    first = titles[0] if titles else ""
    text = (
        str(first.get("text") or "").strip()
        if isinstance(first, dict)
        else str(first).strip()
    )
    return text or None


def _source_frame(
    covers_dir: Path, export_id: str, row: dict[str, Any]
) -> Path | None:
    """截取成片参考帧（不带标题层）；已截过直接复用。"""
    frame_path = covers_dir / f"{export_id}.ai.src.jpg"
    if frame_path.is_file() and frame_path.stat().st_size > 0:
        return frame_path
    film = Path(str(row.get("output_path") or ""))
    if not film.is_file():
        return None
    try:
        ok = ffmpeg_cover.extract_cover(film, frame_path, title=None)
    except (OSError, ffmpeg_runner.FfmpegError):
        ok = False
    if ok and frame_path.is_file() and frame_path.stat().st_size > 0:
        return frame_path
    return None


def _safe_zone_check(path: Path) -> tuple[bool, list[int]]:
    """成图安全区基础校验：可解码且尺寸为 1080×1920 竖屏。"""
    try:
        from PIL import Image

        with Image.open(path) as image:
            width, height = image.size
    except Exception:  # noqa: BLE001 - 读不了图即校验不通过
        return False, [0, 0]
    return (width, height) == _COVER_SIZE, [int(width), int(height)]


def _build_candidate(
    context: Any,
    covers_dir: Path,
    export_id: str,
    key: str,
    prompt: str,
    images: list[bytes],
    *,
    model: str,
    title: str | None,
) -> tuple[dict[str, Any] | None, str]:
    raw_path = covers_dir / f"{export_id}.ai.{key}.png"
    final_path = covers_dir / f"{export_id}.ai.{key}.jpg"
    try:
        raw_path.write_bytes(images[0])
        face = _bundled_face()
        ok = ffmpeg_cover.compose_titled_image(
            raw_path,
            final_path,
            title=title,
            font_face=face,
            composition_vf=_COMPOSITION_VF,
        )
    except (OSError, ffmpeg_runner.FfmpegError) as exc:
        return None, f"成图合成失败：{exc}"
    if not ok:
        return None, "成图合成失败"
    passed, size = _safe_zone_check(final_path)
    if not passed:
        return None, f"安全区检查未通过：成图尺寸 {size[0]}x{size[1]}"
    candidate = {
        "id": key,
        "path": str(final_path),
        "prompt": prompt,
        "model": model,
        "ai_generated": True,
        "safe_zone": {"ratio": [9, 16], "size": size, "pass": True},
        "note": "AI 生成备选封面，发布前请人工确认",
    }
    return candidate, ""


def _bundled_face() -> Path | None:
    try:
        from dramaclip.engines.subtitle import caption_font

        return caption_font.bundled_face_path()
    except Exception:  # noqa: BLE001 - 字体缺失时降级无字层
        return None


def generate_ai_covers(
    context: Any, export_id: str, row: dict[str, Any]
) -> dict[str, Any]:
    """生成（或复用）该成片的 AI 备选封面清单；永不抛异常。"""
    endpoint = _load_endpoint(context)
    if endpoint is None:
        return {
            "status": "disabled",
            "reason": "未配置云端图片模型（引擎中心启用「封面图片生成」后生效）",
            "candidates": [],
        }
    data_dir = getattr(context, "data_dir", None)
    if data_dir is None:
        return {"status": "skipped", "reason": "缺少数据目录", "candidates": []}
    covers_dir = Path(data_dir) / "covers" / "exports"
    try:
        covers_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"status": "skipped", "reason": f"封面目录不可写：{exc}", "candidates": []}
    manifest_path = covers_dir / f"{export_id}.ai_covers.json"
    cached = _cached_manifest(manifest_path)
    if cached is not None:
        return cached
    try:
        frame = _source_frame(covers_dir, export_id, row)
    except Exception:  # noqa: BLE001 - 增强项失败如实记 skipped
        _LOGGER.debug("截取 AI 封面参考帧失败 export_id=%s", export_id, exc_info=True)
        frame = None
    if frame is None:
        return {"status": "skipped", "reason": "缺少可用参考帧", "candidates": []}
    title = _plan_title(context, row)
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for key, prompt in _PROMPTS:
        try:
            images = image_cloud.edit_image(
                base_url=endpoint["base_url"],
                api_key=endpoint["api_key"],
                model=endpoint["model"],
                image_path=frame,
                prompt=prompt,
                size=image_cloud.DEFAULT_SIZE,
                n=1,
            )
        except Exception as exc:  # noqa: BLE001 - 单版失败不影响另一版
            skipped.append({"id": key, "reason": str(exc)[:200]})
            continue
        if not images:
            skipped.append({"id": key, "reason": "图片接口返回空结果"})
            continue
        candidate, reason = _build_candidate(
            context,
            covers_dir,
            export_id,
            key,
            prompt,
            images,
            model=endpoint["model"],
            title=title,
        )
        if candidate is not None:
            candidates.append(candidate)
        else:
            skipped.append({"id": key, "reason": reason})
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "status": "ready" if candidates else "skipped",
        "provider": "openai_compatible",
        "model": endpoint["model"],
        "candidates": candidates,
        "skipped": skipped,
    }
    if not candidates:
        manifest["reason"] = "图片生成或安全区检查未通过"
    try:
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:  # noqa: PERF203 - 清单写失败仍返回内存结果
        _LOGGER.debug("写入 AI 封面清单失败 export_id=%s", export_id, exc_info=True)
    return manifest
