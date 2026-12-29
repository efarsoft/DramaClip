"""视觉描述引擎（P2b）：llama-server 子进程会话 + 帧采样 + 逐图 JSON 解析。

会话生命周期＝一个分析任务：任务级懒加载（首个配置了视觉档的集拉起 llama-server），
跨集复用模型，任务结束关停。失败语义是分档——视觉不可用只记 warn 落空 frames，
分析照常完成，消费端对空 frames 回退纯台词行为（同 subtitle_band 的 NULL 口径）。

形态来自 2026-10-09 真机横评：拼图单请求出局（4B 无格级定位，16 格全首格复读），
**多图独立序列可靠**——每集 16 帧全分辨率采样，4 张一组发多图请求逐图描述。

算力（2026-11-12）：本地会话按 ``vision.device``（auto/gpu/cpu，同 asr.device 词汇）
解析——auto 下 llama.cpp 构建暴露出 GPU 设备（N 卡 CUDA / 其他卡 Vulkan）且显存够
就整模型卸载，GPU 起不来回退 CPU 重启一次；显式 gpu 是承诺，不静默落 CPU。实际后端
由 ``compute()`` 回执。
"""

from __future__ import annotations

import base64
import json
import logging
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dramaclip.engines import vision_telemetry
from dramaclip.infra import cloud_governor, compute_budget, llama_device, process_guard
from dramaclip.infra.compute import (
    ComputeReport,
    ComputeUnavailableError,
    normalize_requested,
)
from dramaclip.infra.compute import cloud as cloud_report
from dramaclip.infra.ffmpeg import runner
from dramaclip.infra.openai_http import (
    auth_headers,
    chat_endpoint,
    json_body,
    mask_key,
    read_error_body,
)

MODEL_KEY = "vision.model"  # 档位 = 模型中心 kind=vision 的 model_id；空 = 视觉轨关闭
DEVICE_KEY = "vision.device"  # auto / cuda / cpu；缺省或写坏按 auto
_COMPONENT = "vision.llama"
_SERVER_REL = llama_device.SERVER_REL
_FRAMES_PER_REQUEST = 4
_FRAME_WIDTH = 640
# 云端 VL 多图组的并发请求上限：组间无共享状态、耗时主要是远端推理往返，适度并发
# 把一整集 2~4 组的等待叠起来。本地 llama-server 单进程自身排队且算力已饱和，不走
# 这条（group_workers=1）。没有真机 QPS 数据前保守取 3，避免瞬时并发触发云端限流。
_CLOUD_GROUP_WORKERS = 3
_CLOUD_GOVERNOR_POLICY = cloud_governor.CloudPolicy(
    max_concurrency=4,
    max_attempts=3,
    network_backoff=(5.0, 15.0),
    rate_backoff=(10.0, 30.0),
    server_backoff=(5.0, 15.0),
    jitter_ratio=0.1,
)
_LOGGER = logging.getLogger(__name__)
# 画面理解采样档位（vision.quality）：帧数 × 帧宽。fast 是速度换精度的档——分析
# 明显提速、封面/开场选帧精度略降；档位值参与源签名的画面 stamp（转写不陪跑）。
_QUALITY_SPECS: dict[str, tuple[int, int]] = {
    "full": (16, _FRAME_WIDTH),
    "fast": (8, 448),
}
_QUALITY_DEFAULT = "full"
_QUALITY_OFF = "off"
_LOAD_TIMEOUT_S = 600.0
_REQUEST_TIMEOUT_S = 900.0
_MMPROJ_PREFIX = "mmproj"
_GPU_LAYERS = "99"  # 整模型卸载：层数上限远超任何一档视觉模型
# CPU 必须明说：带 GPU 后端的构建不带参数启动会把能卸的全卸上显卡（2026-11-12 实测
# CUDA 构建显存 1.0→6.1GB；只给 -ngl 0 时视觉编码器仍留在卡上 1.0→2.0GB）。不写这两项，
# 「落 CPU」只是回执上的字，cpu 逃生口与显存余量把关都会失效。
_CPU_ONLY_ARGS = ["--device", "none", "-ngl", "0"]


