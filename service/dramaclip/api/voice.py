"""voice 命名空间（0.2.8 A 线）：音色库的增删改查与项目绑定。

只做参数校验与错误码翻译，业务在 `flows/voice_library.py`，解析链在
`engines/tts/voice_chain.py`——三处各管一件事，不许互相抄判据。

为什么没有 `voice.audition`：试听已经有 `tts.preview`，再开一条就会有两套缓存、
两套「实际用了哪个引擎」的返回值，而卖点正是「听到的就是会用的」。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.engines.tts import voice_chain
from dramaclip.flows import voice_library
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_PROJECT_NOT_FOUND = -32101
#: 卡不存在 / 已归档（前端据此提示「这张卡没了」，不是「内部错误」）。
_ERR_VOICE_NOT_FOUND = -32325
#: 建卡/改卡的参数不成立（形态不认识、引擎不支持、文件找不到）。
_ERR_VOICE_INVALID = -32326

_PRESET_KINDS = ("preset.local", "preset.cloud")


def register(router: Router, context: AppContext) -> None:
    router.register(
        "voice.list",
        lambda params: voice_library.list_view(
            context, include_archived=bool(params.get("include_archived"))
        ),
    )
    router.register("voice.create", lambda params: create(context, params))
    router.register("voice.import", lambda params: import_reference(context, params))
    router.register("voice.update", lambda params: update(context, params))
    router.register("voice.archive", lambda params: archive(context, params))
    router.register(
        "voice.extract_from_project", lambda params: extract_from_project(context, params)
    )
    router.register("voice.project_state", lambda params: project_state(context, params))


def _profile_or_raise(context: AppContext, profile_id: str) -> dict[str, Any]:
    profile = profiles_repo.get(context.conn, profile_id)
    if profile is None:
        raise RpcDomainError(_ERR_VOICE_NOT_FOUND, f"没有这张音色: {profile_id}")
    return profile


def create(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """建卡：给 `path` = 克隆参考音（复制落 seed）；给 `payload` = 预设卡（指向现成音色名）。

    两条路都要求 `engine` 与 `kind` 对得上：把 Kokoro 的 `.pt` 名记成 `preset.cloud`
    会在绑定时被当成云端音色，换台机器就变声——形态是会被解析链读的，不是标签。
    """
    name = str(params.get("name") or "").strip()
    engine = str(params.get("engine") or "").strip()
    if not name or not engine:
        raise RpcDomainError(_ERR_VOICE_INVALID, "name 与 engine 必填")
    lang = str(params.get("lang") or "zh").strip() or "zh"
    path = str(params.get("path") or "").strip()
    payload = str(params.get("payload") or "").strip()
    if bool(path) == bool(payload):
        raise RpcDomainError(_ERR_VOICE_INVALID, "path（参考音文件）与 payload（预设音色名）二选一")
    if path:
        try:
            row = voice_library.create_reference(
                context,
                name=name,
                source_file=Path(path),
                engine=engine,
                source=str(params.get("source") or "upload"),
                lang=lang,
            )
        except ValueError as exc:
            raise RpcDomainError(_ERR_VOICE_INVALID, str(exc)) from exc
        return voice_library.describe(context, row)
    kind = str(params.get("kind") or "").strip()
    if kind not in _PRESET_KINDS:
        raise RpcDomainError(
            _ERR_VOICE_INVALID, f"payload 只用于预设卡，kind 必须是 {' / '.join(_PRESET_KINDS)}"
        )
    try:
        row = profiles_repo.create(
            context.conn,
            name=name,
            engine=engine,
            kind=kind,
            payload=payload,
            source=str(params.get("source") or "cloud_seed"),
            lang=lang,
            volatile=kind == "preset.cloud",
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_VOICE_INVALID, str(exc)) from exc
    return voice_library.describe(context, row)


def import_reference(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """`voice.import`：导入一段现成人声 → 查重 → 建卡 → 质检（A-M3）。

    与 `voice.create` 的分工：create 是「我就要建一张卡」（重名也照建，返回卡）；
    import 是「把这把嗓子加进库」（同内容复用、同名加后缀、>8MB 直接拒）。
    合并成一条会让「新建」和「导入」两种意图互相污染判据。
    """
    name = str(params.get("name") or "").strip()
    engine = str(params.get("engine") or "").strip()
    path = str(params.get("path") or "").strip()
    if not engine:
        raise RpcDomainError(_ERR_VOICE_INVALID, "engine 必填：音色卡要记在一条引擎名下")
    if not path:
        raise RpcDomainError(_ERR_VOICE_INVALID, "path 必填：要导入哪个音频文件")
    try:
        return voice_library.import_reference(
            context,
            name=name,
            source_file=Path(path),
            engine=engine,
            lang=str(params.get("lang") or "zh").strip() or "zh",
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_VOICE_INVALID, str(exc)) from exc


def update(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """改名 / 改语种。**不许换音频**：换声音必须新建 id，老项目引用的那一条不能变。"""
    profile_id = str(params.get("profile_id") or "").strip()
    _profile_or_raise(context, profile_id)
    name = params.get("name")
    lang = params.get("lang")
    if name is None and lang is None:
        raise RpcDomainError(_ERR_VOICE_INVALID, "name 与 lang 至少给一个")
    row = profiles_repo.rename(
        context.conn,
        profile_id,
        name=None if name is None else str(name),
        lang=None if lang is None else str(lang),
    )
    assert row is not None
    return voice_library.describe(context, row)


def archive(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """归档 = 软删除：seed/sample 留着（项目可能还引用、也可能再导回来）。

    被项目引用时不拒绝归档，但回执里说清「还有 N 个项目绑着它」——用户有权归档，
    只是要知道后果（那些项目下次出片会报「音色已归档」而不是偷偷换声）。
    """
    profile_id = str(params.get("profile_id") or "").strip()
    profile = _profile_or_raise(context, profile_id)
    referenced = profiles_repo.referenced_count(context.conn, profile_id)
    row = profiles_repo.archive(context.conn, profile_id)
    assert row is not None
    view = voice_library.describe(context, row)
    view["referenced_by"] = referenced
    if referenced:
        context.notifier.log(
            "info",
            f"音色「{profile['name']}」已归档，但还有 {referenced} 个项目绑着它"
            "——那些项目下次出片会提示音色已归档",
        )
    return view


def extract_from_project(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """从本剧提取一个音色（建卡、不绑定）。挑不到段/项目不存在都当场说原因。"""
    project_id = str(params.get("project_id") or "").strip()
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    try:
        return voice_library.extract_from_project(
            context,
            project_id=project_id,
            name=str(params.get("name") or ""),
            engine=str(params.get("engine") or ""),
        )
    except ValueError as exc:
        # 提取失败多是「这一集还没分析完」这类可行动的原因，原话给出去。
        raise RpcDomainError(_ERR_VOICE_INVALID, str(exc)) from exc


def project_state(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """项目旁白现状：绑了哪张卡；没绑时**实际生效**的是哪把嗓子。

    没绑就必须报出「跟随全局（当前：X）」里的 X——留空等于让用户对着空白决定
    要不要换；这个 X 只能由解析链算，前端自己拼会把两套口径又说岔。
    """
    from dramaclip.infra.storage.repos import settings as settings_repo

    project_id = str(params.get("project_id") or "").strip()
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    settings = settings_repo.get_all(context.conn)
    bound_id = profiles_repo.project_voice_id(context.conn, project_id)
    profile = profiles_repo.get(context.conn, bound_id) if bound_id else None
    engine = str(settings.get("tts.engine") or "")
    state = {
        "project_id": project_id,
        "voice_profile_id": "" if profile is None else str(profile["id"]),
        "name": "" if profile is None else str(profile["name"]),
        "engine": engine if profile is None else str(profile["engine"]),
        "inherited": profile is None,
        "usable": False,
        "effective_voice": "",
        "problem": "",
    }
    try:
        choice = voice_chain.resolve(
            engine=engine,
            settings=settings,
            profile=profile,
            explicit="",
            data_dir=context.data_dir,
        )
        state["usable"] = True
        state["effective_voice"] = choice.voice
        state["engine"] = choice.engine
    except voice_chain.VoiceUnavailable as exc:
        state["problem"] = str(exc)
    except ValueError as exc:
        state["problem"] = str(exc)
    return state


def bind_project(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """`project.set_voice`：绑定/解绑项目音色（null 或空串 = 解绑回旧链路）。"""
    project_id = str(params.get("project_id") or "").strip()
    if projects_repo.get(context.conn, project_id) is None:
        raise RpcDomainError(_ERR_PROJECT_NOT_FOUND, f"项目不存在: {project_id}")
    raw = params.get("voice_profile_id")
    try:
        return voice_library.bind_project(
            context, project_id, None if raw is None else str(raw)
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_VOICE_NOT_FOUND, str(exc)) from exc
