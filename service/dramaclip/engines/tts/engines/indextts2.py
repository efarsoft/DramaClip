"""IndexTTS-2.5 引擎：子进程桥到隔离 venv worker（主 venv Python 3.13 与上游
`<3.12` 约束、transformers 4.52 vendored 内部 API 均不兼容，物理隔离是唯一干净解）。

worker 进程常驻（一次加载模型），按行 JSON 协议逐段合成；voice=参考音频绝对路径
（零样本克隆：任意 3~10 秒人声 wav）。首次合成前若隔离 venv 不存在，引导脚本可
重建（见 ensure_runtime）。
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from collections import deque
from pathlib import Path

from dramaclip.engines.tts import emotion, reference_qc
from dramaclip.engines.tts.base import EngineCaps
from dramaclip.engines.tts.local_bridge import (
    WorkerBridge,
    WorkerTransportError,
    concat_wav,
    finalize_audio,
)
from dramaclip.engines.tts.text_split import split_long_text
from dramaclip.infra import compute, compute_budget, runtime_copy
from dramaclip.infra.model_manager import worker_bridge
from dramaclip.infra.paths import resolve_data_dir

_WORKER_SRC = Path(__file__).parents[1] / "workers" / "indextts_worker.py"
_LAUNCH_TIMEOUT_S = 600.0  # 首次加载全模型：CPU 实测 ~25s，留足余量
_SYNTH_TIMEOUT_S = 1200.0  # 单块上限跟 48 字块走：48 字 ≈ 12s 音频，低显存 RTF 60.8 实测 ≈ 730s
_WORKER_RETRY_ATTEMPTS = 2  # EOF/broken pipe/看门狗后重建当前请求一次，不无限重试

#: 克隆场景的单块字符预算。worker 协议只透传 {id,text,voice,out,lang}，传不了预算，
#: 只能在 split 层收紧。2026-12-09 用现存文案对账：101 段旁白的中位段长 62 字，
#: 32 字预算会把 85% 的段切成两块以上；预算上调后多数段能少切几刀，拼接点与
#: 重试粒度同步减少。上限受单块推理时长约束——48 字 ≈ 12s 音频，低显存 RTF 60.8
#: 实测下 ≈ 730s，所以 _SYNTH_TIMEOUT_S 取 1200s 留出余量（业主 2026-12-09 定 48）。
_CLONE_MAX_CHARS = 48
#: 装箱软目标：文案纪律是「一句 15–25 字」，装箱到 24 左右就断，不为少一块把
#: 两三个子句粘成一大块（业主 2026-12-09 给的正解：引导语 / 引语 / 动作 /
#: 条件 各自成块）。硬上限仍是 _CLONE_MAX_CHARS。
_CLONE_TARGET_CHARS = 24

#: worker 落盘采样率（量自隔离 venv 内 infer_v2_5.py：sampling_rate = 22050）。
_SAMPLE_RATE = 22050

#: 模型加载判据文件（与 registry._REQUIREMENTS["indextts2"] 同口径的轻探测副本）。
_REQUIRED_FILES = ("config.yaml", "gpt.pth", "s2mel.pth")

#: w2v-bert-2.0 的权重文件名（HF repo 里二者其一；实测一线机为 model.safetensors
#: 2214MB + conformer_shaw.pt 2221MB）。上游 ``ensure_models_available`` 只按
#: 「目录存在且非空」判齐——下载被 300s 自检超时打断后，目录里只剩 config.json
#: 也算非空，于是永远跳过补齐，加载时 transformers 报
#: 「Error no file named pytorch_model.bin, model.safetensors ... found in directory」。
#: 2026-12-10 新机自检实锤（先 RPC 超时、再永久不可用，就是这条链）。
_W2V_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")
#: 权重下限 1MB：真权重都在 GB 级，防 0 字节/半截文件被当齐。
_W2V_MIN_BYTES = 1 << 20

#: HF 官方源在国内常见「TCP 能握手、拉 4.4GB 拉不动」：上游 ``need_proxy()``
#: 一旦判直连就只走 HF 官方，下不完即上面那条半截目录。未显式指定
#: ``HF_ENDPOINT`` 时兜国内可达镜像（与 config 的 download.hf_mirror 默认值同址，
#: 用户自己设了环境变量则尊重用户的）。
_HF_MIRROR = "https://hf-mirror.com"
_AUX_TIMEOUT_S = 3600.0
_AUX_LOCK = threading.Lock()

_RUNTIME_OK: bool | None = None


def _runtime_ready() -> bool:
    """导入探针已通过（进程内缓存）。

    单独成函数而不是在各处直接写 ``_RUNTIME_OK is True``：类型检查器会把模块
    变量在第一次判断之后收窄成「不是 True」，锁内的第二次检查在它看来就是
    死分支——而那一次检查正是为「等锁期间别的线程已把探针跑通」留的。
    """
    return _RUNTIME_OK is True


def _venv_python() -> Path:
    # 与 CosyVoice 共用的 TTS 运行时（infra/model_manager/tts_runtime.py 维护）
    return resolve_data_dir() / "runtimes" / "tts-venv" / "Scripts" / "python.exe"


def _src_dir() -> Path:
    return resolve_data_dir() / "runtimes" / "indextts-src"


#: 并行槽位总数（>1 时每个 worker 按「核数 / 槽位数」限线程，见 `_worker_env`）
_SLOT_COUNT = 1
_SLOT_COUNT_LOCK = threading.Lock()


def set_worker_layout(slots: int) -> None:
    """告知本进程这一批要开几个槽位：worker 的 torch 线程预算按它平分。"""
    global _SLOT_COUNT
    with _SLOT_COUNT_LOCK:
        _SLOT_COUNT = max(1, int(slots))


def _worker_env() -> dict[str, str]:
    with _SLOT_COUNT_LOCK:
        slots = _SLOT_COUNT
    return {
        "DRAMACLIP_INDEXTTS_SRC": str(_src_dir()),
        # 协议是 UTF-8；不指定时子进程按系统 ANSI 代码页解码中文。
        "PYTHONIOENCODING": "utf-8",
        # 线程预算：N 个 worker 各吃满全部核时，并行只换来互相踩踏（实测 2 槽位
        # 只快 7%），所以主进程按槽位数平分核数下发。
        "DRAMACLIP_TTS_THREADS": str(max(1, compute_budget.cpu_count() // slots)),
    }


#: 槽位 0 的历史桥：外部与测试只认这一个对象，属性打桩（`_BRIDGE._proc`）必须
#: 对它生效，所以它永远是同一个实例，绝不在 `_bridge_for(0)` 里另造。
_BRIDGE = WorkerBridge(
    label="IndexTTS",
    worker_src=_WORKER_SRC,
    venv_python=_venv_python,
    env=_worker_env,
    launch_timeout_s=_LAUNCH_TIMEOUT_S,
    synth_timeout_s=_SYNTH_TIMEOUT_S,
    pre_spawn=lambda models_dir: _ensure_aux_models(models_dir),
)
_BRIDGES: dict[int, WorkerBridge] = {0: _BRIDGE}
_BRIDGES_LOCK = threading.Lock()


def _new_bridge() -> WorkerBridge:
    return WorkerBridge(
        label="IndexTTS",
        worker_src=_WORKER_SRC,
        venv_python=_venv_python,
        env=_worker_env,
        launch_timeout_s=_LAUNCH_TIMEOUT_S,
        synth_timeout_s=_SYNTH_TIMEOUT_S,
        pre_spawn=lambda models_dir: _ensure_aux_models(models_dir),
    )


def _bridge_for(slot: int) -> WorkerBridge:
    """槽位 → 独立 worker 桥（一个槽位一个常驻进程）。

    并集合成的并发单位必须是进程：桥是「一行请求一行应答」的会话，两个线程
    共用一个进程只会把应答配错。槽位 0 返回历史那个唯一桥，串行路径行为不变。
    """
    key = max(0, int(slot))
    if key == 0:
        return _BRIDGE
    with _BRIDGES_LOCK:
        bridge = _BRIDGES.get(key)
        if bridge is None:
            bridge = _new_bridge()
            _BRIDGES[key] = bridge
        return bridge


#: 导入探针预算。冷启动单跑实测 6.6s，6 个并发 15s；但真机 2026-12-08 17:54
#: 六条出片同时进 TTS 时，探针撞上 4 个 worker 的模型加载抢 CPU/IO，30s 预算
#: 全超时，六个模式一起被判「环境未就绪」——环境其实是好的。
_PROBE_TIMEOUT_S = 120.0
_RUNTIME_LOCK = threading.Lock()
_RUNTIME_PROBE_ERROR = ""


def _venv_missing() -> str | None:
    """硬条件：隔离 venv 的 python 根本不存在。这是事实，不是探针推断。"""
    py = _venv_python()
    if py.is_file():
        return None
    return runtime_copy.missing_venv_detail(py)


def _probe_runtime() -> str | None:
    """跑一次导入探针：通过返回 None，否则返回人话原因。

    成功即进程内缓存（逐段合成每段跑 30s import 是纯开销）；失败不缓存，
    venv 中途修好能立刻恢复。加锁串行 + 双检：同一批并发 job 只跑一次探针，
    不再各自起一个 python 互相抢 IO。
    """
    global _RUNTIME_OK, _RUNTIME_PROBE_ERROR
    if _runtime_ready():
        return None
    with _RUNTIME_LOCK:
        if _runtime_ready():
            return None
        missing = _venv_missing()
        if missing:
            _RUNTIME_PROBE_ERROR = missing
            return missing
        py = _venv_python()
        # 探针必须与 indextts_worker 同一导入契约：indextts 不是 pip 包，源码落位在
        # runtimes/indextts-src，靠 sys.path 引入——裸 `import indextts` 永远
        # ModuleNotFoundError，引擎会被自己的探针冤判成「未装运行环境」。
        probe_code = (
            f"import sys; sys.path.insert(0, r'{_src_dir()}'); import indextts, torch"
        )
        try:
            probe = subprocess.run(  # noqa: S603 - 固定路径受控参数
                [str(py), "-c", probe_code],
                capture_output=True,
                timeout=_PROBE_TIMEOUT_S,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            _RUNTIME_PROBE_ERROR = f"导入探针超时（>{_PROBE_TIMEOUT_S:.0f}s）"
            return _RUNTIME_PROBE_ERROR
        except OSError as exc:
            _RUNTIME_PROBE_ERROR = f"导入探针起不来：{exc}"
            return _RUNTIME_PROBE_ERROR
        if probe.returncode == 0:
            _RUNTIME_OK = True
            _RUNTIME_PROBE_ERROR = ""
            return None
        tail = (probe.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        _RUNTIME_PROBE_ERROR = (
            "导入 indextts/torch 失败：" + (" / ".join(tail[-3:]) or f"rc={probe.returncode}")
        )
        return _RUNTIME_PROBE_ERROR


def runtime_ready() -> bool:
    """隔离 venv 能按 worker 同款引导 import indextts（供自检/测试问一句是或否）。"""
    return _probe_runtime() is None


def shutdown_worker() -> None:
    """服务退出时收走全部常驻 worker：Windows 上不收会留孤儿 python.exe

    一直占着数 GB 的模型内存/显存。挂在优雅退出路径（system.shutdown/SIGTERM
    → service_app.run 的 finally）上；Electron 强杀（TerminateProcess）到不了
    这里，那类场景进程树随主进程终止，无法善后。首次 spawn 时桥已向
    worker_bridge 自登记，退出钩子会一并收割；本函数保留给显式关闭与测试打桩。

    并行后一个引擎可能有 N 个槽位进程，逐个收——只收槽位 0 会漏掉其余几个，
    它们照样把模型内存钉死到重启为止。
    """
    with _BRIDGES_LOCK:
        bridges = list(_BRIDGES.values())
    for bridge in bridges:
        bridge.shutdown()


def _ensure_worker(models_dir: Path | None, device: str = "auto") -> subprocess.Popen[str]:
    """槽位 0 的历史入口：签名保持两参（外部与测试只认这个形状）。"""
    return _BRIDGE.ensure(models_dir, device)


def _ensure_slot_worker(
    models_dir: Path | None, device: str = "auto", slot: int = 0
) -> subprocess.Popen[str]:
    """按槽位取 worker：槽位 0 走历史入口，其余走各自的桥。"""
    if slot == 0:
        return _ensure_worker(models_dir, device)
    return _bridge_for(slot).ensure(models_dir, device)


_AUX_READY = False

#: 补齐脚本：先按权重文件修 w2v-bert 的半截目录，再走上游的全量补齐。
#: 判据写在隔离解释器里跑（模型目录只有它读得到），主进程不碰磁盘布局。
_AUX_PROBE = """
import os, sys
sys.path.insert(0, r"{src}")
from indextts.utils import model_download as md
mdir = r"{model_dir}"
w2v = os.path.join(mdir, "hf_cache", "w2v-bert-2.0")
weights = {weights!r}