def enabled(settings: dict[str, str]) -> bool:
    """视觉轨是否开启：云端配置启用（vision.cloud=1）或本地档位（vision.model）非空。"""
    if settings.get("vision.cloud", "").strip() == "1":
        return True
    return settings.get(MODEL_KEY, "").strip() != ""


def quality_spec(settings: dict[str, str]) -> tuple[int, int] | None:
    """画面理解采样规格 (帧数, 帧宽)；档位=off 返回 None（本轮跳过画面理解）。

    非法值按默认 full 处理：拼错的档位不该静默把画面理解关掉。
    """
    value = settings.get("vision.quality", "").strip().lower()
    if value == _QUALITY_OFF:
        return None
    return _QUALITY_SPECS.get(value, _QUALITY_SPECS[_QUALITY_DEFAULT])


def quality_stamp(settings: dict[str, str]) -> str:
    """画面理解配置签名段：采样规格变了，旧 frames 按新档位补跑。"""
    spec = quality_spec(settings)
    return _QUALITY_OFF if spec is None else f"{spec[0]}x{spec[1]}"


def _local_pieces(
    data_dir: Path, models_dir: Path, model_id: str
) -> tuple[list[Path], list[Path], Path]:
    """本地视觉档三件套（主 gguf / mmproj / llama-server.exe）——判定与诊断共用一个。

    判定在 ``open_session``，说人话在 ``diagnose_missing``：两处必须同源，否则诊断会
    报错文件（2026-12-08 事故：开着视觉档却整批静默跳过，日志只有「画面理解 0s」）。
    """
    model_dir = models_dir / "vl" / model_id
    ggufs = sorted(model_dir.glob("*.gguf"))
    mains = [p for p in ggufs if not p.name.startswith(_MMPROJ_PREFIX)]
    mmprojs = [p for p in ggufs if p.name.startswith(_MMPROJ_PREFIX)]
    return mains, mmprojs, data_dir / _SERVER_REL


def _session_key(
    data_dir: Path, exe: Path, model: Path, mmproj: Path, requested: str
) -> tuple[str, str, str, str, str]:
    """共享会话键：同一数据目录、同一组模型与运行时文件、同一设备意图才复用进程。"""

    def _resolved(path: Path) -> str:
        try:
            return str(path.resolve())
        except OSError:
            return str(path)

    return (_resolved(data_dir), _resolved(exe), _resolved(model), _resolved(mmproj), requested)


_SESSIONS: dict[tuple[str, str, str, str, str], VisionSession] = {}
_SESSIONS_LOCK = threading.Lock()


def open_session(
    data_dir: Path, models_dir: Path, settings: dict[str, str]
) -> VisionSession | CloudVisionSession | None:
    """按设置开会话：云端配置启用走 OpenAI 兼容端点（qwen-vl 等），否则本地 llama-server。

    档位空/模型未装/llama-server 缺失/云端键缺失 → None（分档，不报错）。
    返回 None 的原因由 ``diagnose_missing`` 说明——调用方要打日志就用它，别自己拼。
    """
    if settings.get("vision.cloud", "").strip() == "1":
        base_url = settings.get("vision.cloud_base_url", "").strip().rstrip("/")
        api_key = settings.get("vision.cloud_api_key", "").strip()
        model = settings.get("vision.cloud_model", "").strip()
        if base_url == "" or api_key == "" or model == "":
            return None
        return CloudVisionSession(base_url=base_url, api_key=api_key, model=model)
    model_id = settings.get(MODEL_KEY, "").strip()
    if model_id == "":
        return None
    mains, mmprojs, exe = _local_pieces(data_dir, models_dir, model_id)
    if not mains or not mmprojs or not exe.is_file():
        return None
    requested = _requested(settings)
    key = _session_key(data_dir, exe, mains[0], mmprojs[0], requested)
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(key)
        if session is None or session._closed:
            session = VisionSession(
                model_id=model_id, exe=exe, model=mains[0], mmproj=mmprojs[0],
                requested=requested, data_dir=data_dir, pool_key=key,
            )
            _SESSIONS[key] = session
        session._leases += 1
        return session


