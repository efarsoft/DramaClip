"""models 命名空间：list / download / verify（资产体检）/ import（导入向导）/ delete。"""

from __future__ import annotations

import shutil
import threading
import traceback
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import first_active_job, launch_threaded_job
from dramaclip.api.model_errors import _ERR_MODEL_NOT_FOUND, _ERR_MODEL_STATE
from dramaclip.api.model_imports import (
    _attach_imports,
    _inside,
    import_commit,
    import_forget,
    import_inspect,
    import_records,
)
from dramaclip.engines import selftest as selftest_mod
from dramaclip.infra.jobs import STATUS_RUNNING
from dramaclip.infra.model_manager import downloader, importer, registry
from dramaclip.transport.rpc import Router, RpcDomainError

_ENDPOINT_DEFAULTS: dict[str, str] = {
    "hf_mirror": "https://hf-mirror.com",
    "modelscope": "https://modelscope.cn",
    "huggingface": "https://huggingface.co",
}


def endpoints(context: AppContext) -> dict[str, str]:
    """下载端点：settings 可覆盖镜像站（键 download.hf_mirror / download.ms_base）。"""
    out = dict(_ENDPOINT_DEFAULTS)
    for key, setting in (("hf_mirror", "download.hf_mirror"), ("modelscope", "download.ms_base")):
        value = (context.settings.get(setting) or "").strip()
        if value:
            out[key] = value
    return out


def register(router: Router, context: AppContext) -> None:
    router.register("models.list", lambda _params: list_models(context))
    router.register("models.download", lambda params: download(context, params))
    router.register("models.clean_residue", lambda params: clean_residue(context, params))
    router.register("models.clean_orphan", lambda params: clean_orphan(context, params))
    router.register("models.orphan_list", lambda params: orphan_list(context, params))
    router.register("models.verify", lambda params: verify(context, params))
    router.register("models.relayout", lambda params: relayout(context, params))
    router.register("models.import_inspect", lambda params: import_inspect(context, params))
    router.register("models.import_commit", lambda params: import_commit(context, params))
    router.register("models.import_records", lambda params: import_records(context))
    router.register("models.import_forget", lambda params: import_forget(context, params))
    router.register("models.runtime_status", lambda params: runtime_status(context, params))
    router.register("models.llama_status", lambda params: llama_status(context, params))
    router.register("models.llama_install", lambda params: llama_install(context, params))
    router.register("models.install_runtime", lambda params: install_runtime(context, params))
    router.register("models.indextts_status", lambda params: indextts_status(context, params))
    router.register("models.install_indextts", lambda params: install_indextts(context, params))
    router.register(
        "models.local_runtime_status", lambda params: local_runtime_status(context, params)
    )
    router.register(
        "models.install_local_runtime", lambda params: install_local_runtime(context, params)
    )
    router.register(
        "models.install_music_runtime", lambda params: install_music_runtime(context, params)
    )
    router.register("models.delete", lambda params: delete(context, params))


def list_models(context: AppContext) -> list[dict[str, Any]]:
    """内置清单的状态，加上「本地导入」的登记项，附各源仓库主页。

    这里只有内置清单的行：每一行都必须有 ``model_id``，因为「选为生效」按它落配置。
    清单外的目录（业主给的、认不出身份的）在 ``models.import_records`` 里——把它伪装成
    一行模型就等于给它一个身份，也就给了它一个「选为生效」。
    """
    models_dir = context.data_dir / "models"
    eps = endpoints(context)
    # size="cached"：列表页不等磁盘统计——冷缓存时全量实算是十几秒级的阻塞，
    # 这里立刻返回（未命中的行 size_bytes=None），后台补算完成经 sizes_ready 通知刷新。
    items = registry.list_models(models_dir, size="cached")
    for item in items:
        item["sources"] = [
            {**source, "web_url": downloader.web_url(str(source["kind"]), str(source["repo"]), eps)}
            for source in item["sources"]
        ]
    items = _attach_imports(items, importer.records(models_dir))
    if any(
        item["status"] == "installed" and item.get("size_bytes") is None
        for item in items
    ):
        registry.prefetch_sizes(models_dir, on_done=context.notifier.sizes_ready)
    return items


