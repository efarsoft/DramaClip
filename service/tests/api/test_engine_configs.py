"""api.engine_configs：多实例 CRUD、同域单启用、LLM 域镜像 settings。"""

from __future__ import annotations

import base64
import inspect
import json
import re
import sqlite3
import struct
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import Any

from dramaclip.api import engine_configs as engine_configs_api
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.transport.rpc import Router, RpcRequest


class Harness:
    def __init__(self, conn: sqlite3.Connection, settings: dict[str, str]) -> None:
        self.context = SimpleNamespace(conn=conn, settings=settings)
        self.router = Router()
        engine_configs_api.register(self.router, self.context)  # type: ignore[arg-type]

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        return self.router.dispatch(RpcRequest(id=method, method=method, params=params)).result

    def error_code(self, method: str, params: dict[str, Any]) -> int | None:
        response = self.router.dispatch(RpcRequest(id=method, method=method, params=params))
        return None if response.error is None else response.error.code


def _create(harness: Harness, name: str = "a", **overrides: str) -> dict[str, Any]:
    params: dict[str, Any] = {
        "domain": "llm",
        "name": name,
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test-1234",
        "model": "qwen-plus",
    }
    params.update(overrides)
    result: dict[str, Any] = harness.rpc("engine_configs.create", params)
    return result