def diagnose_missing(
    data_dir: Path, models_dir: Path, settings: dict[str, str]
) -> str:
    """``open_session`` 返回 None 时的人话原因；会话正常时返回空串。

    只做诊断、不改行为：检查的就是 ``open_session`` 判的那几件东西，指到具体文件。
    """
    if settings.get("vision.cloud", "").strip() == "1":
        blanks = [
            name
            for name in ("vision.cloud_base_url", "vision.cloud_api_key", "vision.cloud_model")
            if settings.get(name, "").strip() == ""
        ]
        if blanks:
            return "云端视觉配置不全，缺 " + "、".join(blanks)
        return ""
    model_id = settings.get(MODEL_KEY, "").strip()
    if model_id == "":
        return ""
    mains, mmprojs, exe = _local_pieces(data_dir, models_dir, model_id)
    model_dir = models_dir / "vl" / model_id
    missing: list[str] = []
    if not mains:
        missing.append(f"{model_dir} 下没有主模型（*.gguf，mmproj 除外）")
    if not mmprojs:
        missing.append(f"{model_dir} 下没有视觉编码器（mmproj*.gguf）")
    if not exe.is_file():
        missing.append(f"推理运行时 {exe} 不存在")
    if not missing:
        return ""
    return (
        "；".join(missing)
        + f"（视觉档 {model_id} 需要文件与运行时在同一个数据目录下："
        "开发态是仓库 data/，安装版是 %APPDATA%/DramaClip，两者不共享）"
    )


def _device_intent(value: str | None) -> str:
    """``vision.device`` 归一：auto / gpu / cpu；cuda 是遗留别名（归一为 gpu），写坏按 auto。

    视觉轨是增强品，配置错不该挡分析。xpu/dml 这类后端钉子在视觉轨没有对应构建，
    也按 auto 处理；实际走 CUDA 还是 Vulkan，由装好的构建与设备清单决定。
    """
    try:
        requested = normalize_requested(value)
    except ValueError:
        return "auto"
    return requested if requested in ("auto", "gpu", "cpu") else "auto"


def _requested(settings: dict[str, str]) -> str:
    """设置表里的设备意图（判定见 ``_device_intent``）。"""
    return _device_intent(settings.get(DEVICE_KEY))


def sample_frames_args(
    video: str, pattern: str, *, duration_s: float, count: int = 16, width: int = _FRAME_WIDTH
) -> list[str]:
    """帧采样 ffmpeg 参数（纯函数）：fps=count/时长 → 缩到目标帧宽 → 按序号落盘。"""
    if duration_s <= 0:
        raise ValueError(f"集时长非法: {duration_s}")
    return [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        video,
        "-vf",
        f"fps={count / duration_s:.6f},scale={width}:-2",
        "-frames:v",
        str(count),
        pattern,
    ]


def parse_descriptions(
    text: str, count: int, episode_s: float, *, offset: int = 0
) -> list[dict[str, Any]]:
    """逐行解析模型输出 → 时间戳帧描述；坏行跳过不炸（分档语义）。

    第 i 帧的时间取该帧采样窗的中点 (i-0.5)*时长/帧数——帧按时间序采样，序号即时间轴。
    ``offset``：多图分组的全局帧序偏移——模型每组各自从 1 计数，解析时补回全局序。
    """
    frames: list[dict[str, Any]] = []
    step = episode_s / count if count > 0 else 0.0
    for line in text.splitlines():
        line = line.strip().strip("`").rstrip(",")
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict) or "index" not in item:
            continue
        index = int(item["index"])
        try:
            watch = int(item["watch_score"])
        except (KeyError, TypeError, ValueError):
            watch = 5
        watch = max(1, min(10, watch))
        strategy = str(item.get("hook_strategy") or "无").strip()
        if strategy not in ("视觉悖论", "身份快照"):
            strategy = "无"
        frames.append({
            "t": round((offset + index - 0.5) * step, 2),
            "shot": str(item.get("shot", "")),
            "scene": str(item.get("scene", "")),
            "people": str(item.get("people", "")),
            "action": str(item.get("action", "")),
            "mood": str(item.get("mood", "")),
            "watch_score": watch,
            "hook_strategy": strategy,
        })
    return frames


