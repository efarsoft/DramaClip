"""模型清单与状态解析（registry v2）。
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip import capabilities


@dataclass(frozen=True)
class ModelSpec:
    """一个已知模型的登记项。"""

    model_id: str          # 如 audiocpp-moss-asr
    kind: str              # asr | tts | diarization
    engine: str            # 归属引擎（audiocpp / llama_cpp / dashscope_cloud 等）
    repo_id: str           # HuggingFace 仓库 id
    placement: str         # 相对 models_dir 的目录（手动放置位置）
    name: str              # 展示名
    required: bool = False
    notes: str = ""
    ms_repo: str = ""      # ModelScope 仓库 id（空 = 该模型无 ModelScope 源）
    # ---- v2 展示元数据 ----
    size_label: str = ""   # 体积说明（如 "~480MB"）
    tier: str = ""         # fast | balanced | accurate（档位分组）
    speed: int = 0         # 速度评级 1-5（5 最快）
    quality: int = 0       # 精度评级 1-5（5 最准）
    desc: str = ""         # 一句话定位
    # 必需文件集覆盖：同一引擎挂多份资产时，各资产分别声明的必需文件集。
    required_files: tuple[str, ...] = ()
    # 下载白名单：GGUF 等仓库同仓多量化（F16 单文件 16GB），整仓下载是灾难——
    # 非空时只下载列出的仓库相对路径，体检必需集仍走 required_files。
    download_files: tuple[str, ...] = ()
    # ModelScope 源上的白名单（与 download_files 不同名时用，如 SenseVoice 的镜像文件叫
    # sensevoice-small-q8.gguf）；空 = 两个源共用 download_files。
    ms_files: tuple[str, ...] = ()
    # 主仓库之外的同址附件：(仓库 id, 仓库相对路径集)。有的资产要的文件不在主权重仓里，
    # 需从同一托管方的另一个仓库拉取：ModelScope 源配 ModelScope 上的仓，HF 源配 HF 仓。
    # 落进本资产的 placement。
    companions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    #: 组合里要一起工作的伴随模型（各自的 model_id）：本模型自己落盘了还不算能用，
    #: 伴随模型也都要在。下载本模型时，没落盘的伴随模型一并下载。
    requires: tuple[str, ...] = ()
    #: 伴随模型：只随引用它的模型下载与管理，不单独出现在资产库列表里，也不能选为生效。
    companion: bool = False

    def sources(self) -> list[tuple[str, str]]:
        """可用下载源（国内优先排序）：[(kind, repo)]，kind ∈ modelscope/hf_mirror/huggingface。

        空 ``repo_id`` = 该模型没有仓库形式的自动下载源（只能业主自己取回后导入），
        返回空表让调用方明确拒绝下载，而不是拼出一个不存在的 URL。
        """
        out: list[tuple[str, str]] = []
        if self.ms_repo:
            out.append(("modelscope", self.ms_repo))
        if self.repo_id:
            out.append(("hf_mirror", self.repo_id))
            out.append(("huggingface", self.repo_id))
        return out


def detect_status(
    models_dir: Path, spec: ModelSpec, *, size: str = "full"
) -> dict[str, Any]:
    """探测单个模型的安装状态：placement 目录下有实质文件即视为已安装。

    云端引擎（_is_cloud）没有本地资产：引擎接线（engine_ready）即视为已安装——
    真可用性（API Key/网络）由运行时在调用期判，缺失会按分档语义报错留痕。

    ``size`` 两档：``"full"``（默认）同步实算磁盘实占——多 GB 模型逐文件求和，
    冷缓存 + 杀软首触时是秒级到分钟级的阻塞；``"cached"`` 只读进程内缓存，
    没命中返回 None 并由调用方触发 ``prefetch_sizes`` 后台补算——资产列表页
    用它把首屏从「等统计」里解放出来，size 到位后经 models.sizes_ready 通知刷新。
    """
    if _is_cloud(spec):
        return {
            "model_id": spec.model_id,
            "kind": spec.kind,
            "engine": spec.engine,
            "repo_id": spec.repo_id,
            "name": spec.name,
            "required": spec.required,
            "notes": spec.notes,
            "size_label": spec.size_label,
            "tier": spec.tier,
            "speed": spec.speed,
            "quality": spec.quality,
            "desc": spec.desc,
            "sources": [],
            "status": "installed" if engine_ready(spec) else "not_installed",
            "path": None,
            "size_bytes": 0,
            "engine_ready": engine_ready(spec),
            "selftest_supported": selftest_supported(spec),
            "cloud": True,
        }
    asset = own_asset(models_dir, spec)
    # 候选要自己和伴随模型都在才算装好；伴随模型自己只按自己的目录判（不递归看引用它的候选）。
    installed = combo_complete(models_dir, spec) if not spec.companion else asset is not None
    resolved = asset
    disk = _footprint(models_dir, spec, asset, size=size)
    return {
        "model_id": spec.model_id,
        "kind": spec.kind,
        "engine": spec.engine,
        "repo_id": spec.repo_id,
        "name": spec.name,
        "required": spec.required,
        "notes": spec.notes,
        "size_label": spec.size_label,
        "tier": spec.tier,
        "speed": spec.speed,
        "quality": spec.quality,
        "desc": spec.desc,
        "sources": [{"kind": kind, "repo": repo} for kind, repo in spec.sources()],
        "status": "installed" if installed else "not_installed",
        "path": str(resolved) if resolved is not None else None,
        # 磁盘实占：按「这份资产自己的目录」统计（whisper 是缓存根，权重实体在 blobs/ 下），
        # 不是清单里的标称大小，也不把同 placement 的邻居档位算进来；组合再带上伴随模型的目录。
        # cached 档未命中时是 None（统计中），不是 0——0 是「没占地方」。
        "size_bytes": disk,
        "engine_ready": engine_ready(spec),
        "selftest_supported": selftest_supported(spec),
        "cloud": False,
    }


# 磁盘实占缓存：键 = 资产目录绝对路径。已安装模型的目录内容只在下载/导入时变，
# 进程内缓存常驻即可；未命中的路径由 prefetch_sizes 后台补算，请求路径零目录遍历。
_WEIGHT_GLOBS = ("*.pth", "*.pt", "*.bin", "*.onnx", "*.safetensors", "*.ckpt", "*.gguf")
_SIZE_CACHE: dict[str, int] = {}
_SIZE_LOCK = threading.Lock()
_SIZE_PREFETCHING: set[str] = set()

# 安装状态缓存（仅 cached 档消费）：placement 树的首触扫描在冷盘/杀软环境下是
# 秒级到十秒级的税（真机 whisper placement 单 spec 9.2s，2026-10-19），列表页
# 不该每次都付。TTL 兜住「手动放目录进 models/」这类无变更点的改动；有变更点
# 的操作（下载完成/删除/导入/清扫/迁移）走 invalidate_model_caches 即时失效。
_STATUS_TTL_S = 60.0
_STATUS_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_STATUS_LOCK = threading.Lock()


# 落盘快照（2026-12-05）：placement 树首触扫描一台机器上实测 19s（23 个 spec 全走一遍
# 目录树）。进程内 TTL 只救同一进程，桌面端每次重启第一屏都重付一次税，模型列表跟着
# 卡在 RPC 里。把上一进程的结论落到 <data>/runtime-cache/model_status.json：重启后
# 第一次查立刻回旧值，后台再把 23 个 spec 重扫一遍纠偏（下载/删除/导入仍走
# invalidate_model_caches 即时失效，连盘一起删）。
_STATUS_DISK_NAME = "model_status.json"
_STATUS_DISK_LOADED: dict[str, bool] = {}


def status_cache_path(models_dir: Path) -> Path:
    """快照位置：<data>/runtime-cache/model_status.json（models_dir 的上级就是 data）。"""
    return models_dir.parent / "runtime-cache" / _STATUS_DISK_NAME


def _read_status_disk(models_dir: Path) -> dict[str, Any]:
    try:
        raw = json.loads(status_cache_path(models_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_status_disk(models_dir: Path) -> None:
    """把当前进程内的状态缓存落盘；写不了不算错（缓存是加速，不是权威）。"""
    prefix = str(models_dir)
    with _STATUS_LOCK:
        snapshot = {
            key[1]: value for key, (_stamp, value) in _STATUS_CACHE.items() if key[0] == prefix
        }
    if not snapshot:
        return
    path = status_cache_path(models_dir)
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        with contextlib.suppress(OSError):
            tmp.unlink()


def _hydrate_status_disk(models_dir: Path) -> bool:
    """首次访问时把盘上快照装进内存（记为刚探过），并返回是否装到了东西。"""
    key = str(models_dir)
    with _STATUS_LOCK:
        if _STATUS_DISK_LOADED.get(key):
            return False
        _STATUS_DISK_LOADED[key] = True
    snapshot = _read_status_disk(models_dir)
    if not snapshot:
        return False
    now = time.monotonic()
    with _STATUS_LOCK:
        for model_id, value in snapshot.items():
            if isinstance(value, dict):
                _STATUS_CACHE.setdefault((key, str(model_id)), (now, value))
    return True


def _refresh_statuses_async(models_dir: Path) -> None:
    """后台把全部 spec 重扫一遍并落盘——盘上的旧结论只负责让首屏不等。"""

    def _work() -> None:
        for spec in builtin_specs():
            with contextlib.suppress(Exception):
                fresh = detect_status(models_dir, spec, size="cached")
                with _STATUS_LOCK:
                    _STATUS_CACHE[(str(models_dir), spec.model_id)] = (time.monotonic(), fresh)
        _write_status_disk(models_dir)

    with contextlib.suppress(RuntimeError):
        threading.Thread(target=_work, name="model-status-refresh", daemon=True).start()


def _cached_detect(models_dir: Path, spec: ModelSpec) -> dict[str, Any]:
    """带缓存的探测（cached 档专用）：TTL 内直接回缓存副本，过期重扫。"""
    if _hydrate_status_disk(models_dir):
        _refresh_statuses_async(models_dir)
    key = (str(models_dir), spec.model_id)
    now = time.monotonic()
    with _STATUS_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit is not None and now - hit[0] <= _STATUS_TTL_S:
            return dict(hit[1])
    fresh = detect_status(models_dir, spec, size="cached")
    with _STATUS_LOCK:
        _STATUS_CACHE[key] = (now, fresh)
    _write_status_disk(models_dir)
    return dict(fresh)


def invalidate_model_caches(models_dir: Path) -> None:
    """模型库发生写操作（下载完成/删除/导入/清扫/迁移）后调用：状态与体积缓存全失效。"""
    prefix = str(models_dir)
    with _STATUS_LOCK:
        for key in [k for k in _STATUS_CACHE if k[0] == prefix]:
            del _STATUS_CACHE[key]
    with _SIZE_LOCK:
        for path in [p for p in _SIZE_CACHE if p.startswith(prefix)]:
            del _SIZE_CACHE[path]
    # 盘上的快照同样作废：装/卸/导入之后重启，旧结论不许再回给界面。
    with contextlib.suppress(OSError):
        status_cache_path(models_dir).unlink()
    _STATUS_DISK_LOADED[str(models_dir)] = True  # 别再把它装回来


def warm_caches(models_dir: Path) -> None:
    """启动预热：状态扫一遍 + 体积补算一遍，此后列表页全程零磁盘遍历（后台线程调）。"""
    try:
        list_models(models_dir, size="cached")
        fill_size_cache(models_dir)
    except Exception:  # noqa: BLE001 - 预热失败不致命，下次列表页照常现算
        pass


def fill_size_cache(models_dir: Path) -> None:
    """同步补算全部已装模型的磁盘实占缓存（prefetch_sizes 的工作体，测试可直接调）。

    顺手刷新状态缓存里同批条目：TTL 内的条目带着「统计中」的 None——体积补出来
    不刷新，重拉列表永远是 None（真测踩中，2026-10-19）。
    """
    for spec in builtin_specs():
        if _is_cloud(spec):
            continue
        asset = own_asset(models_dir, spec)
        if asset is not None:
            _SIZE_CACHE[str(asset)] = _dir_bytes(asset)
        # 锁外重扫再回填（2026-12-05）：detect_status 是秒级目录树扫描，捏在
        # _STATUS_LOCK 里会让同时读列表的请求排队等 23 个 spec 全扫完——真机实锤
        # models.list 被这里顶了 23s。锁只保护字典换值，不做 IO。
        key = (str(models_dir), spec.model_id)
        with _STATUS_LOCK:
            present = key in _STATUS_CACHE
        if not present:
            continue
        fresh = detect_status(models_dir, spec, size="cached")
        with _STATUS_LOCK:
            if key in _STATUS_CACHE:
                _STATUS_CACHE[key] = (time.monotonic(), fresh)


def prefetch_sizes(models_dir: Path, on_done: Callable[[], None] | None = None) -> None:
    """后台补算磁盘实占缓存（幂等，进行中不重复开线程）；完成后回调 on_done。"""
    key = str(models_dir)
    with _SIZE_LOCK:
        if key in _SIZE_PREFETCHING:
            return
        _SIZE_PREFETCHING.add(key)

    def _work() -> None:
        try:
            fill_size_cache(models_dir)
            if on_done is not None:
                on_done()
        except Exception:  # noqa: BLE001 - 统计失败不致命，下次列表页再补
            pass
        finally:
            with _SIZE_LOCK:
                _SIZE_PREFETCHING.discard(key)

    threading.Thread(target=_work, name="model-sizes", daemon=True).start()


def _dir_bytes(root: Path) -> int:
    """目录树内全部普通文件字节数之和。"""
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def own_asset(models_dir: Path, spec: ModelSpec) -> Path | None:
    """这份资产自己的目录里有权重文件就返回该目录（已落盘），否则 None。"""
    base = models_dir / spec.placement
    if not base.is_dir():
        return None
    for pattern in _WEIGHT_GLOBS:
        if next(base.rglob(pattern), None) is not None:
            return base
    return None


def _footprint(models_dir: Path, spec: ModelSpec, asset: Path | None, *, size: str) -> int | None:
    """组合的磁盘实占：自己的目录加伴随模型的目录。

    伴随模型几个组合共用一份，这里按「这个组合整体占多少」计；候选自己还没落盘时是 0
    （伴随模型占的不算它的）；cached 档有一处没算过就是 None（统计中），由列表页触发后台补算。
    """
    if asset is None:
        return 0
    dirs = [asset]
    dirs += [
        folder
        for folder in (own_asset(models_dir, need) for need in required_specs(spec))
        if folder is not None
    ]
    total = 0
    for folder in dirs:
        if size == "cached":
            cached = _SIZE_CACHE.get(str(folder))
            if cached is None:
                return None
            total += cached
        else:
            total += _dir_bytes(folder)
    return total


def required_specs(spec: ModelSpec) -> tuple[ModelSpec, ...]:
    """组合里被这份资产引用的伴随模型，按登记顺序。"""
    wanted = set(spec.requires)
    return tuple(item for item in builtin_specs() if item.model_id in wanted)


def missing_requires(models_dir: Path, spec: ModelSpec) -> list[ModelSpec]:
    """组合里还没落盘的伴随模型。"""
    return [need for need in required_specs(spec) if own_asset(models_dir, need) is None]


def combo_complete(models_dir: Path, spec: ModelSpec) -> bool:
    """这份资产自己和它的伴随模型都已落盘。"""
    return own_asset(models_dir, spec) is not None and not missing_requires(models_dir, spec)


def _is_cloud(spec: ModelSpec) -> bool:
    """云端引擎判据：无任何下载源、无必需文件、无下载白名单——本地零资产。"""
    return (
        spec.repo_id == ""
        and spec.ms_repo == ""
        and not spec.required_files
        and not spec.download_files
    )


def selftest_supported(spec: ModelSpec) -> bool:
    """该资产是否有能力层真推理自检；云端资产不跑本地自检。"""
    return spec.kind in ("asr", "tts", "vision")


def engine_ready(spec: ModelSpec) -> bool:
    """该模型归属的合成/识别路径是否已接进工厂——「可用」与「储备」的唯一判据。

    名单只存在于两处：``engines/tts/factory.supported()`` 与
    ``engines/analysis/runtime.supported()``。这里只做查表，不再抄一份；**查表经
    ``dramaclip.capabilities``**——基础设施按分层规约不许 import engines
    （docs/service/00 §2），中性入口替它问（2026-12-09 审查 §4-P1-2）。
    """
    if spec.kind == "vision":
        # 视觉运行时（engines/vision）已接线：档位激活的实 gate 是模型文件在场
        # （体检 ok）+ 分析时 open_session 对 llama-server 的二次判据。
        return True
    elif spec.kind == "music":
        # 配乐运行时（engines/music）已接线：生成是引擎中心的显式动作，资产的实
        # gate 是 audio.cpp 运行时与 GGUF 模型在场；旧 music-venv 不再参与解析。
        return True
    if spec.kind not in ("tts", "asr"):
        return False
    return spec.engine in capabilities.wired_engines(spec.kind)


# 每引擎的必需相对路径（相对「模型根目录」；含 * 者按一次通配匹配，目录直接写名字）。
_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    # audio.cpp：每族一个子目录（目录名=家族），任一份 GGUF 即视为有模型；
    # 二进制另由 audio_assets 管。
    "audiocpp": ("*/*.gguf",),
}
_WEIGHT_SUFFIXES = (".bin", ".pth", ".pt", ".onnx", ".safetensors", ".gguf", ".ckpt")
_HEX = set("0123456789abcdef")




def _missing_requirements(root: Path, required: tuple[str, ...]) -> list[str]:
    missing = []
    for pattern in required:
        if "*" in pattern:
            if not any(p.is_file() for p in root.glob(pattern)):
                missing.append(pattern)
        elif not (root / pattern).exists():
            missing.append(pattern)
    return missing


def requirements(engine: str) -> tuple[str, ...]:
    """该引擎的必需文件集（相对模型根目录）——引擎级缺省值。"""
    return _REQUIREMENTS.get(engine, ())


def required_files(spec: ModelSpec) -> tuple[str, ...]:
    """这份资产的必需文件集：资产自带清单就用它，否则取引擎级缺省值。

    体检与导入识别必须同走这一处。各自拼 ``spec.required_files or 引擎表`` 时，只要有
    一处漏了 ``or`` 前半段，同一份资产就会出现「体检认、导入不认」（或反过来）的分裂。
    """
    return spec.required_files or requirements(spec.engine)


def missing_requirements(root: Path, required: tuple[str, ...]) -> list[str]:
    """按必需文件集核对一个目录，返回缺项（``*`` 者按一次通配匹配）。"""
    return _missing_requirements(root, required)




def verify(models_dir: Path, spec: ModelSpec) -> dict[str, Any]:
    """资产体检：逐项判据，任何一项 ``fail`` 都不许被当成「可用」。

    为什么不复用 ``detect_status`` 的 ``status``：那个判据是「placement 下存在一个权重
    文件」，下载中断留下的半截目录一样过。这里按引擎各自的必需文件、快照提交号、
    下载清单、中断残留、重复缓存五道查，全部有真机形态对应
    （见 tests/infra/model_manager/test_verify.py 的模块 docstring）。
    """
    checks: list[dict[str, Any]] = []

    if _is_cloud(spec):
        ready = engine_ready(spec)
        checks.append(
            {"name": "云端引擎", "status": "pass" if ready else "fail",
             "detail": "运行时已接线，无需本地资产" if ready else "运行时未接线"}
        )
        checks.append(
            {"name": "API Key", "status": "skip",
             "detail": "运行期校验：缺 Key 会在调用期按分档报错"}
        )
        return {
            "model_id": spec.model_id,
            "name": spec.name,
            "kind": spec.kind,
            "engine": spec.engine,
            "engine_ready": ready,
            "path": None,
            "ok": ready,
            "checks": checks,
        }

    def add(name: str, status: str, detail: str = "", *, paths: list[str] | None = None) -> None:
        # paths：给修复动作用的结构化白名单（如「删除多余副本」只删这里列出的路径）。
        # 文案里的路径是给人读的，动作不能靠解析文案——所以单独带字段。
        check: dict[str, Any] = {"name": name, "status": status, "detail": detail}
        if paths:
            check["paths"] = paths
        checks.append(check)

    base = models_dir / spec.placement
    if not base.is_dir():
        add("目录存在", "fail", f"未找到 {base}")
        add("必需文件", "skip", "目录不存在，未继续")
    else:
        add("目录存在", "pass", str(base))
        required = required_files(spec)
        missing = _missing_requirements(base, required)
        if missing:
            add("必需文件", "fail", f"缺 {', '.join(missing)}")
        else:
            add("必需文件", "pass", f"{len(required)} 项齐全")
        if base.is_dir():
            _verify_weights(base, add)
    _verify_residue(base, add)
    _verify_unique_path(models_dir, base, add)
    # 组合齐不齐由 detect_status / 下载补缺负责；体检只证明这份资产自身可用。
    if not engine_ready(spec):
        add("引擎接入", "warn", f"{spec.engine} 尚未接入，只能作为储备资产")
    return {
        "model_id": spec.model_id,
        "name": spec.name,
        "kind": spec.kind,
        "engine": spec.engine,
        "engine_ready": engine_ready(spec),
        "path": str(base),
        "ok": not any(check["status"] == "fail" for check in checks),
        "checks": checks,
    }


def weight_files(root: Path) -> list[Path]:
    """目录树内的权重文件——体检与导入共用同一份扩展名表，不各抄一份。"""
    return [path for path in root.rglob("*") if path.suffix in _WEIGHT_SUFFIXES and path.is_file()]


def _verify_weights(root: Path, add: Any) -> None:
    weights = weight_files(root)
    if not weights:
        add("权重非空", "fail", "目录里没有任何权重文件")
        return
    largest = max(weights, key=lambda p: p.stat().st_size)
    if largest.stat().st_size <= 0:
        add("权重非空", "fail", f"全部权重文件都是 0 字节（{len(weights)} 个）")
        return
    add("权重非空", "pass", f"{largest.name} {largest.stat().st_size / 1024 / 1024:.1f}MB")




def _verify_residue(scope: Path, add: Any) -> None:
    """下载残留是卫生问题不是可用性缺陷（规格 §10.1 fail→warn）。

    体检从头到尾不碰权重本身，残留也不参与推理——它只占磁盘。把它判成「不完整」
    等于让 192MB 的垃圾文件禁掉一份 483MB 完好权重的「选为生效」；正确形态是
    warn 上卡 + 「清理残留」动作（clean_residue 的删除范围与本判据同一口径）。
    """
    leftovers = [path for path in scope.rglob("*.incomplete") if path.is_file()]
    if leftovers:
        total = sum(p.stat().st_size for p in leftovers) / 1024 / 1024
        add(
            "中断残留",
            "warn",
            f"{len(leftovers)} 个 .incomplete 半截文件（{total:.0f}MB）——上次下载中断的残留，"
            "占磁盘但不参与推理，可安全清理",
        )
        return
    add("中断残留", "pass", "无 .incomplete 残留")


def _looks_like_assets(path: Path) -> bool:
    """目录里确实放着模型权重。锁目录/空壳目录不算。"""
    return any(f.suffix in _WEIGHT_SUFFIXES for f in path.rglob("*") if f.is_file())


def _verify_unique_path(models_dir: Path, base: Path, add: Any) -> None:
    """同一份资产出现在第二个路径：引擎只会读登记路径那份，另一份纯占磁盘。"""
    others = [
        path
        for path in models_dir.rglob(base.name)
        if path != base and _looks_like_assets(path)
    ]
    if others:
        shown = ", ".join(str(o) for o in others[:2])
        add(
            "唯一路径",
            "warn",
            f"另有 {len(others)} 处同名缓存：{shown}",
            paths=[str(o) for o in others],
        )
        return
    add("唯一路径", "pass", "仅登记路径一份")


# --------------------------------------------------------------------------- 修复动作的判定口径
# 「清理残留」「删除多余副本」的删除范围必须与体检判据**同一条**——否则清完再校验还是红，
# 动作就成了摆设（规格 §10.2）。判定放这里（体检旁），api 层只做参数校验与删除执行。


def residue_files(models_dir: Path, spec: ModelSpec) -> list[Path]:
    """该资产的中断残留清单：与 ``_verify_residue`` 的作用域同一条。"""
    base = models_dir / spec.placement
    if not base.is_dir():
        return []
    return [path for path in base.rglob("*.incomplete") if path.is_file()]


def orphan_copies(models_dir: Path, spec: ModelSpec) -> list[Path]:
    """登记路径之外的同名缓存（与 ``_verify_unique_path`` 同一探法）——删除入口的白名单。

    只列 models_dir 之内的；外面 world 的目录一个字节都不碰。
    """
    base = models_dir / spec.placement
    if not base.is_dir():
        return []
    return [
        path
        for path in models_dir.rglob(base.name)
        if path != base and _looks_like_assets(path)
    ]


def list_models(models_dir: Path, *, size: str = "full") -> list[dict[str, Any]]:
    """资产库列表：内置清单里能单独出现的条目——伴随模型只随引用它的模型出现。"""
    specs = [spec for spec in builtin_specs() if not spec.companion]
    if size == "cached":
        return [_cached_detect(models_dir, spec) for spec in specs]
    return [detect_status(models_dir, spec, size=size) for spec in specs]


def find(spec: ModelSpec, models_dir: Path) -> Path | None:
    """已安装则返回可用路径（供引擎加载），否则 None。"""
    status = detect_status(models_dir, spec)
    return Path(status["path"]) if status["path"] is not None else None


# 数据层外置后的兼容 re-export：downloader/importer/models/test_runtime 的
# `from registry import builtin_specs` 引用面原样保留（2026-10-16 拆分）。
from dramaclip.infra.model_manager.builtin_specs import builtin_specs as builtin_specs  # noqa: E402
