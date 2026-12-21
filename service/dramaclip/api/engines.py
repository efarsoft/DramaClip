"""engines 命名空间：能力层自检（规格 §10.3）。

校验 = 文件层（models.verify），自检 = 能力层（本文件），两者都过才叫 ready。
云端域不新造第二条连通测试：委托既有 engine_configs.test()，只负责找到启用中的
那份配置并把结果并入同一张自检账本。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from dramaclip.api import engine_configs
from dramaclip.api.context import AppContext
from dramaclip.engines import selftest as selftest_mod
from dramaclip.engines.tts import factory
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.infra.storage.repos import engine_configs as configs_repo
from dramaclip.transport.rpc import Router, RpcDomainError

_ERR_SELFTEST_PARAM = -32020
_ERR_SELFTEST_STATE = -32021
#: 自检真拉起引擎/子进程（ASR 加载三十秒、TTS 克隆句上百秒）：同一时刻只许跑一个，
#: 避免并发点击同时拉多份权重把显存内存挤爆。同步锁，后来的排队等前一个结束。
_SELFTEST_LOCK = threading.Lock()


def register(router: Router, context: AppContext) -> None:
    router.register("engines.selftest", lambda params: run(context, params))
    router.register("engines.selftest_results", lambda params: results(context))


def run(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """跑一次能力层自检并落账：{model_id}（本地 ASR/TTS）或 {domain}（云端连通）。

    同步 RPC：ASR 自检在 CPU 上可能十几秒（§10.6），期间资产行由前端置进行中态。
    """
    models_dir = context.data_dir / "models"
    domain = str(params.get("domain") or "").strip()
    model_id = str(params.get("model_id") or "").strip()
    with _SELFTEST_LOCK:
        if domain:
            key, result = f"cloud:{domain}", _cloud(context, domain)
        elif model_id:
            key = model_id
            result = _local(context, models_dir, model_id)
        else:
            raise RpcDomainError(_ERR_SELFTEST_PARAM, "model_id 与 domain 至少要给一个")
    return {**selftest_mod.save_result(models_dir, key, result), "key": key}


def results(context: AppContext) -> dict[str, Any]:
    """历史自检账本（key → 结果，含 at 时间戳）：就绪口径的能力层那一半。"""
    return selftest_mod.load_results(context.data_dir / "models")


def _local(context: AppContext, models_dir: Path, model_id: str) -> dict[str, Any]:
    spec = downloader.spec_by_id(model_id)
    if spec is None:
        raise RpcDomainError(_ERR_SELFTEST_PARAM, f"未知模型: {model_id}")
    if not registry.engine_ready(spec):
        # 工厂都构建不出来的引擎，自检没有对象——这不是失败，是「还轮不到」。
        raise RpcDomainError(
            _ERR_SELFTEST_STATE, f"{spec.name} 的引擎尚未接入工厂，储备资产暂不能自检"
        )
    if not registry.selftest_supported(spec):
        return {
            "ok": False,
            "unsupported": True,
            "engine": spec.engine,
            "error": f"{spec.name} 暂无能力层自检；文件体检通过后请用实际任务验证",
        }
    if spec.kind == "asr":
        return _asr(context, models_dir, spec)
    if spec.kind == "tts":
        return _tts(context, models_dir, spec)
    if spec.kind == "vision":
        return _vision(context, models_dir, spec)
    raise RpcDomainError(
        _ERR_SELFTEST_PARAM, f"{spec.name} 没有能力层自检（只有 ASR/TTS/VL 有真推理可跑）"
    )


def _vision(context: AppContext, models_dir: Path, spec: registry.ModelSpec) -> dict[str, Any]:
    if registry.find(spec, models_dir) is None:
        raise RpcDomainError(
            _ERR_SELFTEST_STATE, f"{spec.name} 未安装——自检需要真实权重，请先下载或导入"
        )
    device = str(context.settings.get("vision.device") or "auto")
    return selftest_mod.run_vision(
        models_dir, spec, device=device,
        data_dir=context.data_dir, work_dir=context.work_dir,
    )


_CLOUD_ENGINES = frozenset(
    {"dashscope_cloud", "cosyvoice_cloud", "openai_compat", "openai_compat_asr"}
)


def _asr(context: AppContext, models_dir: Path, spec: registry.ModelSpec) -> dict[str, Any]:
    # 云端资产没有本地权重可查（registry.find 必空）——自检=一次真实云端往返
    if spec.engine in _CLOUD_ENGINES:
        return selftest_mod.run_asr_cloud(
            str(context.settings.get("asr.api_key") or ""),
            str(context.settings.get("asr.cloud_model") or ""),
            str(context.settings.get("asr.base_url") or ""),
        )
    if registry.find(spec, models_dir) is None:
        raise RpcDomainError(
            _ERR_SELFTEST_STATE, f"{spec.name} 未安装——自检需要真实权重，请先下载或导入"
        )
    device = str(context.settings.get("asr.device") or "auto")
    return selftest_mod.run_asr(models_dir, spec, device=device, data_dir=context.data_dir)


def _tts(context: AppContext, models_dir: Path, spec: registry.ModelSpec) -> dict[str, Any]:
    voice = str(
        context.settings.get(f"tts.voice.{spec.engine}") or context.settings.get("tts.voice") or ""
    )
    # 云端资产：真合成走云端往返（key/model/base_url 取自设置镜像；缺 Key 由
    # 自检结果如实呈现，不出错误弹窗——卡片态比弹窗可行动）
    if spec.engine in _CLOUD_ENGINES:
        return selftest_mod.run_tts_cloud(
            str(context.settings.get("tts.api_key") or ""),
            str(context.settings.get("tts.model") or ""),
            voice,
            work_dir=context.work_dir,
            engine=spec.engine,
            base_url=str(context.settings.get("tts.base_url") or ""),
        )
    device = str(context.settings.get("tts.device") or "auto")
    result = selftest_mod.run_tts(
        models_dir, context.work_dir, spec, voice, device=device, data_dir=context.data_dir
    )
    # A3 能力声明并入自检结果（不新增 RPC：protocol 方法集合被契约用例钉死）。
    # factory.capabilities 自己兜住探测异常，这里只需掩码 reason 里的敏感路径段。
    caps = factory.capabilities(spec.engine, models_dir, data_dir=context.data_dir)
    result["caps"] = _mask_paths(caps.to_dict(), models_dir, context)
    return result


def _mask_paths(caps: dict[str, Any], models_dir: Path, context: AppContext) -> dict[str, Any]:
    """reason 是给人读的，但可能带出本机目录布局（models_dir/data_dir/用户主目录）：
    自检结果会落账 models/selftest.json 并经 RPC 出到前端，路径段一律掩码。"""
    reason = str(caps.get("reason") or "")
    secrets = {
        str(models_dir),
        str(context.data_dir),
        str(context.work_dir),
        str(Path.home()),
    }
    for value in sorted(secrets, key=len, reverse=True):
        if value and value in reason:
            reason = reason.replace(value, "<本机路径>")
    # Windows 路径两种斜杠都要掩（Path 的 str 是反斜杠，异常消息里可能是正斜杠）
    for value in sorted({s.replace("\\", "/") for s in secrets}, key=len, reverse=True):
        if value and value in reason:
            reason = reason.replace(value, "<本机路径>")
    caps["reason"] = reason
    return caps


def _cloud(context: AppContext, domain: str) -> dict[str, Any]:
    configs = configs_repo.list_by_domain(context.conn, domain)
    enabled = next((config for config in configs if config.get("enabled")), None)
    if enabled is None:
        raise RpcDomainError(
            _ERR_SELFTEST_STATE,
            f"能力域 {domain} 没有启用中的配置——先在「云端配置」里配好并启用再自检",
        )
    # 委托既有连通测试（§10.6：只调用，不改 engine_configs 的实现）。
    # 出参已无明文 key：带 id 走服务端内部取值；domain 必须传——
    # 否则 tts_cloud/asr_cloud 的自检会落进 llm ping 分支（旧 bug，一并纠正）。
    return engine_configs.test(
        context,
        {
            "id": str(enabled["id"]),
            "domain": domain,
            "base_url": str(enabled.get("base_url") or ""),
            "api_key": "",
            "model": str(enabled.get("model") or ""),
        },
    )