def hook_label(frame: dict[str, Any]) -> str:
    """标题 visual_hooks 行的策略后缀：命中两策略才标注，无则空串。"""
    strategy = str(frame.get("hook_strategy") or "")
    return f"（{strategy}）" if strategy in ("视觉悖论", "身份快照") else ""


def _prompt_for(count: int) -> str:
    lines = [
        f"上面按顺序给了 {count} 张独立的剧照（第 1~{count} 张，来自同一部剧的不同时刻）。"
        "请对每张图分别输出一行 JSON：",
        '{"index": 1, "shot": "景别", "scene": "场景", "people": "人物外观",'
        ' "action": "动作", "mood": "情绪", "watch_score": 7, "hook_strategy": "无"},'
        ' 其中 watch_score 是这张图作为短视频封面的视觉冲击力评分（1~10 整数）：'
        '10=极具张力（激烈动作/极端表情/强反差构图），1=平淡（站桩/过场/空景）；'
        '按画面本身的动作幅度与情绪浓度打分，不受台词影响。'
        'hook_strategy 是开场钩子策略标签，三选一：'
        '"视觉悖论"=画面元素与常识/身份强烈反差（如盛装配狼狈、豪车配工装）；'
        '"身份快照"=一眼读懂人物身份与处境的关系构图；"无"=不构成开场钩子。',
        f"要求：每张图单独观察、分别描述，{count} 张内容必须互不相同；",
        "只描述画面本身，图中出现的任何文字（底部烧录字幕、角落人名字条、书法题字）"
        "都是视频叠加物，不是画面内容，禁止写进任何字段；",
        f"{count} 行 JSON 之外不要输出任何文字。",
    ]
    return "\n".join(lines)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _describe_with(
    video: Path,
    episode_s: float,
    work_dir: Path,
    *,
    count: int,
    width: int,
    on_progress: Callable[[float, str], None] | None,
    ask_group: Callable[[list[Path], int], str],
    cancel: threading.Event | None = None,
    group_workers: int = 1,
) -> list[dict[str, Any]]:
    """采样 → 分组多图请求 → 解析的公共流程；ask_group 由本地/云端会话各自提供。

    ``group_workers>1`` 时仅并发**请求**（云端远端往返），结果一律按组序归并后再
    解析：并发完成顺序不固定，而帧时间戳依赖全局组偏移，乱序 extend 会让画面描述
    与时间轴错位。默认 1 = 逐组串行（本地单推理进程的形态）。
    """
    if episode_s <= 0:
        raise ValueError(f"集时长非法: {episode_s}")
    work_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(work_dir / "frame-%02d.png")
    sample_started = time.perf_counter()
    runner.run(
        sample_frames_args(
            str(video), pattern, duration_s=episode_s, count=count, width=width
        ),
        total_duration_s=episode_s,
        cancel=cancel,
    )
    sample_wall_s = time.perf_counter() - sample_started
    frames = sorted(work_dir.glob("frame-*.png"))
    if not frames:
        raise RuntimeError("帧采样未产出")
    groups = [
        frames[i:i + _FRAMES_PER_REQUEST] for i in range(0, len(frames), _FRAMES_PER_REQUEST)
    ]
    total_groups = len(groups)

    def _request(group_index: int, group: list[Path]) -> tuple[int, str, float]:
        # 取消检查放在真正发请求前：并发池里已排队但未开始的组，在取消后不再产生
        # 云端调用（已在飞的 HTTP 无法强撤，与串行路径需等当前请求返回一致）。
        if cancel is not None and cancel.is_set():
            raise runner.FfmpegError("已取消", cancelled=True)
        started = time.perf_counter()
        text = ask_group(group, len(group))
        return group_index, text, time.perf_counter() - started

    answered: list[tuple[int, str, float]] = []
    request_started = time.perf_counter()
    workers_used = 1
    if group_workers > 1 and total_groups > 1:
        workers_used = min(group_workers, total_groups)
        with ThreadPoolExecutor(
            max_workers=workers_used, thread_name_prefix="vision-group"
        ) as pool:
            futures = [
                pool.submit(_request, group_index, group)
                for group_index, group in enumerate(groups)
            ]
            for done, future in enumerate(as_completed(futures), start=1):
                # 首错原样上抛，由上层按「视觉不可用只落空 frames」分档处理。
                answered.append(future.result())
                if on_progress is not None:
                    on_progress(done / total_groups, f"画面理解 {done}/{total_groups} 组")
        answered.sort(key=lambda item: item[0])
    else:
        for group_index, group in enumerate(groups):
            if cancel is not None and cancel.is_set():
                raise runner.FfmpegError("已取消", cancelled=True)
            if on_progress is not None:
                on_progress(
                    (group_index + 1) / total_groups,
                    f"画面理解 {group_index + 1}/{total_groups} 组",
                )
            answered.append(_request(group_index, group))
    request_wall_s = time.perf_counter() - request_started

    frames_out: list[dict[str, Any]] = []
    for group_index, text, _call_s in answered:
        # 模型每组各自从 1 计数——解析按组序补全局偏移，时间戳才落在真实采样窗。
        frames_out.extend(
            parse_descriptions(
                text, len(frames), episode_s, offset=group_index * _FRAMES_PER_REQUEST
            )
        )
    # 组耗时之和是各请求工作量（并发时大于请求墙钟）；max 反映最慢组长尾。仅在
    # 全部组成功并解析后发布，失败/取消走异常路径，不产出半成品批次指标。
    call_seconds = [item[2] for item in answered]
    vision_telemetry.publish(
        {
            "frames_sampled": len(frames),
            "groups": total_groups,
            "group_workers": workers_used,
            "descriptions": len(frames_out),
            "sample_wall_s": round(max(0.0, sample_wall_s), 3),
            "request_wall_s": round(max(0.0, request_wall_s), 3),
            "group_call_wall_s": round(sum(call_seconds), 3),
            "group_call_max_s": round(max(call_seconds, default=0.0), 3),
        }
    )
    return frames_out