def test_create_and_list_by_domain(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    created = _create(harness)
    assert created["enabled"] == 0
    # 短 key（≤8 位）全遮蔽，长 key 首尾各保留 4 位
    assert created["api_key_masked"] == "sk-t••••1234"
    long_one = _create(harness, "b", api_key="sk-abcdefghijkl")
    masked = long_one["api_key_masked"]
    assert masked.startswith("sk-a") and masked.endswith("ijkl")
    configs = harness.rpc("engine_configs.list", {"domain": "llm"})["configs"]
    assert [c["id"] for c in configs] == [created["id"], long_one["id"]]


def test_plaintext_key_never_leaves_the_api(memory_db: sqlite3.Connection) -> None:
    """裁决「密钥不回显」：create/list/update/enable 四条出参都只带掩码，无明文键。"""
    harness = Harness(memory_db, {})
    created = _create(harness)
    updated = harness.rpc(
        "engine_configs.update",
        {"id": created["id"], "name": "a", "base_url": "https://x/v1", "api_key": "", "model": "m"},
    )
    enabled = harness.rpc("engine_configs.enable", {"id": created["id"]})
    listed = harness.rpc("engine_configs.list", {"domain": "llm"})
    for name, payload in {
        "create": created,
        "list": listed["configs"][0],
        "update": updated,
        "enable": enabled,
    }.items():
        assert "api_key" not in payload, f"{name} 出参仍带明文键"
        assert "sk-test-1234" not in json.dumps(payload, ensure_ascii=False), name


def test_update_with_blank_key_keeps_the_stored_secret(memory_db: sqlite3.Connection) -> None:
    """出参脱敏后编辑弹窗不再回填明文：留空 = 保持库中现值，改其他字段不受影响。"""
    harness = Harness(memory_db, {})
    created = _create(harness)
    updated = harness.rpc(
        "engine_configs.update",
        {
            "id": created["id"],
            "name": "改名",
            "base_url": "https://new.example/v1",
            "api_key": "",
            "model": "qwen-max",
        },
    )
    assert updated["name"] == "改名"
    assert updated["api_key_masked"] == "sk-t••••1234"
    assert configs_repo.get_secret(memory_db, str(created["id"])) == "sk-test-1234"


def test_update_with_new_key_replaces_the_stored_secret(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    created = _create(harness)
    harness.rpc(
        "engine_configs.update",
        {
            "id": created["id"],
            "name": "a",
            "base_url": "https://x/v1",
            "api_key": "sk-brand-new-9999",
            "model": "m",
        },
    )
    assert configs_repo.get_secret(memory_db, str(created["id"])) == "sk-brand-new-9999"


def test_enable_is_single_per_domain(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    first = _create(harness, "first")
    second = _create(harness, "second")
    harness.rpc("engine_configs.enable", {"id": first["id"]})
    harness.rpc("engine_configs.enable", {"id": second["id"]})
    listed = harness.rpc("engine_configs.list", {"domain": "llm"})["configs"]
    enabled = {c["name"] for c in listed if c["enabled"] == 1}
    assert enabled == {"second"}


def test_enable_llm_mirrors_settings(memory_db: sqlite3.Connection) -> None:
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(harness)
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["llm.base_url"] == "https://api.example.com/v1"
    assert mirrored["llm.model"] == "qwen-plus"
    assert mirrored.get("llm.api_key", "") == ""
    assert settings["llm.api_key"] == "sk-test-1234"


def test_delete_enabled_config_rejected(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    config = _create(harness)
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    assert harness.error_code("engine_configs.delete", {"id": config["id"]}) == -32310


def test_update_active_config_resyncs_mirror(memory_db: sqlite3.Connection) -> None:
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(harness)
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    harness.rpc(
        "engine_configs.update",
        {
            "id": config["id"],
            "name": "a",
            "base_url": "https://new.example.com/v1",
            "api_key": "sk-2",
            "model": "qwen-max",
        },
    )
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["llm.base_url"] == "https://new.example.com/v1"
    assert mirrored["llm.model"] == "qwen-max"
    assert mirrored.get("llm.api_key", "") == ""
    assert settings["llm.api_key"] == "sk-2"


def test_unknown_domain_rejected(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    assert harness.error_code("engine_configs.create", {"domain": "nope", "name": "x"}) == -32310
    assert harness.error_code("engine_configs.list", {"domain": "nope"}) == -32310


def test_video_domain_is_gone(memory_db: sqlite3.Connection) -> None:
    """video 从来没有消费方：镜像表里没它、界面上没它，却能建档能「启用」——启用写完空表。

    留着它等于给业主一个点了没反应的按钮；视觉走的域是 image。
    """
    harness = Harness(memory_db, {})
    for method, params in {
        "engine_configs.create": {"domain": "video", "name": "x", "api_key": "k", "model": "m"},
        "engine_configs.list": {"domain": "video"},
        "engine_configs.test": {"domain": "video", "base_url": "https://x", "model": "m"},
    }.items():
        assert harness.error_code(method, params) == -32310, method


def test_enabling_a_retired_domain_row_fails_loudly(memory_db: sqlite3.Connection) -> None:
    """老库里若留着 video 行（这域从前能建档），启用要说清「域不支持」，不许抛 KeyError。"""
    legacy = configs_repo.create(memory_db, "video", "旧行", "", "sk-x", "m")
    harness = Harness(memory_db, {})
    assert harness.error_code("engine_configs.enable", {"id": legacy["id"]}) == -32310


def test_asr_cloud_accepts_endpoint_switch_and_mirrors_it(memory_db: sqlite3.Connection) -> None:
    """asr_cloud 地址是形态开关：空=百炼 SDK，非空=标准 OpenAI 转写。

    不能静默丢弃地址——业主填了兼容端点却按 SDK 默认端点跑，失败时没人知道
    为什么。这里同时验写库与启用镜像，避免界面/后端两本账。
    """
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="asr_cloud",
        base_url="https://api.siliconflow.cn/v1",
        model="FunAudioLLM/SenseVoiceSmall",
    )
    assert config["base_url"] == "https://api.siliconflow.cn/v1"
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["asr.engine"] == "openai_compat_asr"
    assert mirrored["asr.base_url"] == "https://api.siliconflow.cn/v1"
    assert mirrored["asr.cloud_model"] == "FunAudioLLM/SenseVoiceSmall"

    # 同一域再启用百炼固定端点：引擎键与地址一起翻回 SDK 形态
    bailian = _create(
        harness, name="b", domain="asr_cloud", base_url="", model="qwen-audio-3.1-asr-flash"
    )
    harness.rpc("engine_configs.enable", {"id": bailian["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["asr.engine"] == "dashscope_cloud"
    assert mirrored["asr.base_url"] == ""
    assert mirrored["asr.cloud_model"] == "qwen-audio-3.1-asr-flash"


def test_llm_key_names_have_a_single_home() -> None:
    """llm.* 三键的写法只许出现在镜像表里：自检构造与镜像写入读同一份，否则改一处漏一处。"""
    source = inspect.getsource(engine_configs_api)
    assert sorted(re.findall(r'"(llm\.[a-z_]+)"', source)) == [
        "llm.api_key",
        "llm.base_url",
        "llm.model",
    ]


class _FakeOpenAI(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - http.server 命名约定
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": "pong"}}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        return


def test_test_reaches_a_live_llm_endpoint(memory_db: sqlite3.Connection) -> None:
    """「测试连接」必须真打到 OpenAI 兼容端点并量出往返：ping() 唯一的可达入口就是这条。"""
    server = HTTPServer(("127.0.0.1", 0), _FakeOpenAI)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        harness = Harness(memory_db, {})
        result = harness.rpc(
            "engine_configs.test",
            {
                "base_url": f"http://127.0.0.1:{server.server_port}",
                "api_key": "sk-test",
                "model": "fake",
            },
        )
        assert result["ok"] is True
        assert result["error"] is None
        assert result["latency_s"] is not None
    finally:
        server.shutdown()


def test_test_reports_unreachable_endpoint_without_raising(
    memory_db: sqlite3.Connection,
) -> None:
    """连不上是 UI 要显示的结论，不是 RPC 异常——弹窗就地报错，不炸整页。"""
    harness = Harness(memory_db, {})
    result = harness.rpc(
        "engine_configs.test",
        {"base_url": "http://127.0.0.1:9", "api_key": "", "model": "x"},
    )
    assert result["ok"] is False
    assert result["error"]


# ── 云端域镜像：启用配置写进既有设置键，运行时消费方零改动 ─────────────────────


def test_enable_asr_cloud_mirrors_three_keys(memory_db: sqlite3.Connection) -> None:
    """云模型走专属键 asr.cloud_model：asr.model 是 faster_whisper 的档位键，
    曾被镜像覆写成 qwen 系名字——切回本地后 whisper 拿云名当档位直接炸（P1-2）。"""
    settings: dict[str, str] = {"asr.model": "medium"}  # 用户先选好的本地档位
    harness = Harness(memory_db, settings)
    config = _create(harness, domain="asr_cloud", base_url="", model="qwen-audio-3.1-asr-flash")
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["asr.engine"] == "dashscope_cloud"
    assert mirrored.get("asr.api_key", "") == ""
    assert mirrored["asr.base_url"] == ""
    assert mirrored["asr.cloud_model"] == "qwen-audio-3.1-asr-flash"
    assert settings["asr.api_key"] == "sk-test-1234"
    assert settings["asr.model"] == "medium", "云端启用不得覆写本地 whisper 档位"


def test_enable_tts_cloud_mirrors_three_keys(memory_db: sqlite3.Connection) -> None:
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(harness, domain="tts_cloud", base_url="", model="cosyvoice-v2")
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["tts.engine"] == "cosyvoice_cloud"
    assert mirrored.get("tts.api_key", "") == ""
    assert mirrored["tts.model"] == "cosyvoice-v2"
    assert settings["tts.api_key"] == "sk-test-1234"


def test_enable_tts_cloud_writes_model_matching_voice_and_replaces_legacy_local(
    memory_db: sqlite3.Connection,
) -> None:
    settings: dict[str, str] = {"tts.voice": "zf_003"}
    settings_repo.set_value(memory_db, "tts.voice", "zf_003")
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="tts_cloud",
        base_url="",
        model="cosyvoice-v3-flash",
    )

    harness.rpc("engine_configs.enable", {"id": config["id"]})

    assert settings["tts.voice.cosyvoice_cloud"] == "longanyang"
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["tts.voice.cosyvoice_cloud"] == "longanyang"
    # 旧全局键保留给本地引擎；云端解析不得回退使用它。
    assert mirrored["tts.voice"] == "zf_003"


def test_enable_qwen_31_tts_writes_v31_voice(memory_db: sqlite3.Connection) -> None:
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="tts_cloud",
        base_url="",
        model="qwen-audio-3.1-tts-flash",
    )

    harness.rpc("engine_configs.enable", {"id": config["id"]})

    assert settings["tts.voice.cosyvoice_cloud"] == "longanhuan_v3.1"


def test_enable_cosyvoice_v35_clears_system_voice_and_keeps_custom(
    memory_db: sqlite3.Connection,
) -> None:
    settings: dict[str, str] = {
        "tts.voice.cosyvoice_cloud": "longanyang",
        "tts.voice": "zf_003",
    }
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="tts_cloud",
        base_url="",
        model="cosyvoice-v3.5-flash",
    )

    harness.rpc("engine_configs.enable", {"id": config["id"]})

    assert settings["tts.voice.cosyvoice_cloud"] == ""

    custom = _create(
        harness,
        name="custom",
        domain="tts_cloud",
        base_url="",
        model="cosyvoice-v3.5-flash",
    )
    settings["tts.voice.cosyvoice_cloud"] = "cosyvoice-v3.5-flash-vc-custom"
    harness.rpc("engine_configs.enable", {"id": custom["id"]})
    assert settings["tts.voice.cosyvoice_cloud"] == "cosyvoice-v3.5-flash-vc-custom"


def test_enable_tts_compat_endpoint_mirrors_engine_and_base_url(
    memory_db: sqlite3.Connection,
) -> None:
    """兼容端点配置启用：地址非空 → tts.engine=openai_compat，地址本体一并镜像。

    地址是形态开关（factory.cloud_engine_for_endpoint 单源判定）：同域里
    百炼（空地址）与兼容端点（带地址）并存，启用哪条定哪个引擎。
    """
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="tts_cloud",
        base_url="https://api.siliconflow.cn/v1",
        model="FunAudioLLM/CosyVoice2-0.5B",
    )
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["tts.engine"] == "openai_compat"
    assert mirrored["tts.base_url"] == "https://api.siliconflow.cn/v1"
    assert mirrored["tts.model"] == "FunAudioLLM/CosyVoice2-0.5B"

    # 切回百炼配置：引擎键与地址随之翻转——同一域两条配置互斥生效
    bailian = _create(harness, name="b", domain="tts_cloud", base_url="", model="cosyvoice-v2")
    harness.rpc("engine_configs.enable", {"id": bailian["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["tts.engine"] == "cosyvoice_cloud"
    assert mirrored["tts.base_url"] == ""


def test_enable_local_tts_clears_compat_endpoint_address(memory_db: sqlite3.Connection) -> None:
    """切回本地：兼容端点地址一并清零——残留地址会让下次启用的镜像读到旧端点。"""
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="tts_cloud",
        base_url="https://api.siliconflow.cn/v1",
        model="FunAudioLLM/CosyVoice2-0.5B",
    )
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    harness.rpc("engine_configs.enable", {"domain": "tts_cloud", "local": True})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["tts.engine"] == "edge"
    assert mirrored["tts.base_url"] == ""
    assert mirrored.get("tts.api_key", "") == ""


def test_tts_connection_dispatches_by_endpoint_shape(monkeypatch: Any) -> None:
    """连通测试按端点形态分派引擎（与镜像同一判据）：带地址走兼容端点构造。"""
    from dramaclip.engines.tts import factory

    captured: dict[str, Any] = {}

    class _Fake:
        def synthesize(self, text: str, voice: str, out: Any) -> Any:
            captured["text"] = text
            return out

    def _fake_create(engine: str, models_dir: Any = None, **kwargs: Any) -> _Fake:
        captured["engine"] = engine
        captured.update(kwargs)
        return _Fake()

    monkeypatch.setattr(factory, "create", _fake_create)

    result = engine_configs_api._test_tts("sk-x", "FunAudioLLM/CosyVoice2-0.5B", "https://sf/v1")
    assert result["ok"] is True
    assert captured["engine"] == "openai_compat"
    assert captured["base_url"] == "https://sf/v1"
    assert captured["text"] == "好"

    # 空地址走百炼形态
    result = engine_configs_api._test_tts("sk-x", "cosyvoice-v2", "")
    assert result["ok"] is True
    assert captured["engine"] == "cosyvoice_cloud"


def test_tts_connection_uses_production_voice_resolution(monkeypatch: Any) -> None:
    from dramaclip.engines.tts import factory

    captured: dict[str, str] = {}

    class _Fake:
        def synthesize(self, text: str, voice: str, out: Any) -> None:
            captured["voice"] = voice

    def _fake_create(engine: str, *_args: Any, **_kwargs: Any) -> _Fake:
        captured["engine"] = engine
        return _Fake()

    monkeypatch.setattr(factory, "create", _fake_create)

    result = engine_configs_api._test_tts(
        "sk-x",
        "cosyvoice-v3-flash",
        "",
        settings={"tts.voice": "zf_003"},
    )

    assert result["ok"] is True
    assert captured["voice"] == "longanyang"


def test_asr_connection_dispatches_by_endpoint_shape(monkeypatch: Any) -> None:
    """ASR 连通与镜像同一判据：百炼原生地址构造原生引擎，其余构造兼容引擎。"""
    from dramaclip.engines.analysis import transcriber

    captured: dict[str, Any] = {}

    class _FakeCompat:
        def __init__(self, *, api_key: str, model: str, base_url: str) -> None:
            captured.update(engine="compat", api_key=api_key, model=model, base_url=base_url)

        def transcribe(self, _sample: Any, language: str = "zh") -> list[Any]:
            captured["language"] = language
            return [SimpleNamespace(text="兼容端点")]

    class _FakeDashscope:
        def __init__(self, *, api_key: str, model: str, base_url: str = "") -> None:
            captured.update(
                engine="dashscope", api_key=api_key, model=model, base_url=base_url
            )

        def transcribe(self, _sample: Any, language: str = "zh") -> list[Any]:
            captured["language"] = language
            return [SimpleNamespace(text="百炼")]

    monkeypatch.setattr(transcriber, "OpenaiCompatAsrEngine", _FakeCompat)
    monkeypatch.setattr(transcriber, "DashscopeCloudAsrEngine", _FakeDashscope)

    result = engine_configs_api._test_asr(
        "sk-x", "whisper-large-v3-turbo", "https://api.groq.com/openai/v1"
    )
    assert result["ok"] is True
    assert captured["engine"] == "compat"
    assert captured["base_url"] == "https://api.groq.com/openai/v1"

    result = engine_configs_api._test_asr("sk-x", "qwen-audio-3.1-asr-flash", "")
    assert result["ok"] is True
    assert captured["engine"] == "dashscope"

    # 百炼业务空间地址仍是原生引擎，且地址要透传给引擎构造
    ws = "https://ws.cn-beijing.maas.aliyuncs.com/api/v1"
    result = engine_configs_api._test_asr("sk-x", "qwen-audio-3.1-asr-flash", ws)
    assert result["ok"] is True
    assert captured["engine"] == "dashscope"
    assert captured["base_url"] == ws


def test_enable_vision_cloud_mirrors_four_keys(memory_db: sqlite3.Connection) -> None:
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(harness, domain="image", model="qwen-vl-max")
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    mirrored = settings_repo.get_all(memory_db)
    assert mirrored["vision.cloud"] == "1"
    assert mirrored["vision.cloud_base_url"] == "https://api.example.com/v1"
    assert mirrored.get("vision.cloud_api_key", "") == ""
    assert mirrored["vision.cloud_model"] == "qwen-vl-max"
    assert settings["vision.cloud_api_key"] == "sk-test-1234"


def test_music_cloud_enable_and_local_restore_mirror_bgm_keys(
    memory_db: sqlite3.Connection,
) -> None:
    """云端配乐启用 → bgm.engine=music_cloud + 地址/密钥/模型；切本地 → 全部还原。"""
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="music_cloud",
        base_url="https://ws.cn-beijing.maas.aliyuncs.com/api/v1",
        model="fun-music-v1",
    )
    harness.rpc("engine_configs.enable", {"id": config["id"]})
    assert settings["bgm.engine"] == "music_cloud"
    assert settings["bgm.base_url"] == "https://ws.cn-beijing.maas.aliyuncs.com/api/v1"
    assert settings["bgm.api_key"] == "sk-test-1234"
    assert settings["bgm.model"] == "fun-music-v1"
    assert settings_repo.get_all(memory_db).get("bgm.api_key", "") == ""

    harness.rpc("engine_configs.enable", {"domain": "music_cloud", "local": True})
    assert settings["bgm.engine"] == "acestep"
    assert settings["bgm.base_url"] == ""
    assert settings["bgm.api_key"] == ""
    assert settings["bgm.model"] == ""


def test_enable_local_restores_local_engines_and_clears_cloud_keys(
    memory_db: sqlite3.Connection,
) -> None:
    """切回本地 = 镜像的逆：引擎键回出厂本地档、云端专属键清零。"""
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    asr_cfg = _create(harness, domain="asr_cloud", base_url="", model="qwen-audio-3.1-asr-flash")
    harness.rpc("engine_configs.enable", {"id": asr_cfg["id"]})
    tts_cfg = _create(harness, domain="tts_cloud", base_url="", model="cosyvoice-v2")
    harness.rpc("engine_configs.enable", {"id": tts_cfg["id"]})
    img_cfg = _create(harness, domain="image", model="qwen-vl-max")
    harness.rpc("engine_configs.enable", {"id": img_cfg["id"]})

    harness.rpc("engine_configs.enable", {"domain": "asr_cloud", "local": True})
    assert settings["asr.engine"] == "audiocpp"
    assert settings["asr.api_key"] == ""
    assert settings["asr.base_url"] == ""

    harness.rpc("engine_configs.enable", {"domain": "tts_cloud", "local": True})
    assert settings["tts.engine"] == "edge"
    assert settings["tts.api_key"] == "" and settings["tts.model"] == ""

    harness.rpc("engine_configs.enable", {"domain": "image", "local": True})
    assert settings["vision.cloud"] == ""
    assert settings["vision.cloud_api_key"] == "" and settings["vision.cloud_model"] == ""

    enabled_rows = memory_db.execute(
        "SELECT COUNT(*) FROM engine_configs WHERE enabled = 1"
    ).fetchone()[0]
    assert enabled_rows == 0, "三域启用态应全部清零"


class _FakeVision(BaseHTTPRequestHandler):
    """假多模态端点：校验 Bearer 头与路径，回一条 chat 结构。"""

    seen_auth = ""
    seen_path = ""
    seen_body = b""

    def do_POST(self) -> None:  # noqa: N802 - http.server 命名约定
        _FakeVision.seen_auth = str(self.headers.get("Authorization", ""))
        _FakeVision.seen_path = self.path
        _FakeVision.seen_body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": "白色"}}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        return


def test_vision_test_hits_chat_completions_with_bearer(
    memory_db: sqlite3.Connection,
) -> None:
    server = HTTPServer(("127.0.0.1", 0), _FakeVision)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        harness = Harness(memory_db, {})
        result = harness.rpc(
            "engine_configs.test",
            {
                "domain": "image",
                "base_url": f"http://127.0.0.1:{server.server_port}",
                "api_key": "sk-vl",
                "model": "qwen-vl-max",
            },
        )
        assert result["ok"] is True, result["error"]
        assert _FakeVision.seen_path == "/chat/completions"
        assert _FakeVision.seen_auth == "Bearer sk-vl"
        payload = json.loads(_FakeVision.seen_body)
        url = payload["messages"][0]["content"][0]["image_url"]["url"]
        png = base64.b64decode(url.split(",", 1)[1])
        width, height = struct.unpack(">II", png[16:24])
        assert width >= 16 and height >= 16
    finally:
        server.shutdown()


def test_asr_connection_uses_real_speech_sample(monkeypatch: Any) -> None:
    """连接测试必须发真人语音：静音样例会被百炼判“无词”，连通成功也误报失败。"""
    seen: list[Any] = []

    class _FakeEngine:
        def __init__(self, *, api_key: str, model: str, base_url: str = "") -> None:
            self.api_key = api_key
            self.model = model
            self.base_url = base_url

        def transcribe(self, path: Any) -> list[Any]:
            seen.append(path)
            return [SimpleNamespace(text="欢迎使用短剧切片工具")]

    monkeypatch.setattr(
        "dramaclip.engines.analysis.transcriber.DashscopeCloudAsrEngine", _FakeEngine
    )
    result = engine_configs_api._test_asr("sk-test", "qwen-audio-3.1-asr-flash")
    assert result["ok"] is True
    assert len(seen) == 1
    assert seen[0].name == "ping_zh.wav"
    assert seen[0].is_file()


def test_vision_probe_is_wide_enough_for_qwen_vl() -> None:
    """百炼视觉模型拒绝 1×1 图：探测图宽高都必须 >10。"""
    png = base64.b64decode(engine_configs_api._VISION_PROBE_PNG_B64)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert width >= 16 and height >= 16


def test_vision_test_missing_fields_is_honest_false(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    result = harness.rpc("engine_configs.test", {"domain": "image"})
    assert result["ok"] is False
    assert "不能为空" in str(result["error"])


def test_test_with_id_and_blank_key_uses_the_stored_secret(
    memory_db: sqlite3.Connection,
) -> None:
    """出参脱敏后「测连接」不能再指望前端传明文：带 id、key 留空 → 服务端内部取现值。"""
    server = HTTPServer(("127.0.0.1", 0), _FakeVision)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        harness = Harness(memory_db, {})
        config = _create(
            harness,
            domain="image",
            api_key="sk-vl-stored",
            base_url=f"http://127.0.0.1:{server.server_port}",
            model="qwen-vl-max",
        )
        result = harness.rpc(
            "engine_configs.test",
            {
                "id": config["id"],
                "domain": "image",
                "base_url": f"http://127.0.0.1:{server.server_port}",
                "api_key": "",
                "model": "qwen-vl-max",
            },
        )
        assert result["ok"] is True, result["error"]
        assert _FakeVision.seen_auth == "Bearer sk-vl-stored"
    finally:
        server.shutdown()


def test_remirror_heals_stale_empty_settings(memory_db: sqlite3.Connection) -> None:
    """启动自愈（装测实锤）：配置卡密钥有效、settings 键空——重启即重新同步。"""
    from dramaclip.api.engine_configs import remirror_enabled

    harness = Harness(memory_db, {})
    created = _create(harness)
    harness.rpc("engine_configs.enable", {"id": str(created["id"])})
    # 模拟历史失同步：settings 键被清空（镜像键与配置库两张账）
    stale = {"llm.api_key": "", "llm.base_url": "", "llm.model": ""}

    healed = remirror_enabled(memory_db, stale)

    assert healed == 3, f"三个镜像键都应重新同步，实得 {healed}"
    assert stale["llm.api_key"] == "sk-test-1234"
    assert stale["llm.model"] == "qwen-plus"


def test_remirror_skips_local_mode_domains(memory_db: sqlite3.Connection) -> None:
    """本地态（该域无启用配置）不碰——不会把云端复活过本地选择。"""
    from dramaclip.api.engine_configs import remirror_enabled

    settings = {"tts.engine": "edge", "tts.api_key": "", "tts.model": ""}

    healed = remirror_enabled(memory_db, settings)

    assert healed == 0
    assert settings["tts.engine"] == "edge", "本地选择不许被云端镜像复活"


def test_create_and_update_reject_blank_model(memory_db: sqlite3.Connection) -> None:
    """模型是实际调用的必要字段；渠道预设不能成为保存空模型的理由。"""
    harness = Harness(memory_db, {})
    assert harness.error_code(
        "engine_configs.create",
        {
            "domain": "asr_cloud",
            "name": "空模型",
            "base_url": "",
            "api_key": "sk-x",
            "model": "   ",
        },
    ) == -32310

    created = _create(harness, model="qwen-audio-3.1-asr-flash")
    assert harness.error_code(
        "engine_configs.update",
        {
            "id": created["id"],
            "name": "a",
            "base_url": "",
            "api_key": "",
            "model": "",
        },
    ) == -32310


def test_native_model_list_filters_domain_and_uses_workspace_api_root(
    monkeypatch: Any, memory_db: sqlite3.Connection
) -> None:
    harness = Harness(memory_db, {})
    requested: list[str] = []

    def fake_get_json(url: str, api_key: str) -> dict[str, Any]:
        requested.append(url)
        assert api_key == "sk-list"
        return {
            "output": {
                "total": 2,
                "models": [
                    {"model": "qwen-audio-asr-x", "name": "ASR X", "capabilities": ["ASR"]},
                    {"model": "qwen-vl-x", "name": "VL X", "capabilities": ["VU"]},
                ],
            }
        }

    monkeypatch.setattr(engine_configs_api, "_get_json", fake_get_json)
    result = harness.rpc(
        "engine_configs.models",
        {
            "domain": "asr_cloud",
            "base_url": "https://ws.cn-beijing.maas.aliyuncs.com/api/v1",
            "api_key": "sk-list",
        },
    )

    assert result["ok"] is True
    assert [m["id"] for m in result["models"]] == ["qwen-audio-asr-x"]
    assert requested[0].startswith(
        "https://ws.cn-beijing.maas.aliyuncs.com/api/v1/models?"
    )
    assert "page_no=1" in requested[0]


def test_openai_model_list_normalizes_chat_suffix(
    monkeypatch: Any, memory_db: sqlite3.Connection
) -> None:
    harness = Harness(memory_db, {})
    requested: list[str] = []

    def fake_get_json(url: str, api_key: str) -> dict[str, Any]:
        requested.append(url)
        return {"data": [{"id": "whisper-1"}, "whisper-2", {"unexpected": True}]}

    monkeypatch.setattr(engine_configs_api, "_get_json", fake_get_json)
    result = harness.rpc(
        "engine_configs.models",
        {
            "domain": "asr_cloud",
            "base_url": "https://api.example.com/v1/chat/completions",
            "api_key": "sk-list",
        },
    )

    assert result["ok"] is True
    assert [m["id"] for m in result["models"]] == ["whisper-1", "whisper-2"]
    assert requested == ["https://api.example.com/v1/models"]


def test_model_list_editing_blank_key_uses_stored_secret(
    monkeypatch: Any, memory_db: sqlite3.Connection
) -> None:
    harness = Harness(memory_db, {})
    created = _create(harness, domain="image", api_key="sk-stored-model-list")
    seen_keys: list[str] = []

    def fake_list_openai(base_url: str, api_key: str) -> list[dict[str, str]]:
        seen_keys.append(api_key)
        return [{"id": "vl-a", "name": "VL A", "capabilities": []}]

    monkeypatch.setattr(engine_configs_api, "_list_openai_models", fake_list_openai)
    result = harness.rpc(
        "engine_configs.models",
        {
            "domain": "image",
            "id": created["id"],
            "base_url": "https://api.example.com/v1",
            "api_key": "",
        },
    )

    assert result["ok"] is True
    assert result["models"][0]["id"] == "vl-a"
    assert seen_keys == ["sk-stored-model-list"]


def test_image_gen_enable_does_not_mirror_secret_to_settings(
    memory_db: sqlite3.Connection,
) -> None:
    """图片生成域的密钥只留在配置库：启用不往 settings 写任何键。"""
    settings: dict[str, str] = {}
    harness = Harness(memory_db, settings)
    config = _create(
        harness,
        domain="image_gen",
        name="封面模型",
        api_key="sk-imagegen-secret",
        model="gpt-image-1",
    )
    enabled = harness.rpc("engine_configs.enable", {"id": config["id"]})

    assert enabled["enabled"] == 1
    assert enabled["api_key_masked"] != "sk-imagegen-secret"
    assert "api_key" not in enabled
    assert settings == {}
    assert settings_repo.get_all(memory_db) == {}
    assert configs_repo.get_secret(memory_db, str(config["id"])) == "sk-imagegen-secret"


def test_image_gen_test_reports_no_free_probe(memory_db: sqlite3.Connection) -> None:
    harness = Harness(memory_db, {})
    result = harness.rpc("engine_configs.test", {"domain": "image_gen"})
    assert result["ok"] is False
    assert "没有免费连通测试" in str(result["error"])
    assert "计费" in str(result["error"])


def test_image_gen_native_models_filtered_by_capability_and_name(
    monkeypatch: Any, memory_db: sqlite3.Connection
) -> None:
    harness = Harness(memory_db, {})

    def fake_get_json(url: str, api_key: str) -> dict[str, Any]:
        return {
            "output": {
                "total": 4,
                "models": [
                    {"model": "wan2.2-t2i-flash", "name": "Wan", "capabilities": ["T2I"]},
                    {"model": "custom-cap", "name": "I2I", "capabilities": ["I2I"]},
                    {"model": "qwen-audio-asr-x", "name": "ASR", "capabilities": ["ASR"]},
                    {"model": "plain-text", "name": "TXT", "capabilities": ["TG"]},
                ],
            }
        }

    monkeypatch.setattr(engine_configs_api, "_get_json", fake_get_json)
    result = harness.rpc(
        "engine_configs.models",
        {
            "domain": "image_gen",
            "base_url": "https://ws.cn-beijing.maas.aliyuncs.com/api/v1",
            "api_key": "sk-list",
        },
    )

    assert result["ok"] is True
    assert [m["id"] for m in result["models"]] == ["wan2.2-t2i-flash", "custom-cap"]


def test_image_gen_openai_endpoint_strips_images_suffix(
    monkeypatch: Any, memory_db: sqlite3.Connection
) -> None:
    requested: list[str] = []

    def fake_get_json(url: str, api_key: str) -> dict[str, Any]:
        requested.append(url)
        return {"data": [{"id": "gpt-image-1"}]}

    harness = Harness(memory_db, {})
    monkeypatch.setattr(engine_configs_api, "_get_json", fake_get_json)
    result = harness.rpc(
        "engine_configs.models",
        {
            "domain": "image_gen",
            "base_url": "https://api.example.com/v1/images/generations",
            "api_key": "sk-list",
        },
    )

    assert result["ok"] is True
    assert requested == ["https://api.example.com/v1/models"]
