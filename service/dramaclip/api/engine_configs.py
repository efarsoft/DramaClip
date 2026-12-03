"""engine_configs 命名空间：云端/服务端点配置的多实例管理（单启用）。

启用即镜像：配置生效时把连接要素写进对应域的既有设置键（llm.* / asr.* / tts.* /
vision.cloud*），运行时消费方零改动——引擎选择仍是设置键语义，配置表只是另一只手。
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

from dramaclip.api.context import AppContext
from dramaclip.engines.analysis.asr.endpoint import cloud_engine_for_endpoint as asr_cloud_engine
from dramaclip.engines.semantic.llm_client import LlmUnavailable, client_for
from dramaclip.engines.tts import factory
from dramaclip.infra import config
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_BAD = -32310
_ERR_NOT_FOUND = -32311
# 自检走同一条构造路径，所以 30s 只是下限：界面把超时填大，这里跟着大
_SELFTEST_TIMEOUT_S = 30.0

# 域 → 该域真正被消费的字段；表里没有的字段一律拒收，不静默丢弃。
# asr_cloud 的地址是形态开关：留空=百炼 SDK 固定端点（qwen-audio 系），
# 填了=标准 OpenAI 音频转写端点（/audio/transcriptions）；tts_cloud 同理
# （留空=百炼 SDK 端点，填了=/audio/speech）。music_cloud 的地址是
# Fun-Music 生成端点（Workspace 级 MaaS 地址，必须可填）。
_DOMAIN_FIELDS: dict[str, tuple[str, ...]] = {
    "llm": ("base_url", "api_key", "model"),
    "image": ("base_url", "api_key", "model"),
    "asr_cloud": ("base_url", "api_key", "model"),
    "tts_cloud": ("base_url", "api_key", "model"),
    # 云端配乐：Fun-Music 的服务地址按 Workspace 走，必须可填；BGM 生成
    # 由 bgm.generate 读 bgm.engine 镜像后走云端分支。
    "music_cloud": ("base_url", "api_key", "model"),
}
_DOMAINS = tuple(_DOMAIN_FIELDS)


def remirror_enabled(conn: sqlite3.Connection, settings: dict[str, str]) -> int:
    """启动自愈：启用中的云端配置重镜像到 settings 键，返回有变化的域数。

    修「配置卡密钥有效、settings 键空/陈旧」的历史失同步（装测实锤：镜像键
    与配置库两张账，任务侧读 settings——不同步时引擎中心处处正常、出片报
    需要 API Key）。镜像只是缓存，引擎配置库才是真相源；本地态（该域无启用
    配置，enable(local) 已清零）不碰，不会把云端复活过本地选择。
    """
    from dramaclip.infra.storage.repos import engine_configs as configs_repo  # noqa: PLC0415
    from dramaclip.infra.storage.repos import settings as settings_repo  # noqa: PLC0415

    healed = 0
    for domain in _DOMAINS:
        for cfg_row in configs_repo.list_by_domain(conn, domain):
            if cfg_row.get("enabled") != 1:
                continue
            cfg = {**cfg_row, "api_key": configs_repo.get_secret(conn, str(cfg_row["id"]))}
            for key, value in _MIRROR[domain](cfg).items():
                value = str(value)
                if settings.get(key) != value:
                    settings_repo.set_value(conn, key, value)
                    settings[key] = value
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
        # 云模型走专属键：asr.model 是 faster_whisper 的档位键（small/medium…），
        # 曾被镜像覆写成 qwen 系名字——切回本地后 whisper 拿云模型名当档位直接炸
        # （P1-2 实锤）。云端不碰本地档位键，切回本地零损失。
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
    "asr_cloud": {"asr.engine": "faster_whisper", "asr.api_key": "", "asr.base_url": ""},
    "tts_cloud": {
        "tts.engine": "edge",
        "tts.base_url": "",
        "tts.api_key": "",
        "tts.model": "",
    },
    "image": {"vision.cloud": "", "vision.cloud_api_key": "", "vision.cloud_model": ""},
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
    configs_repo.update(
        context.conn,
        config_id,
        name=name,
        base_url=base_url,
        api_key=api_key,
        model=str(params.get("model", "")),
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
        from dramaclip.infra.storage.repos import settings as settings_repo

        restore = dict(_LOCAL_RESTORE.get(domain, {}))
        # 旧库兼容：云端镜像曾把 whisper 档位覆写成 qwen 系名字——识别后
        # 回出厂档（升级一次性自愈；新库走专属键后不再发生）
        if domain == "asr_cloud" and str(context.settings.get("asr.model", "")).startswith(
            "qwen-audio"
        ):
            restore["asr.model"] = str(config.DEFAULTS["asr.model"])
        for key, value in restore.items():
            settings_repo.set_value(context.conn, key, value)
            context.settings[key] = value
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
        return _test_tts(api_key, model, base_url)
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
    raise RpcDomainError(_ERR_BAD, f"不支持的能力域: {domain}")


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
            engine = DashscopeCloudAsrEngine(api_key=api_key, model=model)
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


def _test_tts(api_key: str, model: str, base_url: str = "") -> dict[str, Any]:
    """TTS 连通：合成单字「好」落临时文件。引擎按端点形态分派（与镜像同一判据）。"""
    import time

    from dramaclip.engines.tts import factory

    if api_key.strip() == "" or model.strip() == "":
        return {"ok": False, "latency_s": None, "error": "API Key 与模型不能为空"}
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            engine_name = factory.cloud_engine_for_endpoint(base_url)
            factory.create(
                engine_name,
                api_key=api_key,
                model=model,
                base_url=base_url,
            ).synthesize("好", "", Path(tmp) / "ping.wav")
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
    payload = json.dumps({
        "model": model,
        "max_tokens": 16,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{pixel}"}},
                {"type": "text", "text": "用两个字回答这张图的颜色"},
            ],
        }],
    }).encode()
    started = time.monotonic()
    request = urllib.request.Request(
        f"{base_url.strip().rstrip('/')}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key.strip()}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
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
    """启用配置镜像到既有设置键：消费方读的还是原设置键，零改动。

    出参 dict 已脱敏（无明文 api_key），镜像在建库取真值——内部通道，不外发。
    """
    from dramaclip.infra.storage.repos import settings as settings_repo

    cfg = {**config, "api_key": configs_repo.get_secret(context.conn, str(config["id"]))}
    for key, value in _MIRROR[domain](cfg).items():
        settings_repo.set_value(context.conn, key, value)
        context.settings[key] = value
