"""engine_configs 命名空间：云端/服务端点配置的多实例管理（单启用）。

启用即同步：配置生效时把非敏感连接要素写进对应域的既有设置键（llm.* / asr.* /
tts.* / vision.cloud* / bgm.*），密钥只在运行时 settings 快照中覆盖，DB 真相源仍是
engine_configs——运行时消费方零改动，settings 不再保存第二份密钥。
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from dramaclip.api.context import AppContext
from dramaclip.engines.analysis.asr.endpoint import cloud_engine_for_endpoint as asr_cloud_engine
from dramaclip.engines.semantic.llm_client import LlmUnavailable, client_for
from dramaclip.engines.tts import cloud_voices, factory, voice_chain
from dramaclip.infra import config
from dramaclip.infra.dashscope_endpoint import (
    is_dashscope_native,
    resolve_dashscope_endpoint,
)
from dramaclip.infra.openai_http import (
    auth_headers,
    chat_endpoint,
    json_body,
    mask_key,
    read_error_body,
)
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_BAD = -32310
_ERR_NOT_FOUND = -32311
# 自检走同一条构造路径，所以 30s 只是下限：界面把超时填大，这里跟着大
_SELFTEST_TIMEOUT_S = 30.0
_MODEL_LIST_TIMEOUT_S = 20.0

# 域 → 该域真正被消费的字段；表里没有的字段一律拒收，不静默丢弃。
# asr_cloud 的地址是形态开关：留空=百炼 SDK 固定端点（qwen-audio 系），
# 填了=标准 OpenAI 音频转写端点（/audio/transcriptions）；tts_cloud 同理
# （留空=百炼 SDK 端点，填了=/audio/speech）。music_cloud 的地址是
# Fun-Music 生成端点（Workspace 级 MaaS 地址，必须可填）。
_DOMAIN_FIELDS: dict[str, tuple[str, ...]] = {
    "llm": ("base_url", "api_key", "model"),
    "image": ("base_url", "api_key", "model"),
    # 封面图片生成（OpenAI 兼容 /images/generations、/images/edits）
    "image_gen": ("base_url", "api_key", "model"),
    "asr_cloud": ("base_url", "api_key", "model"),
    "tts_cloud": ("base_url", "api_key", "model"),
    # 云端配乐：Fun-Music 的服务地址按 Workspace 走，必须可填；BGM 生成
    # 由 bgm.generate 读 bgm.engine 镜像后走云端分支。
    "music_cloud": ("base_url", "api_key", "model"),
}
_DOMAINS = tuple(_DOMAIN_FIELDS)


def _store_setting(
    conn: sqlite3.Connection, settings: dict[str, str], key: str, value: str
) -> None:
    """非敏感配置落库；引擎密钥只更新运行时快照，DB 真相源留在 engine_configs。"""
    if key in config.ENGINE_SECRET_KEYS:
        settings_repo.delete_value(conn, key)
    else:
        settings_repo.set_value(conn, key, value)
    settings[key] = value


def remirror_enabled(conn: sqlite3.Connection, settings: dict[str, str]) -> int:
    """启动自愈：启用中的云端配置重新同步运行时 settings，返回有变化的键数。

    非敏感连接要素落库；密钥只覆盖内存快照，不写 settings。本地态（该域无启用
    配置，enable(local) 已清零）不碰，不会把云端复活过本地选择。
    """
    healed = 0
    for domain in _DOMAINS:
        for cfg_row in configs_repo.list_by_domain(conn, domain):
            if cfg_row.get("enabled") != 1:
                continue
            cfg = {**cfg_row, "api_key": configs_repo.get_secret(conn, str(cfg_row["id"]))}
            for key, value in _MIRROR[domain](cfg).items():
                value = str(value)
                if settings.get(key) != value:
                    _store_setting(conn, settings, key, value)
                    healed += 1
    return healed

# 启用即镜像：域 → 设置键写法（消费方读的还是原设置键，零改动）。
_MIRROR: dict[str, Callable[[dict[str, Any]], dict[str, str]]] = {
    # 文本模型：三个键同时是「测试连接」构造客户端用的那份
    "llm": lambda cfg: {
        "llm.base_url": str(cfg["base_url"]),
        "llm.api_key": str(cfg["api_key"]),
        "llm.model": str(cfg["model"]),
    },
    "asr_cloud": lambda cfg: {
        # 引擎选择跟端点形态走（与 runtime/endpoint 同一判据）：百炼固定
        # 端点留空地址 → dashscope_cloud；兼容端点带地址 → openai_compat_asr
        "asr.engine": asr_cloud_engine(str(cfg["base_url"])),
        "asr.base_url": str(cfg["base_url"]),
        "asr.api_key": str(cfg["api_key"]),
        # 云端不碰本地档位键，切回本地零损失。
        "asr.cloud_model": str(cfg["model"]),
    },
    "tts_cloud": lambda cfg: {
        # 引擎选择跟端点形态走（cloud_engine_for_endpoint 单源判定）：
        # 百炼预设留空地址 → cosyvoice_cloud；兼容端点预设带地址 → openai_compat
        "tts.engine": factory.cloud_engine_for_endpoint(str(cfg["base_url"])),
        "tts.base_url": str(cfg["base_url"]),
        "tts.api_key": str(cfg["api_key"]),
        "tts.model": str(cfg["model"]),
    },
    # 视觉云端：OpenAI 兼容端点（qwen-vl 等）；vision.cloud=1 时 runtime 走云端会话
    "image": lambda cfg: {
        "vision.cloud": "1",
        "vision.cloud_base_url": str(cfg["base_url"]),
        "vision.cloud_api_key": str(cfg["api_key"]),
        "vision.cloud_model": str(cfg["model"]),
    },
    # 封面图片生成：消费方直接读本域启用配置与密钥，不经 settings 镜像，
    # 密钥不会进入设置快照（与视觉理解端点分开配置，模型互不占用）。
    "image_gen": lambda _cfg: {},
    # 配乐云端：bgm.engine 是生成分支开关；其余三键由 FunMusicEngine 消费
    "music_cloud": lambda cfg: {
        "bgm.engine": "music_cloud",
        "bgm.base_url": str(cfg["base_url"]),
        "bgm.api_key": str(cfg["api_key"]),
        "bgm.model": str(cfg["model"]),
    },
}

# 切回本地的恢复值 = 各域出厂本地档（_MIRROR 的逆）：引擎键回本地默认，
# 云端专属键（api_key/cloud_model/vision.cloud*）清零。
_LOCAL_RESTORE: dict[str, dict[str, str]] = {
    "asr_cloud": {"asr.engine": "audiocpp", "asr.api_key": "", "asr.base_url": ""},
    "tts_cloud": {
        "tts.engine": "edge",
        "tts.base_url": "",
        "tts.api_key": "",
        "tts.model": "",
    },
    "image": {"vision.cloud": "", "vision.cloud_api_key": "", "vision.cloud_model": ""},
    "image_gen": {},
    "music_cloud": {
        "bgm.engine": "acestep",
        "bgm.base_url": "",
        "bgm.api_key": "",
        "bgm.model": "",
    },
}


def register(router: Router, context: AppContext) -> None:
    router.register("engine_configs.list", lambda params: _list(context, params))
    router.register("engine_configs.create", lambda params: create(context, params))
    router.register("engine_configs.update", lambda params: update(context, params))
    router.register("engine_configs.delete", lambda params: delete(context, params))
    router.register("engine_configs.enable", lambda params: enable(context, params))
    router.register("engine_configs.test", lambda params: test(context, params))
    router.register("engine_configs.models", lambda params: list_models(context, params))


def _list(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    domain = str(params.get("domain", ""))
    _assert_domain(domain)
    return {"configs": configs_repo.list_by_domain(context.conn, domain)}


def create(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    domain, name, base_url, model = _fields(params)
    api_key = str(params.get("api_key", ""))
    config = configs_repo.create(context.conn, domain, name, base_url, api_key, model)
    if params.get("enable"):
        _enable(context, domain, str(config["id"]))
        refreshed = configs_repo.get(context.conn, str(config["id"]))
        if refreshed is not None:
            config = refreshed
    return config


def update(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    config_id = str(params.get("id", ""))
    name = str(params.get("name", "")).strip()
    if name == "":
        raise RpcDomainError(_ERR_BAD, "名称不能为空")
    existing = configs_repo.get(context.conn, config_id)
    if existing is None:
        raise RpcDomainError(_ERR_NOT_FOUND, f"配置不存在: {config_id}")
    base_url = str(params.get("base_url", "")).strip().rstrip("/")
    domain = str(existing["domain"])
    _assert_domain(domain)
    _reject_unused_base_url(domain, base_url)
    # 出参已无明文 key：空 api_key = 保持库中现值（桌面编辑不再回填明文）
    api_key = str(params.get("api_key", "")).strip()
    if api_key == "":
        api_key = configs_repo.get_secret(context.conn, config_id)
    model = str(params.get("model", "")).strip()
    if model == "":
        raise RpcDomainError(_ERR_BAD, "模型名不能为空：可手填模型 ID，或先拉取渠道模型列表")
    configs_repo.update(
        context.conn,
        config_id,
        name=name,
        base_url=base_url,
        api_key=api_key,
        model=model,
    )
    updated = configs_repo.get(context.conn, config_id)
    assert updated is not None, "更新后配置丢失"
    # 启用中的配置被编辑：镜像同步到 settings，保证即时生效
    if updated["enabled"]:
        _mirror(context, domain, updated)
    return updated


def delete(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    config_id = str(params.get("id", ""))
    existing = configs_repo.get(context.conn, config_id)
    if existing is None:
        raise RpcDomainError(_ERR_NOT_FOUND, f"配置不存在: {config_id}")
    if existing["enabled"]:
        raise RpcDomainError(_ERR_BAD, "启用中的配置不能删除，请先启用其他配置")
    configs_repo.delete(context.conn, config_id)
    return {"ok": True}


def enable(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """启用一条配置；带 local=true 时清空该域全部启用（切回本地引擎，选本地模型用）。"""
    if params.get("local"):
        domain = str(params.get("domain", "")).strip()
        _assert_domain(domain)
        configs_repo.clear_enabled(context.conn, domain)
        # 切回本地 = 云端镜像的逆操作：只清启用不回写设置键，镜像残留会让
        # 运行时继续把素材送进云端（P1-2 实锤：清启用后 asr.engine 仍是
        # dashscope_cloud——开关显示本地、计费与外发照旧）。恢复值 = 出厂
        # 本地档；界面在切回后紧接着显式选本地模型，会再覆盖一遍。
        restore = dict(_LOCAL_RESTORE.get(domain, {}))
        for key, value in restore.items():
            _store_setting(context.conn, context.settings, key, value)
        return {"ok": True}
    config_id = str(params.get("id", ""))
    existing = configs_repo.get(context.conn, config_id)
    if existing is None:
        raise RpcDomainError(_ERR_NOT_FOUND, f"配置不存在: {config_id}")
    domain = str(existing["domain"])
    # 库里可能留着已下架的域（video 从前能建档）：启用要说清「域不支持」，不许炸成内部错
    _assert_domain(domain)
    configs_repo.set_enabled(context.conn, domain, config_id)
    _mirror(context, domain, existing)
    enabled = configs_repo.get(context.conn, config_id)
    assert enabled is not None
    return enabled


def test(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """连通性测试：按域发一次真实最小请求（LLM ping / ASR 短音频转写 / TTS 单字合成 / VL 单图）。

    带 id 且 api_key 留空时用库中现值——出参脱敏后前端不再持有明文 key，
    「测连接/自检」改走服务端内部取值（与 _mirror 同一扇入口，不落日志）。
    """
    domain = str(params.get("domain") or "").strip()
    base_url = str(params.get("base_url", ""))
    api_key = str(params.get("api_key", ""))
    model = str(params.get("model", ""))
    config_id = str(params.get("id", ""))
    if config_id != "" and api_key.strip() == "":
        api_key = configs_repo.get_secret(context.conn, config_id)
    if domain in ("", "llm"):
        return _test_llm(base_url, api_key, model)
    if domain == "asr_cloud":
        return _test_asr(api_key, model, base_url)
    if domain == "tts_cloud":
        return _test_tts(
            api_key,
            model,
            base_url,
            settings=context.settings,
            voice=str(params.get("voice") or ""),
        )
    if domain == "image":
        return _test_vision(base_url, api_key, model)
    if domain == "music_cloud":
        # 音乐生成没有零成本探针：真测就是生成一首并计费。界面不提供此按钮，
        # 直接调 RPC 也如实拒绝，不返回假的「连接正常」。
        return {
            "ok": False,
            "latency_s": None,
            "error": "音乐生成没有免费连通测试：保存并启用后生成一首验证（会计费）",
        }
    if domain == "image_gen":
        # 图片生成同样没有零成本探针：真测就是生成一张并计费。
        return {
            "ok": False,
            "latency_s": None,
            "error": "图片生成没有免费连通测试：保存并启用后导出成片验证（会计费）",
        }
    raise RpcDomainError(_ERR_BAD, f"不支持的能力域: {domain}")


def list_models(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """拉取渠道可用模型；模型名最终仍允许用户手填，列表只是候选而非白名单。"""
    domain = str(params.get("domain", "")).strip()
    _assert_domain(domain)
    base_url = str(params.get("base_url", "")).strip().rstrip("/")
    api_key = str(params.get("api_key", "")).strip()
    config_id = str(params.get("id", "")).strip()
    if config_id != "" and api_key == "":
        api_key = configs_repo.get_secret(context.conn, config_id)

    if domain in {"image", "llm", "image_gen"} and base_url == "":
        return {"ok": False, "models": [], "error": "先填写 API 地址，再拉取模型列表"}

    try:
        if is_dashscope_native(base_url):
            models = _list_native_models(base_url, api_key, domain)
        else:
            if base_url == "":
                return {"ok": False, "models": [], "error": "兼容渠道需要先填写 API 地址"}
            models = _list_openai_models(base_url, api_key)
    except RpcDomainError:
        raise
    except Exception as exc:  # noqa: BLE001 - 拉取失败要回到表单，而不是让弹窗崩掉
        return {
            "ok": False,
            "models": [],
            "error": mask_key(f"{type(exc).__name__}: {exc}", api_key)[:400],
        }
    return {"ok": True, "models": models, "error": None}


def _get_json(url: str, api_key: str) -> Any:
    request = urllib.request.Request(
        url, headers=auth_headers(api_key, accept="application/json")
    )
    try:
        with urllib.request.urlopen(request, timeout=_MODEL_LIST_TIMEOUT_S) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = mask_key(read_error_body(exc, limit=300), api_key)
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def _native_domain_matches(domain: str, model: dict[str, Any]) -> bool:
    model_id = str(model.get("model", "")).lower()
    capabilities = {str(item).upper() for item in (model.get("capabilities") or [])}
    if domain == "asr_cloud":
        return "ASR" in capabilities or any(
            token in model_id
            for token in ("asr", "paraformer", "sensevoice", "fun-asr", "speech")
        )
    if domain == "tts_cloud":
        return "TTS" in capabilities or any(
            token in model_id for token in ("tts", "cosyvoice", "speech")
        )
    if domain == "image":
        return "VU" in capabilities or any(
            token in model_id for token in ("vl", "vision", "omni", "image", "ocr")
        )
    if domain == "image_gen":
        return bool(capabilities & {"T2I", "I2I"}) or any(
            token in model_id
            for token in (
                "image", "wanx", "wan2", "flux", "seedream", "dall",
                "kolors", "imagen", "stable", "sd",
            )
        )
    if domain == "llm":
        return "TG" in capabilities
    if domain == "music_cloud":
        return "music" in model_id
    return True


def _list_native_models(base_url: str, api_key: str, domain: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page_no in range(1, 11):
        endpoint = resolve_dashscope_endpoint(base_url, "/models")
        url = f"{endpoint}?{urlencode({'page_no': page_no, 'page_size': 100})}"
        data = _get_json(url, api_key)
        output = data.get("output") if isinstance(data, dict) else None
        if not isinstance(output, dict):
            break
        page_items = output.get("models") or []
        if not isinstance(page_items, list):
            break
        items.extend(item for item in page_items if isinstance(item, dict))
        total = int(output.get("total") or 0)
        if not page_items or (total and len(items) >= total):
            break

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        model_id = str(item.get("model", "")).strip()
        if not model_id or model_id in seen or not _native_domain_matches(domain, item):
            continue
        seen.add(model_id)
        models.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id),
                "capabilities": [str(x) for x in (item.get("capabilities") or [])],
            }
        )
    return models


def _openai_models_endpoint(base_url: str) -> str:
    raw = base_url.strip().rstrip("/")
    for suffix in (
        "/images/generations",
        "/images/edits",
        "/chat/completions",
        "/audio/transcriptions",
        "/audio/speech",
    ):
        if raw.endswith(suffix):
            raw = raw[: -len(suffix)]
    if raw.endswith("/models"):
        return raw
    return f"{raw}/models"


def _list_openai_models(base_url: str, api_key: str) -> list[dict[str, Any]]:
    data = _get_json(_openai_models_endpoint(base_url), api_key)
    raw_items = (
        data.get("data") or data.get("models") or []
        if isinstance(data, dict)
        else data
    )
    if not isinstance(raw_items, list):
        return []

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        if isinstance(item, str):
            model_id = item.strip()
            name = model_id
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("model") or "").strip()
            name = str(item.get("name") or model_id)
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "name": name, "capabilities": []})
    return models


def _test_llm(base_url: str, api_key: str, model: str) -> dict[str, Any]:
    if base_url == "" or model == "":
        raise RpcDomainError(_ERR_BAD, "base_url 与 model 不能为空")
    try:
        # 键名出自镜像表：自检构造的设置与启用写入的是同一份，改键名不会只改一处
        client = client_for(
            _MIRROR["llm"]({"base_url": base_url, "api_key": api_key, "model": model}),
            min_timeout_s=_SELFTEST_TIMEOUT_S,
            # 用户在等这一下：连不上当场报，不走长任务的退避（那是 5+15 秒的白等）
            retry=False,
        )
        latency = client.ping()
    except LlmUnavailable as exc:
        return {"ok": False, "latency_s": None, "error": str(exc)}
    return {"ok": True, "latency_s": round(latency, 2), "error": None}


def _test_asr(api_key: str, model: str, base_url: str = "") -> dict[str, Any]:
    """ASR 连通：随包真人语音短样例走一次同步切片转写（端到端可信）。

    引擎按端点形态分派（与镜像/自检同一判据）：空地址走百炼 SDK，非空走
    标准 OpenAI 音频转写。不能用静音 wav 探路：百炼对无词音频返回
    CLIENT_ERRORASR_RESPONSE_HAVE_NO_WORDS，连通成功也会被误判为失败；
    随包 ``ping_zh.wav`` 是真人语音，能同时验证鉴权、上传、识别与时间戳解析，
    又比 14 秒自检样例短，连接测试不必等完整一段自检音频。
    """
    import time

    from dramaclip.engines.analysis.transcriber import (
        DashscopeCloudAsrEngine,
        OpenaiCompatAsrEngine,
    )
    from dramaclip.engines.selftest import ping_wav

    if api_key.strip() == "" or model.strip() == "":
        return {"ok": False, "latency_s": None, "error": "API Key 与模型不能为空"}
    engine_name = asr_cloud_engine(base_url)
    sample = ping_wav()
    if not sample.is_file():
        return {
            "ok": False,
            "latency_s": None,
            "error": f"随包 ASR 连通样例缺失：{sample}——安装包不完整，请重装",
        }
    started = time.monotonic()
    try:
        engine: OpenaiCompatAsrEngine | DashscopeCloudAsrEngine
        if engine_name == "openai_compat_asr":
            engine = OpenaiCompatAsrEngine(
                api_key=api_key, model=model, base_url=base_url
            )
        else:
            engine = DashscopeCloudAsrEngine(
                api_key=api_key, model=model, base_url=base_url
            )
        segments = engine.transcribe(sample)
    except Exception as exc:  # noqa: BLE001 - 连通失败是一条诚实结果
        return {"ok": False, "latency_s": None, "error": str(exc)[:300]}
    if not any(str(getattr(segment, "text", "")).strip() for segment in segments):
        return {
            "ok": False,
            "latency_s": None,
            "error": "转写结果为空——随包连通样例是真人语音，空结果说明识别链没有真跑通",
        }
    return {"ok": True, "latency_s": round(time.monotonic() - started, 2), "error": None}


def _test_tts(
    api_key: str,
    model: str,
    base_url: str = "",
    *,
    settings: dict[str, Any] | None = None,
    voice: str = "",
) -> dict[str, Any]:
    """TTS 连通：合成单字「好」落临时文件。引擎按端点形态分派（与镜像同一判据）。"""
    import time

    if api_key.strip() == "" or model.strip() == "":
        return {"ok": False, "latency_s": None, "error": "API Key 与模型不能为空"}
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            engine_name = factory.cloud_engine_for_endpoint(base_url)
            chosen_voice = voice.strip()
            if not chosen_voice and settings is not None:
                # 与正式配音同一个解析顺序，避免连接测试用代码默认音、出片却继承
                # 旧本地音色而失败。表单里的未保存模型优先于 settings 旧模型。
                resolution_settings = {**settings, "tts.model": model}
                chosen_voice = voice_chain.resolve(
                    engine=engine_name, settings=resolution_settings
                ).voice
                if engine_name == "cosyvoice_cloud":
                    chosen_voice = cloud_voices.reconcile_voice(model, chosen_voice)
            factory.create(
                engine_name,
                api_key=api_key,
                model=model,
                base_url=base_url,
            ).synthesize("好", chosen_voice, Path(tmp) / "ping.wav")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "latency_s": None, "error": str(exc)[:300]}
    return {"ok": True, "latency_s": round(time.monotonic() - started, 2), "error": None}


# 32×32 白色 PNG（95 字节）。百炼 qwen-vl 系硬性要求高/宽 >10，
# 原先 1×1 探测图会被直接判 400「height:1 or width:1 must be larger than 10」。
_VISION_PROBE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJklEQVR42u3NMQ0AAAwDoPo33arYsQQM"
    "kB6LQCAQCAQCgUAg+BIMi1X0ptsIcT0AAAAASUVORK5CYII="
)


def _test_vision(base_url: str, api_key: str, model: str) -> dict[str, Any]:
    """视觉连通：32×32 图走一次多模态 chat（OpenAI 兼容端点）。"""
    import time

    if base_url.strip() == "" or api_key.strip() == "" or model.strip() == "":
        return {"ok": False, "latency_s": None, "error": "接口地址、API Key 与模型不能为空"}
    # 32×32 白色 PNG，只为验证鉴权与多模态通路
    pixel = _VISION_PROBE_PNG_B64
    payload = json_body({
        "model": model,
        "max_tokens": 16,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{pixel}"}},
                {"type": "text", "text": "用两个字回答这张图的颜色"},
            ],
        }],
    })
    started = time.monotonic()
    request = urllib.request.Request(
        chat_endpoint(base_url),
        data=payload,
        headers=auth_headers(api_key.strip()),
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = mask_key(read_error_body(exc, limit=200), api_key.strip())
        return {"ok": False, "latency_s": None, "error": f"HTTP {exc.code}: {detail}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "latency_s": None, "error": str(exc)[:300]}
    return {"ok": True, "latency_s": round(time.monotonic() - started, 2), "error": None}


def _fields(params: dict[str, Any]) -> tuple[str, str, str, str]:
    domain = str(params.get("domain", "")).strip()
    name = str(params.get("name", "")).strip()
    base_url = str(params.get("base_url", "")).strip().rstrip("/")
    model = str(params.get("model", "")).strip()
    _assert_domain(domain)
    _reject_unused_base_url(domain, base_url)
    if name == "":
        raise RpcDomainError(_ERR_BAD, "名称不能为空")
    if model == "":
        raise RpcDomainError(_ERR_BAD, "模型名不能为空：可手填模型 ID，或先拉取渠道模型列表")
    return domain, name, base_url, model


def _reject_unused_base_url(domain: str, base_url: str) -> None:
    """不消费的字段直接拒绝，不静默丢弃：静默丢弃等于让业主填了一个永远不生效的框。"""
    if base_url.strip() != "" and "base_url" not in _DOMAIN_FIELDS[domain]:
        raise RpcDomainError(_ERR_BAD, f"{domain} 用不上接口地址：该域由服务商 SDK 固定端点发起")


def _assert_domain(domain: str) -> None:
    if domain not in _DOMAINS:
        raise RpcDomainError(_ERR_BAD, f"不支持的能力域: {domain}")


def _enable(context: AppContext, domain: str, config_id: str) -> None:
    configs_repo.set_enabled(context.conn, domain, config_id)
    updated = configs_repo.get(context.conn, config_id)
    if updated is not None:
        _mirror(context, domain, updated)


def _mirror(context: AppContext, domain: str, config: dict[str, Any]) -> None:
    """启用配置同步到既有设置键：非敏感值落库，密钥只更新运行时快照。

    出参 dict 已脱敏（无明文 api_key），真值从 engine_configs 内部取得，不外发。
    """
    cfg = {**config, "api_key": configs_repo.get_secret(context.conn, str(config["id"]))}
    mirrored = _MIRROR[domain](cfg)
    for key, value in mirrored.items():
        _store_setting(context.conn, context.settings, key, str(value))
    if domain == "tts_cloud":
        _mirror_tts_voice(context, str(cfg["model"]), str(mirrored["tts.engine"]))


def _mirror_tts_voice(context: AppContext, model: str, engine_name: str) -> None:
    """启用云端 TTS 时把音色键校正到当前模型体系。

    引擎专属键为空时允许继承兼容的旧全局云端音色；本地/Edge/跨代系统音色不迁移。
    用户已填的未知克隆 ID 不覆盖；v3.5 无系统默认时写空串，由正式合成给出明确引导。
    """
    if engine_name != "cosyvoice_cloud":
        return
    voice_key = f"tts.voice.{engine_name}"
    current = str(context.settings.get(voice_key) or "").strip()
    if not current:
        legacy = str(context.settings.get("tts.voice") or "").strip()
        if cloud_voices.legacy_voice_allowed(engine_name, legacy, model):
            current = legacy
    reconciled = cloud_voices.reconcile_voice(model, current)
    if reconciled != str(context.settings.get(voice_key) or ""):
        _store_setting(context.conn, context.settings, voice_key, reconciled)