def _group_content(frames: list[Path], total: int) -> list[dict[str, Any]]:
    """多图请求的消息内容：base64 图序列 + 逐图 JSON 提示词（本地/云端同构）。"""
    content: list[dict[str, Any]] = []
    for frame in frames:
        b64 = base64.b64encode(frame.read_bytes()).decode()
        url = f"data:image/png;base64,{b64}"
        content.append({"type": "image_url", "image_url": {"url": url}})
    content.append({"type": "text", "text": _prompt_for(total)})
    return content


class CloudVisionSession:
    """云端视觉会话（OpenAI 兼容端点，qwen-vl 等）：无本地模型，按 token 计费。

    与本地 VisionSession 同接口（describe_episode/close）——帧采样、提示词、
    逐图 JSON 解析全量复用，只把传输从 llama-server 换成远端 chat/completions。
    多图组有限并发请求、按组序归并解析（云端无会话生命周期），close 是空操作。
    """

    _REQUEST_TIMEOUT_S = 300.0

    def __init__(self, *, base_url: str, api_key: str, model: str) -> None:
        self.model_id = f"cloud:{model}"
        self._endpoint = chat_endpoint(base_url)
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._answered = False
        self._governor = cloud_governor.governor_for(
            "vision", "openai_compatible", model, base_url, _CLOUD_GOVERNOR_POLICY
        )

    def compute(self) -> ComputeReport | None:
        """云端回执；一组都没答过（各集走缓存）时没有证据，不编造。"""
        return cloud_report("vision.cloud") if self._answered else None

    def describe_episode(
        self,
        video: Path,
        episode_s: float,
        work_dir: Path,
        *,
        count: int = 16,
        frame_width: int = _FRAME_WIDTH,
        on_progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        return _describe_with(
            video, episode_s, work_dir, count=count, width=frame_width,
            on_progress=on_progress, ask_group=self._ask_group, cancel=cancel,
            group_workers=_CLOUD_GROUP_WORKERS,
        )

    def _ask_group(self, frames: list[Path], total: int) -> str:
        payload = json_body({
            "temperature": 0,
            "max_tokens": 2048,
            "model": self._model,
            "messages": [{"role": "user", "content": _group_content(frames, total)}],
        })
        request = urllib.request.Request(
            self._endpoint,
            data=payload,
            headers=auth_headers(self._api_key),
        )
        def _once() -> str:
            try:
                with urllib.request.urlopen(
                    request, timeout=self._REQUEST_TIMEOUT_S
                ) as resp:
                    body = json.load(resp)
            except urllib.error.HTTPError as exc:
                detail = mask_key(read_error_body(exc, limit=300), self._api_key)
                raise RuntimeError(
                    f"云端视觉请求失败 HTTP {exc.code}: {detail}"
                ) from exc
            self._answered = True
            return str(body["choices"][0]["message"]["content"])

        def _on_retry(
            decision: cloud_governor.RetryDecision, exc: BaseException
        ) -> None:
            _LOGGER.warning(
                "云端视觉可重试失败（%s），%.1fs 后重试: %s",
                decision.reason,
                decision.delay_s,
                exc,
            )

        return self._governor.execute(_once, on_retry=_on_retry)

    def close(self) -> None:
        """云端无会话生命周期；接口与本地会话对齐。"""


class VisionSession:
    """一只 llama-server 子进程：按 (data_dir, 模型, mmproj, exe, 设备意图) 共享租约复用。

    多个分析作业并发时共用同一只进程（显存只占一份）；租约归零才真正停进程。
    直接构造的会话不走共享池（各自独立，close 即停）。
    GPU 卸载在首次拉起时解析（见模块头）：auto 下设备清单里有可用 GPU 且显存够就
    整模型卸载，拉不起来回退 CPU 重启一次；显式 gpu 失败直接抛——承诺语义，不静默降速。
    """

    def __init__(
        self, *, model_id: str, exe: Path, model: Path, mmproj: Path,
        requested: str = "auto", data_dir: Path | None = None,
        pool_key: tuple[str, str, str, str, str] | None = None,
    ) -> None:
        self.model_id = model_id
        self._exe = exe
        self._model = model
        self._mmproj = mmproj
        # gpu 承诺覆盖 CUDA 与 Vulkan 两条本地线路；open_session 与直接构造两个入口都归一
        self._requested = _device_intent(requested)
        self._data_dir = data_dir
        self._proc: subprocess.Popen[str] | None = None
        self._report: ComputeReport | None = None
        self._pool_key = pool_key
        self._leases = 0
        self._closed = False
        self._lock = threading.RLock()

    def compute(self) -> ComputeReport | None:
        """实际后端回执；会话从未拉起（各集全走缓存）时没有证据，不编造。"""
        return self._report

    def _ensure(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("视觉会话已关闭，无法继续视觉描述")
            if self._proc is not None and self._proc.poll() is None:
                return
            if self._proc is not None:
                # 进程已退出：清掉死进程重新解析拉起，不让整只共享会话永久报废
                self._discard_proc()
            choice = self._resolve_device()
            if choice.device is not None:
                backend = llama_device.backend_of(choice.device.device_id)
                try:
                    self._launch(choice.device)
                except RuntimeError as exc:
                    self._discard_proc()
                    if self._requested == "gpu":
                        raise ComputeUnavailableError(
                            f"{_COMPONENT} 请求 gpu：GPU 启动失败（{exc}）"
                        ) from exc
                    self._launch(None)
                    self._report = ComputeReport(
                        component=_COMPONENT, requested="auto",
                        resolved=backend, actual="cpu", fallback=True,
                        reason=f"GPU 启动失败（{exc}）",
                    )
                    return
                self._report = ComputeReport(
                    component=_COMPONENT, requested=self._requested,
                    resolved=backend, actual=backend, device=choice.device.name,
                )
                return
            if self._requested == "gpu":
                raise ComputeUnavailableError(f"{_COMPONENT} 请求 gpu：{choice.reason}")
            self._launch(None)
            self._report = ComputeReport(
                component=_COMPONENT, requested=self._requested,
                resolved="cpu", actual="cpu", reason=choice.reason,
            )

    def _resolve_device(self) -> llama_device.Choice:
        """按 vision.device 与设备清单定后端；cpu 直落，不跑探测。"""
        if self._requested == "cpu":
            return llama_device.Choice(None, "")
        devices = llama_device.list_devices(self._exe)
        return llama_device.choose(
            devices, llama_device.required_mb(self._model, self._mmproj),
            explicit=self._requested == "gpu",
            build=llama_device.build_backend(self._exe),
        )

    def _launch(self, device: llama_device.GpuDevice | None) -> None:
        """拉起 llama-server 并等 /health 就绪；失败抛错，不留半死进程。"""
        port = _free_port()
        self._port = port
        cmd = [
            str(self._exe),
            "-m", str(self._model),
            "--mmproj", str(self._mmproj),
            "--port", str(port),
            "-c", "12288",
            "--threads", str(compute_budget.llama_threads()),
        ]
        if device is not None:
            cmd += ["--device", device.device_id, "-ngl", _GPU_LAYERS]
        else:
            cmd += _CPU_ONLY_ARGS
        self._proc = subprocess.Popen(  # noqa: S603
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        # 生死归属：挂 kill-on-close 的 Job，服务端无论怎么退都不留孤儿
        # （2026-12-09：三个跨天孤儿占 5.85GB 显存，把本地克隆 TTS 挤死）。
        process_guard.bind_to_parent(self._proc)
        deadline = time.monotonic() + _LOAD_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(f"llama-server 提前退出，码 {self._proc.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                    if resp.status == 200:
                        return
            except urllib.error.URLError:
                time.sleep(2)
        self._discard_proc()
        raise RuntimeError(f"llama-server {_LOAD_TIMEOUT_S:.0f}s 内未就绪")

    def _discard_proc(self) -> None:
        """GPU 尝试失败的善后：掐掉进程、恢复未拉起态，CPU 重启才能走通。"""
        proc, self._proc = self._proc, None
        process_guard.stop(proc)

    def describe_episode(
        self,
        video: Path,
        episode_s: float,
        work_dir: Path,
        *,
        count: int = 16,
        frame_width: int = _FRAME_WIDTH,
        on_progress: Callable[[float, str], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """采样 → 分组多图请求 → 解析；任一环失败上抛（调用方按分档落空）。"""
        # 起进程这一步不能省：_port 只在 _ensure 里赋值，漏掉就是
        # AttributeError（4fcfde8 抽公共流程时丢了这行，本地视觉轨整条哑掉）
        self._ensure()
        return _describe_with(
            video, episode_s, work_dir,
            count=count, width=frame_width, on_progress=on_progress,
            ask_group=self._ask_group, cancel=cancel,
        )

    def _ask_group(self, frames: list[Path], total: int) -> str:
        payload = json_body({
            "temperature": 0,
            "max_tokens": 2048,
            "messages": [{"role": "user", "content": _group_content(frames, total)}],
        })
        request = urllib.request.Request(
            f"http://127.0.0.1:{self._port}/v1/chat/completions",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=_REQUEST_TIMEOUT_S) as resp:
            body = json.load(resp)
        return str(body["choices"][0]["message"]["content"])

    def close(self) -> None:
        """归还会话：租约归零才真停进程；直接构造（不在共享池）的会话 close 即停。

        只发 terminate 不等（旧实现）会在 CUDA 上下文未及时释放时留下占显存的
        「已关」进程，下一次拉起抢不到显存——收尸必须确认。
        """
        key = self._pool_key
        if key is not None:
            with _SESSIONS_LOCK:
                if self._closed:
                    return
                self._leases -= 1
                if self._leases > 0:
                    return
                self._closed = True
                if _SESSIONS.get(key) is self:
                    _SESSIONS.pop(key, None)
        with self._lock:
            self._closed = True
            proc, self._proc = self._proc, None
            process_guard.stop(proc)