def _ok(name):
    try:
        return os.path.getsize(os.path.join(w2v, name)) >= {min_bytes}
    except OSError:
        return False

if os.path.isdir(w2v) and os.listdir(w2v) and not any(_ok(n) for n in weights):
    print(">> w2v-bert-2.0 目录非空但缺权重（上次下载被中断），续传补齐...", flush=True)
    md.snapshot_download("facebook/w2v-bert-2.0", local_dir=w2v)
md.ensure_models_available(mdir)
print(">> 辅助模型就绪", flush=True)
"""


def _aux_env() -> dict[str, str]:
    env = dict(os.environ)
    # 「判直连」的机器拉 HF 官方源往往下不完，兜一层国内镜像；用户显式设了就不动
    # （空串按没设算——Windows 上留空变量比删掉更常见）。
    if not env.get("HF_ENDPOINT"):
        env["HF_ENDPOINT"] = _HF_MIRROR
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _ensure_aux_models(models_dir: Path | None) -> None:
    """worker 拉起前补齐上游辅助模型（bigvgan/w2v-bert/semantic_codec/campplus）。

    上游 ensure_models_available 有两处缺口（2026-11-19 与 2026-12-10 两次自检
    实锤）：① bigvgan 只按文件判，下载中断过一次（半截被清）就永远缺；
    ② w2v-bert 只看「目录在不在、非不非空」，下载被自检 300s 超时打断后剩下
    config.json 也算齐，加载必炸 OSError「no file named pytorch_model.bin...」。
    引擎层在 spawn 前显式补齐：文件齐时是毫秒级空转，缺时走上游真下载（可续传），
    失败原文抛；下载输出逐行进服务日志，免得客户端超时后无从判断卡在哪。
    """
    global _AUX_READY
    if _AUX_READY:
        return
    with _AUX_LOCK:
        if _AUX_READY:  # 等锁期间别的线程已经补完
            return
        venv_py = _venv_python()
        if not venv_py.is_file():
            return  # 无运行环境：spawn 自会如实报错，预检不是这条错误链的负责段
        model_dir = (
            Path(models_dir) if models_dir is not None
            else resolve_data_dir() / "models" / "tts" / "indextts2"
        )
        probe = _AUX_PROBE.format(
            src=_src_dir(),
            model_dir=model_dir,
            weights=_W2V_WEIGHT_FILES,
            min_bytes=_W2V_MIN_BYTES,
        )
        log = logging.getLogger(__name__)
        log.info("IndexTTS 辅助模型预检：%s（缺件时在此下载，可重复执行续传）", model_dir)
        proc = subprocess.Popen(  # noqa: S603 - 固定解释器受控参数
            [str(venv_py), "-c", probe],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=_aux_env(),
        )
        tail: deque[str] = deque(maxlen=40)

        def _pump() -> None:
            if proc.stdout is None:
                return
            for raw in proc.stdout:
                line = raw.rstrip()
                if line:
                    tail.append(line)
                    log.info("[IndexTTS 辅助模型] %s", line)

        reader = threading.Thread(target=_pump, name="indextts-aux-log", daemon=True)
        reader.start()
        try:
            code = proc.wait(timeout=_AUX_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)
            raise RuntimeError(
                f"IndexTTS 辅助模型补齐超时（>{int(_AUX_TIMEOUT_S)}s）："
                "网络不通或权重过大，重试会从断点续传"
            ) from None
        finally:
            reader.join(timeout=10)
        if code != 0:
            detail = "\n".join(list(tail)[-6:])[-300:]
            raise RuntimeError(
                f"IndexTTS 辅助模型补齐失败（bigvgan/w2v-bert 等，网络重试可解）："
                f"{detail or '未知原因'}"
            )
        _AUX_READY = True


class IndexTts2Engine:
    def __init__(self, model_dir: Path | None = None, device: str = "auto") -> None:
        self._model_dir = model_dir
        self._device = compute.normalize_requested(device)
        # 并发槽位：0=历史唯一 worker；调度器给每个并行槽位配一台引擎实例并
        # `use_worker_slot(i)`，这样两台引擎不会撞进同一个行协议会话。
        self._slot = 0

    def use_worker_slot(self, slot: int) -> None:
        self._slot = max(0, int(slot))

    def plan_worker_layout(self, slots: int) -> None:
        """把「本批开几个槽位」转达给 worker 线程预算（同进程共用一份布局）。"""
        set_worker_layout(slots)

    def release_worker(self) -> None:
        """收走本实例的常驻 worker 进程（并行槽位用完即还内存）。

        并行槽位是「一次导出内」的临时账：导出结束还挂着 3 个各吃 5GB 的进程，
        等于把并行收益换成常驻内存，下一单还没开始就把机器压住了。槽位 0 不在此
        列——它是共享的历史桥，由退出钩子统一收（`shutdown_worker`）。
        """
        if self._slot == 0:
            return
        with _BRIDGES_LOCK:
            bridge = _BRIDGES.pop(self._slot, None)
        if bridge is not None:
            bridge.shutdown()

    @property
    def worker_slot(self) -> int:
        return self._slot

    @property
    def name(self) -> str:
        return "indextts2"

    def capabilities(self) -> EngineCaps:
        available, reason = self.is_available()
        return EngineCaps(
            sample_rate=_SAMPLE_RATE,
            supports_cloning=True,  # 零样本克隆：voice=参考音频路径，桥已接通
            # 情绪与定长都已接通：桥的 `extra` 进 job，worker 按「键存在即生效」
            # 转给 2.5 的 infer（emo_vector / duration_factor）。
            supports_emotion=True,
            speed_control="native",
            available=available,
            reason=reason,
        )

    def is_available(self) -> tuple[bool, str]:
        """能不能用：模型文件齐 + 隔离解释器在。

        导入探针**不在这里**（与 ``synthesize`` 同一条纪律，见那里的注释）：探针跑在
        独立进程里，会被 worker 的模型加载抢 CPU/IO 而超时，把它当门禁就是拿不可靠的
        判据做最粗的否决——引擎卡上「就绪」与出片时报「未就绪」自相矛盾正是这么来的。
        真跑不起来的，由 worker 如实上抛。
        """
        if self._model_dir is not None:
            missing = [
                name
                for name in _REQUIRED_FILES
                if not (self._model_dir / name).is_file()
            ]
            if missing:
                return False, f"缺模型：{self._model_dir} 下没有 {', '.join(missing)}"
        py = _venv_python()
        if not py.is_file():
            return False, runtime_copy.missing_runtime(
                "IndexTTS",
                detail=runtime_copy.missing_venv_detail(py),
                venv_python=py,
            )
        return True, "运行环境与模型就绪"

    def compute(self) -> compute.ComputeReport | None:
        proc = _bridge_for(self._slot).current_proc()
        hello = _bridge_for(self._slot).hello_of(proc) if proc is not None else None
        if hello is None:
            return None
        device_str = str(hello.get("device") or "")
        # xpu 落点此前被换算成 cpu——「请求 xpu 实际 cpu：无原因」的谎就是它撒的
        # （worker 明明在 xpu 上真算成功，2026-11-19 Arc 130T 自检实锤）
        actual = (
            "cuda" if device_str.startswith("cuda")
            else "xpu" if device_str.startswith("xpu")
            else "cpu"
        )
        fallback = bool(hello.get("fallback"))
        resolved = (
            "cuda" if fallback or actual == "cuda"
            else "xpu" if actual == "xpu"
            else "cpu"
        )
        return compute.ComputeReport(
            component="tts.indextts2",
            requested=str(hello.get("requested") or self._device),
            resolved=resolved,
            actual=actual,
            fallback=fallback,
            reason=str(hello.get("reason") or ""),
        )

    def synthesize(
        self,
        text: str,
        voice: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> Path:
        """合成到 out_path。

        `emo` 是语义档（见 `engines/tts/emotion.py`），不是模型参数；翻成八维向量
        在 `_synth_one` 里做一次，长文本分块时每块都带同一份情绪——切块的边界是
        句子，不是情绪的边界。
        `duration_factor` 只给「按窗口合成」用：>1 放慢、<1 加快，2.5 的 infer 直收。
        """
        # 只有「venv 根本不存在」是硬失败。导入探针失败不算：它跑在独立进程里，
        # 会被 worker 的模型加载抢 CPU/IO（17:54 六并发全超时，六个模式一起判死，
        # 环境是好的）。真正要跑的是 worker，探针无权否决它——失败由 worker
        # 如实上抛，这里的 warning 只是留痕。
        if not runtime_ready():
            missing = _venv_missing()
            if missing:
                py = _venv_python()
                raise RuntimeError(
                    runtime_copy.missing_runtime(
                        "IndexTTS", detail=missing, venv_python=py
                    )
                )
            logging.getLogger(__name__).warning(
                "IndexTTS 导入探针未通过（%s）：仍交给 worker 试，失败由 worker 如实上抛",
                _RUNTIME_PROBE_ERROR or "未知原因",
            )
        if voice == "" or not Path(voice).is_file():
            raise ValueError(
                "IndexTTS 需要参考音频作为音色（任意 3~10 秒人声 wav），"
                f"当前 voice 不是有效文件：{voice or '(空)'}"
                "——请在引擎中心选择参考音频，或把配音引擎切到 Edge/Kokoro"
            )
        # B6 质检：poor 只留痕不阻断——质检是报告不是门禁，用户可能就是要用这段
        # 参考，拦死是假门禁（硬约束是批次一的「显式引擎不回退」，不在这一层）。
        # 为什么不做 (ref_audio, ref_text) 重转写核对：worker 桥协议只透传
        # {id,text,voice,out,lang}，没有 ref_text 槽位，IndexTTS2 内部自转写
        # 参考音频——「参考对不配对」这个问题形态在当前接入里不存在。
        quality = reference_qc.inspect_reference(Path(voice))
        if quality.grade == "poor":
            logging.getLogger(__name__).warning(
                "indextts2 参考音频质检 poor（%s）：%s",
                quality.metrics or "无指标",
                "；".join(quality.reasons),
            )
        # B7 长文本：克隆预算收紧切块（见 _CLONE_MAX_CHARS 注释），逐块送 worker，
        # wav 帧拼接落单文件——对调用方透明（契约见 base.TtsEngine）。
        # 拼接后实测时长由下游 audio_duration_s 读最终音频天然取得；批次二 hook
        # 槽位的 atempo 决策用的就是那个实测值，无需在这里做任何补偿。
        # 中文数字归一化不在这一层做：worker 上游 infer(text_normalization=True)
        # 自己归一化（实测默认值），这里再转一遍就是双重转换。
        chunks, dropped = split_long_text(
            text, max_chars=_CLONE_MAX_CHARS, target_chars=_CLONE_TARGET_CHARS
        )
        # 生成一律落到 WAV，交付格式由 `finalize_audio` 一次收口：worker 的 `infer`
        # 见 `.mp3` 就自己编 32kbps，分块拼接那条又会把 PCM 直接写进 `.mp3`
        # （扩展名骗人 + 同片两种音质），两路都必须绕开它的既定行为。
        render = out_path.with_name(f".{out_path.stem}.render.wav")
        try:
            if len(chunks) <= 1:
                self._synth_one(text, str(Path(voice).resolve()), render, emo=emo,
                                duration_factor=duration_factor)
            else:
                parts_dir = out_path.parent / f".{out_path.stem}.parts"
                parts_dir.mkdir(parents=True, exist_ok=True)
                try:
                    ref = str(Path(voice).resolve())
                    parts: list[Path] = []
                    for index, chunk in enumerate(chunks):
                        part = parts_dir / f"part-{index:04d}.wav"
                        self._synth_one(chunk, ref, part, emo=emo,
                                        duration_factor=duration_factor)
                        parts.append(part)
                    concat_wav(parts, render)
                finally:
                    for part in parts_dir.glob("*"):
                        part.unlink(missing_ok=True)
                    parts_dir.rmdir()
            finalize_audio(render, out_path)
        finally:
            render.unlink(missing_ok=True)
        if dropped:
            logging.getLogger(__name__).info(
                "indextts2 长文本切分丢弃 %d 个空块（%d 块合成）", dropped, len(chunks)
            )
        return out_path

    def _synth_one(
        self,
        text: str,
        ref: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> None:
        """送一个 job 给 worker 并等应答（协议见文件头注释）。

        IO 锁/看门狗/握手记账在 local_bridge 单源—— cosyvoice 同引，一次挂死
        不再能把任一引擎的合成链锁死。
        """
        bridge = _bridge_for(self._slot)
        extra: dict[str, object] = {}
        vector = emotion.to_vector(emo)
        if any(vector):
            extra["emo_vector"] = vector
            extra["emo_alpha"] = 1.0  # 向量已按强度算好，不要再被 alpha 二次缩放
        if duration_factor is not None:
            extra["duration_factor"] = round(max(0.5, min(2.0, float(duration_factor))), 4)
        errors: list[RuntimeError] = []
        for attempt in range(_WORKER_RETRY_ATTEMPTS):
            proc = _ensure_slot_worker(self._model_dir, self._device, self._slot)
            try:
                bridge.synth_one(proc, text, ref, out_path, extra=extra or None)
                return
            except (worker_bridge.WorkerWatchdogTimeout, WorkerTransportError) as exc:
                errors.append(exc)
                bridge.discard(proc)
                if attempt + 1 < _WORKER_RETRY_ATTEMPTS:
                    logging.getLogger(__name__).warning(
                        "IndexTTS worker 传输故障，重建重试 %d/%d：%s",
                        attempt + 1,
                        _WORKER_RETRY_ATTEMPTS,
                        exc,
                    )
        detail = "；".join(str(error) for error in errors)
        raise RuntimeError(
            f"IndexTTS worker 重建重试后仍失败（{_WORKER_RETRY_ATTEMPTS} 次）：{detail}"
        ) from errors[-1]
