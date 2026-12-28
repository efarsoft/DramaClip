"""project 命名空间：create / list / get / delete / scan_episodes。"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines.narration import background_pack
from dramaclip.flows import overview_flow
from dramaclip.infra.ffmpeg import cover as cover_engine
from dramaclip.infra.ffmpeg import probe
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
_ERR_SOURCE_INVALID = -32102
_ERR_NO_EPISODES = -32103
_ERR_INVALID_SETTINGS = -32104
_ERR_SOURCE_DUPLICATE = -32105
"""源目录已建过项目。projects.source_path 是 UNIQUE：第二次建同目录必撞约束，
以前落成「内部错误（详见服务端日志 xxxx）」，用户完全看不出原因——这条把它变成
可操作的一句话（打开已有项目 / 换个目录 / 先删旧项目）。"""
_ERR_NO_BIBLE = -32203
"""还没有可引用的分析档案（梗概层的前提）：与 `analysis.rebuild_story_bible` 同一个码，
同一件事在两处报两串数字，用户没法把它当成一件事。"""

_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".webm", ".flv"}

_NATURAL_KEY_PATTERN = re.compile(r"(\d+)")


def register(router: Router, context: AppContext) -> None:
    router.register("project.create", lambda params: create(context, params))
    router.register("project.list", lambda _params: list_all(context))
    router.register("project.get", lambda params: get(context, params))
    router.register("project.delete", lambda params: delete(context, params))
    router.register("project.rename", lambda params: rename(context, params))
    router.register("project.update_settings", lambda params: update_settings(context, params))
    router.register("project.duplicate", lambda params: duplicate(context, params))
    router.register("project.scan_episodes", lambda params: scan_episodes(context, params))
    router.register("project.dashboard_summary", lambda _params: dashboard_summary(context))
    router.register("project.ensure_covers", lambda params: ensure_covers(context, params))
    router.register("project.reorder_episodes", lambda params: reorder_episodes(context, params))
    router.register("project.overview", lambda params: overview(context, params))
    router.register(
        "project.overview_narrative", lambda params: overview_narrative(context, params)
    )
    router.register(
        "project.overview_storylines", lambda params: overview_storylines(context, params)
    )
    # 音色绑定挂在 project 命名空间（它是项目级状态），业务在 api/voice.py。
    from dramaclip.api import voice as voice_api

    router.register("project.set_voice", lambda params: voice_api.bind_project(context, params))


def create(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name", "")).strip()
    source_path = str(params.get("source_path", "")).strip()
    if not name or not source_path:
        raise RpcDomainError(_ERR_SOURCE_INVALID, "name 与 source_path 必填")
    directory = Path(source_path)
    if not directory.is_dir():
        raise RpcDomainError(_ERR_SOURCE_INVALID, f"目录不存在：{source_path}")
    existing = projects_repo.find_by_source_path(context.conn, source_path)
    if existing is not None:
        raise RpcDomainError(
            _ERR_SOURCE_DUPLICATE,
            f"这个目录已经建过剧「{existing['name']}」（项目 {existing['id']}）："
            "直接打开它继续做即可；要重建同名目录的新项目，请先删除旧项目。",
        )
    return projects_repo.create(context.conn, name, source_path)


def list_all(context: AppContext) -> list[dict[str, Any]]:
    return projects_repo.list_all(context.conn)


def get(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    episodes = [
        _episode_out(row) for row in episodes_repo.list_by_project(context.conn, project_id)
    ]
    return {"project": project, "episodes": episodes}


def delete(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    if not projects_repo.delete(context.conn, project_id):
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return {"ok": True}


def rename(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    name = str(params.get("name", "")).strip()
    if not name:
        raise RpcDomainError(_ERR_SOURCE_INVALID, "项目名不能为空")
    if not projects_repo.rename(context.conn, project_id, name):
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return projects_repo.get(context.conn, project_id) or {}


def update_settings(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """项目级参数覆盖（K / 转写档位 / 风格 / 字幕预设）。null 值=恢复该项默认。"""
    project_id = str(params.get("project_id", ""))
    changes = params.get("settings")
    if not isinstance(changes, dict):
        raise RpcDomainError(_ERR_INVALID_SETTINGS, "settings 必须是对象")
    if "background_pack" in changes and changes["background_pack"] is not None:
        try:
            items = background_pack.validate_pack(changes["background_pack"])
        except ValueError as exc:
            raise RpcDomainError(_ERR_INVALID_SETTINGS, str(exc)) from exc
        changes = {**changes, "background_pack": {"items": items}}
    merged = projects_repo.update_settings(context.conn, project_id, changes)
    if merged is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    return {"project_id": project_id, "settings": merged}


def duplicate(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    project_id = str(params.get("project_id", ""))
    source = projects_repo.get(context.conn, project_id)
    if source is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    created = projects_repo.duplicate(context.conn, project_id, f"{source['name']}（副本）")
    return created or {}


def dashboard_summary(context: AppContext) -> dict[str, int]:
    return projects_repo.summary(context.conn)


def scan_episodes(context: AppContext, params: dict[str, Any]) -> list[dict[str, Any]]:
    """扫描项目目录：视频文件自然排序 → ffprobe 逐个 → 全量替换 episodes。"""
    project_id = str(params.get("project_id", ""))
    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    videos = sorted(
        (p for p in Path(project["source_path"]).iterdir() if _is_video(p)),
        key=lambda path: natural_key(path.name),
    )
    if not videos:
        raise RpcDomainError(_ERR_NO_EPISODES, f"目录中没有视频文件：{project['source_path']}")

    scanned: list[dict[str, Any]] = []
    for number, video in enumerate(videos, start=1):
        media = probe.probe(video)
        scanned.append(
            {
                "episode_number": number,
                "name": video.stem,
                "source_path": str(video),
                "duration": round(media.duration_s, 3),
                "size_bytes": video.stat().st_size,
                "has_audio": media.has_audio,
            }
        )
    episodes_repo.replace_all(context.conn, project_id, scanned)
    # 封面限预算拍：扫集是「创建并扫描」链路的一环，客户端每次 RPC 只有有限预算
    # （30s 兜底，见 desktop/main/services/rpc-timeouts.ts）。封面是增强项，拍不完
    # 的交给 project.ensure_covers 的涓流续拍（渲染层 scheduleCoverBackfill），
    # 绝不把建项目卡在封面上。
    deadline = time.monotonic() + _SCAN_COVER_BUDGET_S
    if time.monotonic() < deadline:
        _ensure_cover(context, project)
    for episode in episodes_repo.list_by_project(context.conn, project_id):
        if time.monotonic() >= deadline:
            break
        _ensure_episode_cover(context, episode)
    from dramaclip.api.analysis import autostart_after_scan

    autostart_after_scan(context, project_id, len(scanned))

    # 无人值守总开关打开时登记持久自动链；默认关闭，不改变上面的既有自动分析行为。
    from dramaclip.flows.chain_enrollment import enroll_for_import

    enroll_for_import(
        context.conn, project_id, getattr(context, "settings", None)
    )
    return scanned


_SCAN_COVER_BUDGET_S = 10.0
"""扫集时自拍封面的时间预算（秒）：新剧首屏要有封面，但一集三段 seek 的 ffprobe
拉起在满负载（正在出片）时单集就能到秒级，集数一多就把 scan_episodes 顶过客户端
调用预算。超预算的集留给 ensure_covers 涓流。"""


_COVER_BUDGET_S = 8.0
"""ensure_covers 单次时间预算（秒）。RPC dispatch 是单线程：补拍长堵会把 system.health
一起排队堵死，ServiceManager 便误判服务已死、杀进程重启（50 剧×579 集死路径库实测
~1900 次 ffmpeg 进程拉起）。超预算就收手，欠账用 remaining 如实上报，渲染层涓流续拍。"""


def ensure_covers(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """为缺封面的项目与各集补截帧（幂等；已有封面的跳过）。

    两条纪律护住单线程 dispatch：源文件不在场直接跳过（死路径不配拉起 ffmpeg，
    每集三段 seek 回退就是三次进程开销）；单次调用最多花 _COVER_BUDGET_S 秒，
    预算耗尽收手，remaining 报还欠多少——封面是增强项，慢补可以，堵死服务不行。
    """
    deadline = time.monotonic() + _COVER_BUDGET_S
    generated = 0
    remaining = 0
    for project in projects_repo.list_all(context.conn):
        if _cover_missing(project["cover_path"]):
            if time.monotonic() < deadline and _ensure_cover(context, project):
                generated += 1
            else:
                remaining += 1
        for episode in episodes_repo.list_by_project(context.conn, str(project["id"])):
            if not _cover_missing(episode["cover_path"]):
                continue
            if time.monotonic() < deadline and _ensure_episode_cover(context, episode):
                generated += 1
            else:
                remaining += 1
    return {"ok": True, "generated": generated, "remaining": remaining}


def reorder_episodes(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """手动排序：按给定 episode_ids 顺序重编号。"""
    project_id = str(params.get("project_id", ""))
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    ordered = params.get("episode_ids")
    if not isinstance(ordered, list):
        raise RpcDomainError(_ERR_SOURCE_INVALID, "episode_ids 必须为数组")
    ok = episodes_repo.reorder(context.conn, project_id, [str(item) for item in ordered])
    if not ok:
        raise RpcDomainError(_ERR_NO_EPISODES, "episode_ids 与项目剧集不一致")
    return {"ok": True}


def overview(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """剧空间首屏的只读聚合（0.2.8 B 线）：一次读完四本账，**不碰 LLM**。

    与 `overview_narrative` 拆开是硬要求：端点挂了、模型慢，都不许挡住「这剧在做什么」。
    """
    project_id = str(params.get("project_id", ""))
    try:
        return overview_flow.build(context, project_id)
    except ValueError as exc:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, str(exc)) from exc


def overview_narrative(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """生成/重试梗概；`force` 对应页面上那个「重新生成」。"""
    project_id = str(params.get("project_id", ""))
    try:
        return overview_flow.generate_narrative(
            context, project_id, force=bool(params.get("force", False))
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_NO_BIBLE, str(exc)) from exc


def overview_storylines(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """生成/重生成项目故事线候选；`force` 对应概览里的「重新生成」。"""
    project_id = str(params.get("project_id", ""))
    try:
        return overview_flow.generate_storylines(
            context, project_id, force=bool(params.get("force", False))
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_NO_BIBLE, str(exc)) from exc


def _episode_out(row: dict[str, Any]) -> dict[str, Any]:
    """episodes 出参：库里的 0/1 还原成布尔；NULL（迁移前的旧集，未重扫）原样保留——
    取不到 ≠ 没有，渲染层据此不发缺音轨告警。"""
    out = dict(row)
    if out.get("has_audio") is not None:
        out["has_audio"] = bool(out["has_audio"])
    return out


def _ensure_episode_cover(context: AppContext, episode: dict[str, Any]) -> bool:
    source = Path(str(episode["source_path"]))
    if not source.is_file():
        return False  # 死路径快失败：不拉起注定失败的 ffmpeg（外置盘离线/造数库常态）
    cover_dir = context.data_dir / "covers"
    cover_dir.mkdir(parents=True, exist_ok=True)
    out_path = cover_dir / f"ep_{episode['id']}.jpg"
    if not cover_engine.extract_cover(source, out_path):
        return False
    episodes_repo.set_cover(context.conn, str(episode["id"]), str(out_path))
    return True


def _cover_missing(cover_path: Any) -> bool:
    return cover_path is None or not Path(str(cover_path)).is_file()


def _ensure_cover(context: AppContext, project: dict[str, Any]) -> bool:
    """从第一集视频截帧生成封面；无集/源不在场/截帧失败返回 False。"""
    project_id = str(project["id"])
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    if not episodes:
        return False
    first = min(episodes, key=lambda ep: int(ep["episode_number"]))
    source = Path(str(first["source_path"]))
    if not source.is_file():
        return False  # 同 _ensure_episode_cover：死路径不配拉起 ffmpeg
    cover_dir = context.data_dir / "covers"
    cover_dir.mkdir(parents=True, exist_ok=True)
    out_path = cover_dir / f"{project_id}.jpg"
    if not cover_engine.extract_cover(source, out_path):
        return False
    projects_repo.set_cover(context.conn, project_id, str(out_path))
    return True


def _is_video(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in _VIDEO_EXTENSIONS


def natural_key(text: str) -> list[int | str]:
    """数字感知排序键：ep2 < ep10。纯函数可单测。"""
    return [int(part) if part.isdigit() else part for part in _NATURAL_KEY_PATTERN.split(text)]