def verify(context: AppContext, params: dict[str, Any]) -> list[dict[str, Any]]:
    """资产体检报告：给 model_id 报那一项，不给则报所有已落盘的。

    为什么批量只覆盖已安装：总览页一次拉全，把未安装项逐条报「目录不存在」是噪声
    ——它们的状态在 models.list 里已经有了。指定 model_id 时未安装照样回完整报告，
    体检弹窗要能告诉业主「缺哪一项」而不是弹个异常。
    """
    models_dir = context.data_dir / "models"
    model_id = str(params.get("model_id") or "")
    if model_id:
        spec = downloader.spec_by_id(model_id)
        if spec is None:
            raise RpcDomainError(_ERR_MODEL_NOT_FOUND, f"未知模型: {model_id}")
        specs: list[registry.ModelSpec] = [spec]
    else:
        specs = [
            spec
            for spec in registry.builtin_specs()
            if registry.detect_status(models_dir, spec)["status"] == "installed"
        ]
    return [registry.verify(models_dir, spec) for spec in specs]


def relayout(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """whisper 存量 ``snapshots/main`` 就地迁移成提交号布局：改名 + 补 refs/trees，零重新下载。

    同步短活（一次在线解析提交号 + 目录改名 + 逐文件哈希，秒级），不建作业；
    解析不到提交号/目标修订已并存时把 ValueError 原文转域错误——那都是要业主
    看见的诚实结论，不是可以吞掉的内部状态。
    """
    model_id = str(params.get("model_id") or "")
    spec = downloader.spec_by_id(model_id)
    if spec is None:
        raise RpcDomainError(_ERR_MODEL_NOT_FOUND, f"未知模型: {model_id}")
    try:
        result = downloader.relayout_whisper_cache(
            spec, context.data_dir / "models", endpoints(context)
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_MODEL_STATE, str(exc)) from exc
    if result["migrated"]:
        context.notifier.log("info", f"{spec.name}：缓存布局已就地迁移到 {result['path']}")
    registry.invalidate_model_caches(context.data_dir / "models")
    return result


def download(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    model_id = str(params.get("model_id", ""))
    source = str(params.get("source") or "auto")
    force = bool(params.get("force") or False)
    spec = downloader.spec_by_id(model_id)
    if spec is None:
        raise RpcDomainError(_ERR_MODEL_NOT_FOUND, f"未知模型: {model_id}")
    if not spec.sources():
        # 无源不等于可下载：拼出空 repo 的 URL 只会以一堆重试收场，指回导入这条路。
        raise RpcDomainError(
            _ERR_MODEL_STATE, f"{spec.name} 无自动下载源，请用「导入模型」放入 {spec.placement}"
        )
    if source != "auto" and source not in dict(spec.sources()):
        raise RpcDomainError(_ERR_MODEL_STATE, f"{spec.name} 不支持来源 {source}")
    models_dir = context.data_dir / "models"
    _assert_download_slot(context, spec, models_dir)
    has_existing = registry.find(spec, models_dir) is not None or any(
        record.get("model_id") == model_id for record in importer.records(models_dir)
    )
    # force 先建后换的状态：非 force 路径两个都为空——_watch 闭包无论哪条路径
    # 都引用它们，必须有确定初值（否则看门狗线程 NameError，任务永远收不了尾）。
    retired: list[tuple[Path, Path]] = []
    forget_after_success: list[Path] = []
    if has_existing:
        if not force:
            raise RpcDomainError(
                _ERR_MODEL_STATE,
                f"{spec.name} 已安装；要重来请用「强制重新下载」"
                "（旧资产先暂存退位，下载成功才替换）",
            )
        # 强制重下 = 先建后换（R0-1，2026-12-05 改）：旧资产改名退位（同盘 rename，原子），
        # 一个字节不删；下载成功才处置暂存与登记，失败/取消把旧资产请回原位——
        # 一次失败的重新下载不许让已装模型悬空。取件口径与 models.delete 完全同一条；
        # 二次确认（含体量）是 UI 侧的契约。
        retired, forget_after_success = _retire_existing_assets(spec, models_dir)
        if retired:
            context.notifier.log(
                "warn",
                f"{spec.name}：强制重新下载，旧资产已暂存退位（成功后清理，失败自动还原）",
            )
    job_id = context.job_store.create("model_download", ref_id=model_id)
    # 必须置 running：看门狗的回写条件是 status=="running"，而启动清扫只扫 running——
    # 不置位则下载成功后记录永远停在 pending，且重启也清不掉（队列页永久假"下载中"）。
    context.job_store.mark_running(job_id)
    cancel_event = threading.Event()
    context.cancel_events[job_id] = cancel_event
    done_event = threading.Event()
    outcome = {"status": "done", "message": ""}

    def _on_result(status: str, message: str) -> None:
        outcome["status"], outcome["message"] = status, message

    def _watch() -> None:
        done_event.wait()
        try:
            job = context.job_store.get(job_id)
            succeeded = (
                job is not None
                and job["status"] == STATUS_RUNNING
                and outcome["status"] == "done"
            )
            if succeeded:
                try:
                    verified, failure = _verify_landing(context, models_dir, spec)
                except Exception as exc:  # noqa: BLE001 - 体检自身失败也不能吞掉旧资产
                    verified = False
                    failure = f"下载后体检异常：{type(exc).__name__}: {exc}"
                if verified:
                    context.job_store.mark_completed(job_id)
                    # 先建后换的收口：新资产已完整落盘、体检通过且任务收成 completed，
                    # 此时才处置退位的旧字节与登记；失败/取消/被清扫都走不到这里。
                    _discard_retired(context, retired)
                    for path in forget_after_success:
                        importer.forget(models_dir, path)
                    # 文件体检与真加载自检是两件事：自检失败不回滚已完成下载，
                    # 但必须等旧资产处置收口后再跑，避免长自检期间旧资产一直退位。
                    _auto_selftest(context, models_dir, spec)
                else:
                    if job is not None and job["status"] == STATUS_RUNNING:
                        context.job_store.mark_failed(job_id, failure)
                    # 新资产体检不过：撤下坏的新资产并把旧资产请回原位。
                    _restore_retired(context, retired)
            else:
                if job is not None and job["status"] == STATUS_RUNNING:
                    # 结局来自下载器的回报，不是「线程结束了」这个事件本身——
                    # 失败收成 completed 会让队列页对着一堆坏下载报「已完成」。
                    if outcome["status"] == "cancelled":
                        context.job_store.mark_cancelled(job_id)
                    else:
                        context.job_store.mark_failed(
                            job_id, outcome["message"] or "下载失败"
                        )
                # 无论哪条失败路径（含重启清扫已置 failed）：把退位资产请回原位——
                # 一次失败的重新下载不许让已装模型悬空。
                _restore_retired(context, retired)
            registry.invalidate_model_caches(models_dir)
        finally:
            context.cancel_events.pop(job_id, None)

    downloader.download_in_background(
        spec,
        models_dir,
        context.notifier,
        cancel_event,
        done_event,
        endpoints=endpoints(context),
        source=source,
        on_result=_on_result,
    )
    threading.Thread(target=_watch, daemon=True, name=f"dl-watch-{model_id}").start()
    return {"job_id": job_id}


def _retire_existing_assets(
    spec: registry.ModelSpec, models_dir: Path
) -> tuple[list[tuple[Path, Path]], list[Path]]:
    """force 重下前的旧资产退位：取件口径与 models.delete 同一条，但**改名不删**。

    返回 ``(moves, forget_after_success)``：
    - moves 是 ``(backup, original)`` 清单——下载成功调用方才处置暂存字节；
      失败/取消由 ``_restore_retired`` 请回原位；
    - forget_after_success 是成功收尾才撤的登记路径。登记在退位阶段**不动**：
      撤早了失败就得恢复登记，退位只动盘面不动账，失败时账面零恢复动作。
    """
    records = importer.records(models_dir)
    targets: list[Path] = []
    forget_after_success: list[Path] = []
    registered: set[str] = set()
    for record in records:
        path = Path(str(record["path"]))
        registered.add(str(path))
        forget_after_success.append(path)
        if _inside(models_dir, str(record["path"])):
            targets.append(path.resolve())
    resolved = registry.find(spec, models_dir)
    if resolved is not None:
        target = resolved.resolve()
        if spec.engine == "faster_whisper":
            # HF 缓存布局：resolved 指向 snapshots/<rev>，退整个缓存根——只退快照
            # 会留下 refs/trees/blobs 壳目录，与新下载的快照纠缠（与 delete 同口径）。
            whole = registry.whisper_cache(models_dir / spec.placement, spec)
            if whole is not None:
                target = whole.resolve()
        root = models_dir.resolve()
        if root not in target.parents:
            raise RpcDomainError(_ERR_MODEL_STATE, "目标不在模型目录内，拒绝处置")
        targets.append(target)
        if str(resolved) not in registered:
            forget_after_success.append(resolved)
    moves: list[tuple[Path, Path]] = []
    seen: set[str] = set()
    for target in targets:
        if str(target) in seen:
            continue
        seen.add(str(target))
        moves.extend(importer.retire_for_replace(target))
    return moves, forget_after_success


def _discard_retired(context: AppContext, retired: list[tuple[Path, Path]]) -> None:
    """新资产已收成 completed，此时才处置退位的旧字节；删不动只播报不算失败——
    暂存位残留不影响新资产服务，下次强制重下或手工清理即可。"""
    for backup, _original in retired:
        if backup.is_dir():
            shutil.rmtree(backup, ignore_errors=True)
            if backup.exists():
                context.notifier.log(
                    "warn",
                    f"旧资产暂存位删除未完成（可能被占用），稍后可手工清理：{backup.name}",
                )


def _restore_retired(context: AppContext, retired: list[tuple[Path, Path]]) -> None:
    """失败/取消/被清扫后把退位资产请回原位；归位不全时如实播报，不冒充恢复成功。"""
    if not retired:
        return
    failed = importer.restore_for_replace(retired)
    if failed:
        context.notifier.log(
            "warn",
            f"旧资产还原未完全成功（{len(failed)} 项仍在暂存位）："
            + "、".join(item.name for item in failed[:3]),
        )


def _assert_download_slot(context: AppContext, spec: registry.ModelSpec, models_dir: Path) -> None:
    """下载前置闸：串行队列（一次一件）+ 磁盘预算——都在起线程**之前**拦住。

    并发闸：多件大模型同时下会互相抢带宽，ETA 全部失真，取消语义也纠缠；
    默认串行，正在下载的那件在错误话术里点名。
    磁盘预算：标称体积解析得出来才查（解析不出=未知，未知不瞎拦），
    余量按 1.25 倍留——下载中途爆盘留下的是半成品和一条难懂的 OSError。
    """
    active = [
        job
        for job in context.job_store.list_recent(limit=50, active_only=True)
        if job["type"] == "model_download"
    ]
    if active:
        current = str(active[0].get("ref_id") or "")
        raise RpcDomainError(
            _ERR_MODEL_STATE,
            f"已有下载任务进行中（{current}）——模型下载串行执行，请等它完成或先取消",
        )
    estimate = downloader.estimated_bytes(spec)
    if estimate is None:
        return
    probe = models_dir if models_dir.is_dir() else context.data_dir
    free = shutil.disk_usage(probe).free
    if free < estimate * 1.25:
        raise RpcDomainError(
            _ERR_MODEL_STATE,
            f"磁盘空间不足：{spec.name} 标称 {importer.human_bytes(estimate)}（含续传余量需 "
            f"{importer.human_bytes(int(estimate * 1.25))}），当前盘仅剩 "
            f"{importer.human_bytes(free)}——清理磁盘后再下",
        )


def _verify_landing(
    context: AppContext, models_dir: Path, spec: registry.ModelSpec
) -> tuple[bool, str]:
    """下载收尾即体检：文件层结论当场播报，并决定是否收成 completed。

    体检失败不是「下载成功但不可用」——R0-1 要求新资产验证通过后才切换。失败时
    返回可操作的判据原文，调用方把任务置 failed 并恢复退位的旧资产。真加载自检
    仍由 ``_auto_selftest`` 在下载收口后执行，失败不回滚下载状态。
    """
    report = registry.verify(models_dir, spec)
    if report["ok"]:
        context.notifier.log(
            "info", f"{spec.name}：落盘自动体检通过（{len(report['checks'])} 项判据）"
        )
        return True, ""
    fails = "；".join(
        f"{check['name']}：{check['detail']}"
        for check in report["checks"]
        if check["status"] == "fail"
    )
    context.notifier.log("warn", f"{spec.name}：落盘自动体检未通过——{fails}")
    return False, f"下载完成但资产体检未通过：{fails}"


def _auto_selftest(context: AppContext, models_dir: Path, spec: registry.ModelSpec) -> None:
    """体检过了再自动跑一轮真加载/推理自检（业主裁决 2026-11-19）：文件在 ≠ 引擎
    能跑——fbank 后端缺失一类的依赖缺口只有真推理才暴露（当日 dev 机自检实锤：
    落盘体检全绿、一开口全挂）。结果按 model_id 落 selftest.json（引擎页自检账本
    同一份），通知播报结论原文；失败不回滚下载状态——下载与可用性是两件事，各说
    各话。只覆盖 ASR/TTS：diarization 随主模型走、vision/运行时资产各有体检。"""
    if spec.kind not in ("asr", "tts"):
        return
    try:
        if spec.kind == "asr":
            result = selftest_mod.run_asr(models_dir, spec, data_dir=context.data_dir)
        else:
            result = selftest_mod.run_tts(
                models_dir, context.work_dir, spec, voice="", data_dir=context.data_dir,
            )
    except Exception as exc:  # noqa: BLE001 - 自检框架自身的异常也如实播报
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    selftest_mod.save_result(models_dir, spec.model_id, result)
    if result.get("ok"):
        detail = (
            f"转写 {result.get('chars')} 字" if spec.kind == "asr"
            else f"时长 {result.get('duration_s')}s"
        )
        context.notifier.log(
            "info",
            f"{spec.name}：自动自检通过（{result.get('engine')}，{detail}，"
            f"耗时 {result.get('elapsed_s')}s）",
        )
    else:
        context.notifier.log("warn", f"{spec.name}：自动自检未通过——{result.get('error')}")


def _require_spec(params: dict[str, Any]) -> registry.ModelSpec:
    model_id = str(params.get("model_id") or "")
    spec = downloader.spec_by_id(model_id)
    if spec is None:
        raise RpcDomainError(_ERR_MODEL_NOT_FOUND, f"未知模型: {model_id}")
    return spec


def _dir_size(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def clean_residue(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """清理中断残留（§10.2「能自动」档）：只删 *.incomplete 半成品，不碰已完成的权重。

    删除范围与体检「中断残留」判据同一条（registry.residue_files），否则清完再校验
    还是红——那正是 §10.0 第 2 条「穿着修复外衣的跳转按钮」要杜绝的事。
    """
    spec = _require_spec(params)
    models_dir = context.data_dir / "models"
    files = registry.residue_files(models_dir, spec)
    removed = 0
    freed = 0
    stuck: list[str] = []
    for path in files:
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError as exc:
            stuck.append(f"{path.name}（{exc}）")
            continue
        removed += 1
        freed += size
    if stuck:
        raise RpcDomainError(
            _ERR_MODEL_STATE,
            f"已删 {removed} 个（{importer.human_bytes(freed)}），但有 {len(stuck)} 个删不掉："
            + "；".join(stuck[:3]),
        )
    context.notifier.log(
        "info", f"{spec.name}：清理中断残留 {removed} 个，释放 {importer.human_bytes(freed)}"
    )
    registry.invalidate_model_caches(context.data_dir / "models")
    return {"removed": removed, "freed_bytes": freed}


def orphan_list(context: AppContext, params: dict[str, Any]) -> list[dict[str, Any]]:
    """登记路径之外的同名多余副本（只读）：确认弹窗要展示全路径与实占体积再让删。"""
    spec = _require_spec(params)
    models_dir = context.data_dir / "models"
    return [
        {"path": str(path), "size_bytes": _dir_size(path)}
        for path in registry.orphan_copies(models_dir, spec)
    ]


def clean_orphan(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """删除一条多余副本（§10.2「要确认」档）：白名单制，只删 orphan_copies 里的路径。

    白名单必须现算再比对——不解析文案、不接受任意路径：删除入口拿到一个
    用户可影响的字符串就 rmtree，等于给整个磁盘开了个洞。
    """
    spec = _require_spec(params)
    models_dir = context.data_dir / "models"
    wanted = str(params.get("path") or "")
    target: Path | None = None
    if wanted:
        try:
            resolved = Path(wanted).resolve()
        except OSError:
            resolved = Path(wanted)
        orphans = registry.orphan_copies(models_dir, spec)
        target = next((path for path in orphans if path.resolve() == resolved), None)
    if target is None:
        raise RpcDomainError(
            _ERR_MODEL_STATE,
            f"路径不在 {spec.name} 的多余副本名单内，拒绝删除：{wanted or '（空）'}",
        )
    freed = _dir_size(target)
    try:
        shutil.rmtree(target)
    except OSError as exc:
        raise RpcDomainError(_ERR_MODEL_STATE, f"删除失败：{target}（{exc}）") from exc
    context.notifier.log(
        "info", f"{spec.name}：已删除多余副本 {target}（释放 {importer.human_bytes(freed)}）"
    )
    registry.invalidate_model_caches(context.data_dir / "models")
    return {"ok": True, "removed": str(target), "freed_bytes": freed}


def runtime_status(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """CUDA 运行库安装态（GpuCard 状态机第四档的判据）。"""
    from dramaclip.infra.model_manager import cuda_runtime

    return cuda_runtime.status(context.data_dir)


def llama_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """视觉推理运行时（llama.cpp）安装态：installed + tag/variant/文件清单。"""
    from dramaclip.infra.model_manager import llama_assets

    return {
        "installed": llama_assets.installed(context.data_dir),
        "exe": str(llama_assets.server_exe(context.data_dir)),
        **llama_assets.marker_state(context.data_dir),
    }


def llama_install(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """一键下载 llama.cpp 视觉推理运行时（变体按显卡自动选，作业模式）。"""
    from dramaclip.infra.model_manager import llama_assets

    if llama_assets.installed(context.data_dir):
        raise RpcDomainError(_ERR_MODEL_STATE, "llama.cpp 运行时已就绪")
    active = first_active_job(context, "llama_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        result = llama_assets.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return (
            f"llama.cpp 视觉运行时安装完成（{result['variant']}，{result['tag']}）："
            f"{result.get('variant_reason', '')}"
        )

    job_id = launch_threaded_job(
        context,
        job_type="llama_runtime",
        ref_id="llama-runtime",
        thread_prefix="llama-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def install_runtime(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """下载并启用 CUDA 运行库（作业模式：进度走 set_progress，可取消）。"""
    from dramaclip.infra.model_manager import cuda_runtime

    if cuda_runtime.status(context.data_dir)["installed"]:
        raise RpcDomainError(_ERR_MODEL_STATE, "CUDA 运行库已安装")
    active = first_active_job(context, "cuda_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        cuda_runtime.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent: context.job_store.set_progress(
                job_id, float(percent), "下载 CUDA 运行库"
            ),
        )
        return "CUDA 运行库安装完成，重启服务后对已运行进程生效"

    job_id = launch_threaded_job(
        context,
        job_type="cuda_runtime",
        ref_id="cuda-runtime",
        thread_prefix="cuda-runtime",
        work=_install,
    )
    return {"job_id": job_id}



def delete(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    model_id = str(params.get("model_id", ""))
    spec = downloader.spec_by_id(model_id)
    if spec is None:
        raise RpcDomainError(_ERR_MODEL_NOT_FOUND, f"未知模型: {model_id}")
    models_dir = context.data_dir / "models"
    records = [r for r in importer.records(models_dir) if r.get("model_id") == model_id]
    resolved = registry.find(spec, models_dir)
    if resolved is None and not records:
        raise RpcDomainError(_ERR_MODEL_STATE, f"{spec.name} 未安装")
    # 只允许删除 models/ 目录内的内容（防误删仓库文件）
    root = models_dir.resolve()
    removed: list[str] = []
    pending_forget: list[Path] = []
    for record in records:
        path = Path(str(record["path"]))
        if _inside(models_dir, str(record["path"])):
            # 导入落在库内的副本：连整个资产目录一起清掉，只删快照会留下引用壳目录
            shutil.rmtree(path.resolve(), ignore_errors=True)
            if Path(path).resolve().exists():
                # P1-13：删不动（文件被占用/权限不足）必须如实回错，且不撤登记——
                # 「ok:true」或「登记没了目录还在」都把半残状态冒充成删干净了
                survivors = [str(i) for i in Path(path).resolve().rglob("*") if i.is_file()][:10]
                detail = "、".join(survivors) if survivors else str(path)
                raise RpcDomainError(
                    _ERR_MODEL_STATE, f"删除未完成（文件被占用或权限不足）：{detail}"
                )
        # 库外的登记项（仅登记 / 并存）：只撤登记，业主自己的目录由他自己处置
        pending_forget.append(path)
        removed.append(str(path))
    if resolved is not None:
        target = resolved.resolve()
        if spec.engine == "faster_whisper":
            # HF 缓存布局：resolved 指向 snapshots/<rev>，只删它会留下 refs/trees/blobs
            # 壳目录——壳里的旧 refs 还会与下一次下载的快照纠缠（对不上就报"修订不一致"）。
            # 删整个缓存根才是「删除这一档」的完整语义。
            whole = registry.whisper_cache(models_dir / spec.placement, spec)
            if whole is not None:
                target = whole.resolve()
        if root not in target.parents:
            raise RpcDomainError(_ERR_MODEL_STATE, "目标不在模型目录内，拒绝删除")
        shutil.rmtree(target, ignore_errors=True)
        if target.exists():
            # P1-13：删不动必须如实回错，登记项保留，关掉占用方后可重删
            survivors = [str(item) for item in target.rglob("*") if item.is_file()][:10]
            detail = "、".join(survivors) if survivors else str(target)
            raise RpcDomainError(_ERR_MODEL_STATE, f"删除未完成（文件被占用或权限不足）：{detail}")
        removed.append(str(target))
    # 全部删净才撤登记：中途失败时记录还在，事后账面对得上盘面
    for path in pending_forget:
        importer.forget(models_dir, path)
    if resolved is not None and not any(str(resolved) == str(item) for item in removed):
        importer.forget(models_dir, resolved)
    registry.invalidate_model_caches(models_dir)
    return {"ok": True, "removed": removed}


def indextts_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """IndexTTS 运行环境安装态（引擎卡内联安装槽的判据）。"""
    from dramaclip.infra.model_manager import tts_runtime

    return tts_runtime.status(context.data_dir)


def local_runtime_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """本地智能运行环境安装态（按能力分组：indextts/funasr/kokoro/torch）。"""
    from dramaclip.infra.model_manager import tts_runtime

    return tts_runtime.status(context.data_dir)


def install_local_runtime(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """引导本地智能运行环境安装（诚实命名的入口，与 install_indextts 同一实现）。"""
    return _install_local_runtime(context, ready_label="本地智能运行环境已就绪")


def install_indextts(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """引导运行环境安装（作业模式：uv → venv → torch → 依赖 → 源码 → 自检）。

    旧入口名保留：E-2 后 venv 承载的不止 IndexTTS（funasr/kokoro 并入），
    前端逐步切到 install_local_runtime。
    """
    return _install_local_runtime(context, ready_label="IndexTTS 运行环境已就绪")


def install_music_runtime(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """引导配乐生成运行环境（music-venv）安装：独立 venv（上游 torch 2.7.1 pin
    与双栈 2.8.0 冲突，隔离是唯一稳妥解），流程 uv → venv → torch → acestep
    源码包 → 自检。状态查询走 bgm.runtime_status（零探针文件判据）。"""
    from dramaclip.infra.model_manager import music_runtime

    if music_runtime.installed(context.data_dir):
        raise RpcDomainError(_ERR_MODEL_STATE, "配乐运行环境已就绪")
    active = first_active_job(context, "music_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        music_runtime.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return "配乐运行环境安装完成"

    job_id = launch_threaded_job(
        context,
        job_type="music_runtime",
        ref_id="music-runtime",
        thread_prefix="music-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def _failure_with_origin(exc: Exception) -> str:
    """异常消息带上最内层业务帧（文件:行 函数名）。

    `'NoneType' object is not subscriptable` 这类无上下文报错（真机 2026-11-13：
    运行环境安装作业只落了这一句，无从排查）必须有出处可查——取 traceback 里
    最深一帧本仓库代码，不动原消息语义。
    """
    frames = [
        f for f in traceback.extract_tb(exc.__traceback__)
        if "dramaclip" in Path(f.filename).as_posix().lower()
    ]
    if not frames:
        return str(exc)
    last = frames[-1]
    return f"{exc}（出处：{Path(last.filename).name}:{last.lineno} {last.name}）"


def _install_local_runtime(context: AppContext, *, ready_label: str) -> dict[str, Any]:
    from dramaclip.infra.model_manager import tts_runtime

    state = tts_runtime.status(context.data_dir)
    groups = state.get("groups") or {}
    # 拒装判据 = 全能力组齐备：存量已装用户（双栈 ok 但缺 E-2 新组）必须能触发
    # 补装，不能被旧的「双栈即 installed」口径挡在门外。
    if state["installed"] and groups.get("funasr") and groups.get("kokoro"):
        raise RpcDomainError(_ERR_MODEL_STATE, ready_label)
    active = first_active_job(context, "indextts_runtime")
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        tts_runtime.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
        )
        return "本地智能运行环境安装完成"

    job_id = launch_threaded_job(
        context,
        job_type="indextts_runtime",
        ref_id="indextts-runtime",
        thread_prefix="indextts-runtime",
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}
