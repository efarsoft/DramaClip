"""PyInstaller sidecar 构建：service → resources/dramaclip-service/（onedir）。

用法：.venv/Scripts/python.exe scripts/build-service.py
产物：resources/dramaclip-service/dramaclip-service.exe（gitignored，
由 electron-builder extraResources 随安装包分发；主进程打包模式经
DRAMACLIP_RESOURCES_DIR 注入该目录）。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

# CI/异常终端的代码页不一定是 UTF-8（GitHub Windows runner 是 cp1252）：中文进度行
# 不许把构建打挂（真机 2026-10-21 首次 CI 打包实证）。stdout/stderr 可能缺席（pythonw）。
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = REPO_ROOT / "service"
BUILD_DIR = REPO_ROOT / "build" / "service"
DIST_DIR = BUILD_DIR / "dist" / "dramaclip-service"
OUTPUT_DIR = REPO_ROOT / "resources" / "dramaclip-service"
EXE = DIST_DIR / "dramaclip-service.exe"

# 懒加载闭包断言用本脚本自己当子进程（同解释器 = 同一份依赖）：父进程算不了，因为
# 父进程在断言之前没导入过这些库，而「导入后解释器里有什么」正是要量的东西。
_CLOSURE_FLAG = "--runtime-closure"
_CLOSURE_MARK = "RUNTIME_CLOSURE_JSON:"
_LAZY_IMPORT = re.compile(r"""import_module\(\s*["']([\w.]+)["']""")
# 我方自己的模块静态可达；worker 侧的 acestep 在配乐运行时的解释器里跑，不吃主包
_LAZY_ROOT_SKIP = ("dramaclip", "acestep")

# PYZ 断言的禁入清单（E-2）：主包零 torch 是「本地智能运行环境按需装」的前提，
# 谁把这个假设打破谁就把 2.5GB+ 带回安装包（2026-10-16 cu126 事故包实测 4.8GB）。
_BANNED_PREFIXES = ("torch", "transformers", "funasr", "kokoro", "misaki")

# 重依赖随包清单（E-2 起 torch 系移出：funasr/kokoro 的 torch 依赖在本地智能
# 运行环境 tts-venv 的 worker 进程里执行，主包零 torch）。懒加载可被字节码扫描
# 发现——transcriber/kokoro 的进程内回退分支仍写着 import torch/funasr/kokoro，
# 靠下方 EXCLUDES 压制（excludes 优先级高于扫描发现）。
HIDDEN_IMPORTS = [
    "faster_whisper",
    "ctranslate2",
    "scenedetect",
    "librosa",
    "soundfile",
    "scipy",
    "edge_tts",
    # 云端 ASR 适配器：包内 import 写在函数里，静态扫描能看见；仍显式登记，
    # 防止 PyInstaller 版本差异或条件分支把它漏掉（v0.2.6 安装包缺 SDK 的教训）。
    "dashscope",
    # 测 BPM/拍点时 librosa 才被懒加载，它的依赖链里 scipy.sparse 经 array_api_compat
    # 动态克隆 numpy 命名空间才摸到 numpy.testing → unittest：静态分析看不见，只有
    # 真导入一次才知道。此前它躺在体积排除表里，冻结包里曲库 BPM 与床曲首拍测量
    # 全部失败（降级 None），源码环境却正常（2026-12-09 冻结包实测）。
    "unittest",
]

# 体积排除表（docs/00 ADR：Python 打包体积→排除表）
# 注：pip/setuptools/wheel 不可排除——与 PyInstaller 运行时钩子冲突（ValueError already imported）
EXCLUDES = [
    "tkinter",
    "pytest",
    "ruff",
    "mypy",
    "IPython",
    "matplotlib",
    "PyQt5",
    "PySide6",
    # unittest 曾在这里（体积排除表）：它是 librosa 懒加载链上的运行时硬需求，已改登记 hidden import
    "pydoc_data",
    # E-2 torch 系：主包零 torch（构建机 venv 装没装都不进包），运行时走 tts-venv
    "torch",
    "torchaudio",
    "torchvision",
    "transformers",
    "funasr",
    "kaldiio",
    "kokoro",
    "misaki",
]

ENTRY = """\
from dramaclip.__main__ import main

raise SystemExit(main())
"""


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == _CLOSURE_FLAG:
        return _dump_runtime_closure(sys.argv[2:])
    parser = argparse.ArgumentParser(description="构建 DramaClip Python sidecar")
    parser.add_argument(
        "--cuda",
        action="store_true",
        help=(
            "收集 NVIDIA CUDA 运行库（nvidia-cublas-cu12 / nvidia-cudnn-cu12，"
            "需先在 venv 安装；体积 +~700MB）"
        ),
    )
    args = parser.parse_args()

    # E-2 起构建 venv 里有没有 torch、是什么变体都无关紧要（EXCLUDES 压制）——
    # 旧的「禁 CUDA torch 预检」退役；发布守卫改由产物 PYZ 断言承担（见下方）。
    rc = _require_dashscope()
    if rc != 0:
        return rc
    rc = _assert_runtime_base_packaged()
    if rc != 0:
        return rc
    # 算力变体必须在打包前钉死：混装时谁生效取决于安装顺序，产物不可复现
    rc = _assert_single_onnxruntime(cuda=args.cuda)
    if rc != 0:
        return rc

    entry = BUILD_DIR / "sidecar_entry.py"
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    entry.write_text(ENTRY, encoding="utf-8")

    print("[build-service] PyInstaller 开始…")
    cmd = [sys.executable, "-m", "PyInstaller", *_pyinstaller_args(cuda=args.cuda), str(entry)]
    result = subprocess.run(cmd, check=False)
    if result.returncode != 0:
        print("[build-service] PyInstaller 失败", file=sys.stderr)
        return result.returncode

    rc = _assert_pyz_free_of_torch()
    if rc != 0:
        return rc
    rc = _assert_dashscope_packaged()
    if rc != 0:
        return rc
    rc = _assert_worker_sources_packaged()
    if rc != 0:
        return rc
    rc = _assert_rapidocr_packaged()
    if rc != 0:
        return rc
    rc = _assert_lazy_imports_packaged()
    if rc != 0:
        return rc
    rc = _assert_onnxruntime_in_payload()
    if rc != 0:
        return rc

    if OUTPUT_DIR.exists():
        shutil.rmtree(OUTPUT_DIR)
    shutil.copytree(DIST_DIR, OUTPUT_DIR)

    total = sum(f.stat().st_size for f in OUTPUT_DIR.rglob("*") if f.is_file())
    print(f"[build-service] 完成: {OUTPUT_DIR}")
    print(f"[build-service] 体积: {total / 1024 / 1024:.0f} MB")
    return 0


def _pyinstaller_args(*, cuda: bool) -> list[str]:
    """PyInstaller 的全部参数（入口脚本除外）。

    单列成函数是为了能被测试直接检查：哪些包内数据、哪些按路径执行的 worker 源码
    必须随包，在这里就能逐项对账——漏一项只有装测产物才暴露（dev/CI 从源码跑探不到）。
    """
    args: list[str] = [
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "dramaclip-service",
        "--paths",
        str(SERVICE_DIR),
        "--distpath",
        str(BUILD_DIR / "dist"),
        "--workpath",
        str(BUILD_DIR / "work"),
        "--specpath",
        str(BUILD_DIR),
    ]
    for module in HIDDEN_IMPORTS:
        args += ["--hidden-import", module]
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    # 汉化/音素化数据 + 包内迁移 SQL（PyInstaller 静态分析收不全）
    args += ["--collect-data", "dramaclip"]
    # worker 源码：从未被 import 或只取 __file__（子进程按路径执行），静态分析不会收集。
    # dramaclip 下每个 workers/ 目录整目录随包，落位 _internal/ 下同一相对路径——与
    # 适配器 __file__ 相对寻址吻合。此前只写死 tts/workers：配乐 worker（music/workers）
    # 没随包，安装包里装完配乐运行环境、下完模型点生成仍然失败（2026-12-08 导出打包
    # 实锤；发版流水线用的也是这一份脚本）。
    for workers_dir in sorted((SERVICE_DIR / "dramaclip").rglob("workers")):
        if workers_dir.is_dir():
            rel = workers_dir.relative_to(SERVICE_DIR).as_posix()
            args += ["--add-data", f"{workers_dir};{rel}"]
    # 说话人聚类算法是 worker 的兄弟模块；包源码不可 import 时按同目录加载，
    # 必须作为数据显式复制，不能只依赖 PYZ。
    clustering_src = SERVICE_DIR / "dramaclip" / "engines" / "analysis" / "clustering.py"
    if clustering_src.is_file():
        args += ["--add-data", f"{clustering_src};dramaclip/engines/tts/workers"]
    # jieba 词典数据：热词挖掘在主进程用（misaki/kokoro/num2words 已随 E-2 移出主包）
    args += ["--collect-data", "jieba"]
    # rapidocr 包内数据（config.yaml / default_models.yaml / models/*.onnx）：OCR 引擎按
    # __file__ 相对寻址，静态分析只收得到 .py。缺了 OCR 字幕通道在冻结包里整体失效——
    # 分析静默降级成纯 ASR，字幕带拿不到（原片硬字幕擦不掉），dev/CI 从源码跑却一切
    # 正常（2026-12-08 导出打包的冒烟日志实锤：default_models.yaml 不存在）。
    args += ["--collect-data", "rapidocr"]
    # dashscope 含 resources/qwen.tiktoken 等包内数据；只靠静态扫描会漏数据文件，
    # 云端多模态 ASR 会在运行时缺资源。整包收集（约 9MB），并显式 hidden import。
    args += ["--collect-all", "dashscope"]
    # faster-whisper 包内资产（silero_vad_v6.onnx）：PyInstaller 静态分析不收包内
    # 数据文件——装测实锤（2026-11-17）：缺它全量用户 faster-whisper 自检
    # NO_SUCHFILE 必挂，还被 CUDA 归因壳包装成「算力不可用」。1MB 数据文件，
    # 缺了就是发布阻断级（dev/CI 从源码跑探不到，只有装测产物才暴露）。
    args += ["--collect-data", "faster_whisper"]
    if cuda:
        # CUDA 变体：运行库随包（用户只需 NVIDIA 驱动）；ctranslate2 自动启用 GPU
        for module in ("nvidia.cublas", "nvidia.cudnn"):
            args += ["--collect-all", module]
    return args


def _assert_runtime_base_packaged() -> int:
    """发布前置：基础运行资源必须由 prepare-runtime-base 准备好。

    这里只认 uv/Python/源码归档与 manifest，明确拒绝 torch/CUDA/XPU 混进基础包。
    """
    root = REPO_ROOT / "resources" / "runtime-base"
    required = [
        root / "uv.exe",
        root / "uv-LICENSE-MIT",
        root / "uv-LICENSE-APACHE",
        root / "manifest.json",
        root / "archives" / "indextts-src.zip",
        root / "archives" / "cosyvoice-src.zip",
        root / "archives" / "matcha.tar.gz",
        root / "archives" / "acestep-src.zip",
    ]
    python = list((root / "python").glob("*/python.exe")) or list((root / "python").glob("python.exe"))
    missing = [str(path.relative_to(REPO_ROOT)) for path in required if not path.is_file()]
    if not python:
        missing.append("resources/runtime-base/python/**/python.exe")
    forbidden = [name for name in ("torch", "CUDA", "cuda", "XPU", "xpu") if (root / name).exists()]
    if missing or forbidden:
        print(
            f"[build-service] 拒绝构建：基础运行资源不完整或含 GPU 变体 "
            f"（缺 {missing}，禁入 {forbidden}）——先运行 scripts/prepare-runtime-base.py",
            file=sys.stderr,
        )
        return 2
    print("[build-service] 基础运行资源断言通过：uv/Python/源码归档就位，GPU 变体未混入")
    return 0


def _require_dashscope() -> int:
    """构建前置：venv 必须装 dashscope，否则 PYZ 断言只能在产物里才发现缺包。"""
    try:
        from importlib.metadata import version

        import dashscope  # noqa: F401 - 只验证可导入，构建期不调用
    except Exception as exc:  # noqa: BLE001 - 缺依赖/装坏都要明确拒绝构建
        print(
            f"[build-service] 拒绝构建：当前 venv 无法导入 dashscope（{exc}）——"
            "先安装 service[ml] extra",
            file=sys.stderr,
        )
        return 2
    print(f"[build-service] dashscope {version('dashscope')} 已就位")
    return 0


def _pyz_toc() -> set[str]:
    """读取 exe 内嵌 PYZ 的模块表；读取失败按构建失败处理，不许静默放行。"""
    from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

    arch = CArchiveReader(str(EXE))
    pyz_names = [k for k, v in arch.toc.items() if v[-1] in ("z", "Z") or "pyz" in k.lower()]
    if not pyz_names:
        raise RuntimeError("CArchive 里找不到 PYZ 条目")
    data = arch.extract(pyz_names[0])
    with tempfile.TemporaryDirectory() as tmp:
        pyz = Path(tmp) / "PYZ.pyz"
        pyz.write_bytes(data)
        return set(ZlibArchiveReader(str(pyz)).toc)


def _assert_pyz_free_of_torch() -> int:
    """产物断言：PYZ TOC 不得含 torch 系模块（专项 C 的 ZlibArchiveReader 方法论）。

    PYZ 嵌在 exe 的 CArchive 里（'PYZ.pyz' 条目）而非裸文件——两段式提取后再读。
    """
    try:
        toc = _pyz_toc()
    except Exception as exc:  # noqa: BLE001 - 读取失败不许静默放行
        print(f"[build-service] PYZ 断言无法执行（{exc}），拒绝发布", file=sys.stderr)
        return 2
    hits = sorted(name for name in toc if name.split(".")[0] in _BANNED_PREFIXES)
    if hits:
        print(
            f"[build-service] 拒绝发布：PYZ 内发现 torch 系模块 {hits[:8]}"
            f"（共 {len(hits)} 个）——检查 EXCLUDES 是否被绕过",
            file=sys.stderr,
        )
        return 2
    print(f"[build-service] PYZ 断言通过：产物零 torch 系（TOC {len(toc)} 项）")
    return 0


def _assert_dashscope_packaged() -> int:
    """产物断言：云端 ASR 的 SDK 与多模态入口必须进 PYZ，缺了就是安装包事故。"""
    try:
        toc = _pyz_toc()
    except Exception as exc:  # noqa: BLE001 - 读取失败不许静默放行
        print(f"[build-service] dashscope 断言无法执行（{exc}），拒绝发布", file=sys.stderr)
        return 2
    required = ("dashscope", "dashscope.aigc.multimodal_conversation")
    missing = [name for name in required if name not in toc]
    if missing:
        print(
            f"[build-service] 拒绝发布：PYZ 缺少 dashscope 模块 {missing}——"
            "检查 hidden import / collect-all 是否生效",
            file=sys.stderr,
        )
        return 2
    # 包内资源（qwen.tiktoken）由 collect-all 落在 _internal；缺了多模态分词会在运行时崩。
    tokenizer = DIST_DIR / "_internal" / "dashscope" / "resources" / "qwen.tiktoken"
    if not tokenizer.is_file():
        print(
            f"[build-service] 拒绝发布：缺少 {tokenizer}——dashscope 包内资源未收集",
            file=sys.stderr,
        )
        return 2
    print("[build-service] dashscope 断言通过：SDK、多模态入口与分词资源均在包内")
    return 0


def _assert_worker_sources_packaged() -> int:
    """产物断言：按路径执行的 worker 源码必须随包，落位与 __file__ 相对寻址一致。

    worker 由独立运行时的解释器按文件路径执行，不走 import——少一个文件，装完运行
    环境、下完模型点生成/合成照样失败，而 dev/CI 从源码跑探不到（配乐 worker 漏随包，
    2026-12-08 导出打包实锤）。
    """
    missing = [
        worker.relative_to(SERVICE_DIR).as_posix()
        for worker in sorted((SERVICE_DIR / "dramaclip").rglob("workers/*.py"))
        if not (DIST_DIR / "_internal" / worker.relative_to(SERVICE_DIR)).is_file()
    ]
    if missing:
        print(
            f"[build-service] 拒绝发布：按路径执行的 worker 源码没随包 {missing}——"
            "检查 workers 目录的 add-data",
            file=sys.stderr,
        )
        return 2
    print("[build-service] worker 源码断言通过：workers 目录下的脚本全部随包")
    return 0


def _assert_rapidocr_packaged() -> int:
    """产物断言：OCR 引擎的包内数据必须在包里，缺了字幕 OCR 通道在冻结包里整体失效。"""
    base = DIST_DIR / "_internal" / "rapidocr"
    missing = [
        name for name in ("config.yaml", "default_models.yaml") if not (base / name).is_file()
    ]
    models = list((base / "models").glob("*.onnx"))
    if missing or not models:
        print(
            f"[build-service] 拒绝发布：rapidocr 包内数据未收集（缺 {missing}，"
            f"模型 {len(models)} 个）——字幕 OCR 通道会在安装包里静默失效，检查 collect-data",
            file=sys.stderr,
        )
        return 2
    print(f"[build-service] rapidocr 断言通过：配置与 {len(models)} 个模型文件均在包内")
    return 0


#: 三个发行包同名 import：装上两份时谁生效取决于安装顺序（后装的覆盖同名模块，
#: DLL 两套并存）。构建机历史上就混装过，产物算力随构建机状态漂移。
_ORT_DISTS = ("onnxruntime", "onnxruntime-gpu", "onnxruntime-directml")


def _assert_single_onnxruntime(*, cuda: bool) -> int:
    """构建 venv 里 onnxruntime 只允许一份，且 --cuda 包必须真带 CUDA 执行提供器。

    「谁生效看安装顺序」等于构建不可复现：同一个 commit 在不同构建机上打出的包，
    算力承诺可能不一样（这次是 GPU 那份赢，下次未必）。这条断言把状态钉成事实。
    """
    import importlib.metadata

    names = sorted(
        str(dist.metadata["Name"] or "")
        for dist in importlib.metadata.distributions()
        if str(dist.metadata["Name"] or "").lower() in _ORT_DISTS
    )
    if len(names) != 1:
        print(
            f"[build-service] 拒绝构建：构建 venv 里有 {len(names)} 份 onnxruntime {names}——"
            "同名 import 只能留一份（pip uninstall -y onnxruntime onnxruntime-gpu "
            "onnxruntime-directml 后只装目标变体）",
            file=sys.stderr,
        )
        return 2
    import onnxruntime as ort

    providers = list(ort.get_available_providers())
    print(
        f"[build-service] onnxruntime 变体唯一：{names[0]} {ort.__version__}，"
        f"providers={','.join(providers)}"
    )
    if cuda and "CUDAExecutionProvider" not in providers:
        print(
            f"[build-service] 拒绝构建：--cuda 包要求 CUDAExecutionProvider，"
            f"当前 {names[0]} 只提供 {providers}——这会打出一个「带 CUDA 运行库却是 CPU "
            "推理」的包",
            file=sys.stderr,
        )
        return 2
    return 0


def _assert_onnxruntime_in_payload() -> int:
    """产物里只能有一份 onnxruntime 目录，且 capi 在（DLL 才是真跑起来的那部分）。"""
    internal = DIST_DIR / "_internal"
    found = sorted(
        path.name for path in internal.glob("onnxruntime*") if path.is_dir()
    )
    if found != ["onnxruntime"]:
        print(
            f"[build-service] 拒绝发布：_internal 下 onnxruntime 目录应恰好一个，实得 {found}",
            file=sys.stderr,
        )
        return 2
    capi = internal / "onnxruntime" / "capi"
    if not capi.is_dir() or not list(capi.glob("*")):
        print(
            "[build-service] 拒绝发布：onnxruntime/capi 缺失或为空——OCR/人声分离会 "
            "import 成功但推理必挂",
            file=sys.stderr,
        )
        return 2
    return 0


def _lazy_import_roots() -> list[str]:
    """我方源码里按字符串交给 import_module 的第三方模块：静态分析看不见的懒加载根。"""
    roots: set[str] = set()
    for source in sorted((SERVICE_DIR / "dramaclip").rglob("*.py")):
        for name in _LAZY_IMPORT.findall(source.read_text(encoding="utf-8")):
            if not name.startswith(_LAZY_ROOT_SKIP):
                roots.add(name)
    return sorted(roots)


def _exercise_librosa_beat() -> None:
    """照我方调用形态真跑：曲库测 BPM、导出测床曲首拍（units=time）、拍点转秒。

    最后一项是 2026-12-09 补的：分析层的 `_estimate_bpm` 曾对着 `librosa.beat`
    调 `frames_to_time`（真库里只有顶层 `librosa.frames_to_time`），AttributeError
    被 except 吞掉，bpm 与 beats 恒为空。这条链路只有真库能验，桩永远验不出。
    """
    import importlib

    import numpy as np
    import soundfile as sf

    beat = importlib.import_module("librosa.beat")
    core = importlib.import_module("librosa.core")
    librosa = importlib.import_module("librosa")
    rate = 22050
    t = np.arange(rate * 4) / rate
    # 带鼓点的小样：底鼓每 0.5 秒一记，上面叠一个音调
    clicks = (0.6 * ((t * 2) % 1.0 < 0.03) + 0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "beat.wav"
        sf.write(str(wav), clicks, rate)
        loaded, sr = core.load(str(wav), mono=True)
        _tempo, frames = beat.beat_track(y=loaded, sr=sr)
        beat.beat_track(y=clicks, sr=rate, units="time")
        times = librosa.frames_to_time(np.asarray(frames), sr=sr)
        if np.asarray(times).size == 0:
            raise RuntimeError("拍点转秒返回空：分析层会静默失去 bpm 与 beats")


def _exercise_rapidocr() -> None:
    """OCR 引擎装载模型并对一张空白图跑一次推理。"""
    import numpy as np
    from rapidocr import RapidOCR

    RapidOCR()(np.zeros((64, 320, 3), dtype=np.uint8))


# 懒加载根 → 我方在运行时对它的调用形态；没登记的根只导入（总比不查强）
_RUNTIME_EXERCISES: dict[str, Callable[[], None]] = {
    "librosa.beat": _exercise_librosa_beat,
    "rapidocr": _exercise_rapidocr,
}


def _dump_runtime_closure(roots: list[str]) -> int:
    """子进程入口：把懒加载根逐个真导入、真调用一遍，报告这一刻解释器里的纯 Python 模块名。

    只导入不够：有的依赖要到调用时才被拉进来（librosa 的调用路径上才摸到 unittest），
    所以登记了调用形态的根要照我方的用法真跑一次。
    """
    import importlib
    import sysconfig

    failures = []
    for root in roots:
        try:
            importlib.import_module(root)
            exercise = _RUNTIME_EXERCISES.get(root)
            if exercise is not None:
                exercise()
        except Exception as exc:  # noqa: BLE001 - 导不动的根要点名，不让断言带着缺口通过
            failures.append(f"{root}（{type(exc).__name__}: {exc}）")
    if failures:
        print("懒加载根在构建 venv 里导不动：" + "、".join(failures), file=sys.stderr)
        return 2
    keys = ("stdlib", "platstdlib", "purelib", "platlib")
    # 库根目录不 resolve：uv 管的 Python 里「3.12」是指向「3.12.14」的目录联接，
    # 模块 origin 记的是联接路径——解析了反而对不上
    libraries = [Path(sysconfig.get_paths()[key]) for key in keys]
    names = set()
    for name, module in sys.modules.items():
        spec = getattr(module, "__spec__", None)
        origin = getattr(spec, "origin", None) if spec is not None else None
        if not isinstance(origin, str) or not origin.endswith(".py"):
            continue  # 内建 / 冻结进解释器的模块不占包
        if spec is not None and spec.name != name:
            continue  # 别名登记（requests.packages.urllib3 之类）：真名那一项已经算过
        if any(Path(origin).is_relative_to(lib) for lib in libraries):
            names.add(name)
    print(_CLOSURE_MARK + json.dumps(sorted(names)))
    return 0


def _zip_module_names(archive: Path) -> set[str]:
    """base_library.zip 里的模块名（引导期就要用的一批标准库不进 PYZ，单独成包）。"""
    if not archive.is_file():
        return set()
    with zipfile.ZipFile(archive) as zf:
        return {
            name.removesuffix(".pyc").removesuffix("/__init__").replace("/", ".")
            for name in zf.namelist()
            if name.endswith(".pyc")
        }


def _frozen_archive_names() -> set[str]:
    """exe 的 CArchive 里直接冻结的条目名（struct 与引导脚本在 PYZ 之外、也不落盘）。"""
    from PyInstaller.archive.readers import CArchiveReader

    return set(CArchiveReader(str(EXE)).toc)


def _product_module_names() -> set[str]:
    """产物里的模块名全集：PYZ + exe 内直接冻结的条目 + 引导期标准库包 + 按源文件随包的脚本。"""
    internal = DIST_DIR / "_internal"
    names = _pyz_toc() | _frozen_archive_names() | _zip_module_names(internal / "base_library.zip")
    for source in internal.rglob("*.py"):
        rel = source.relative_to(internal).with_suffix("")
        parts = rel.parts[:-1] if rel.parts[-1] == "__init__" else rel.parts
        if parts:
            names.add(".".join(parts))
    return names


def _missing_lazy_modules(closure: set[str], packaged: set[str]) -> list[str]:
    return sorted(name for name in closure if name not in packaged)


def _assert_lazy_imports_packaged() -> int:
    """产物断言：运行时才懒加载的依赖闭包必须整体在包里。

    PyInstaller 靠静态分析收集模块；我方按字符串 import_module 的那些库它看不见，
    那些库自己的依赖链里还有动态导入（librosa → scipy.sparse → numpy.testing →
    unittest）。办法是不猜：在构建 venv 里把懒加载根真导入一遍，拿「这一刻解释器里
    有什么」对着产物逐个核对。
    """
    roots = _lazy_import_roots()
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), _CLOSURE_FLAG, *roots],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    lines = [line for line in result.stdout.splitlines() if line.startswith(_CLOSURE_MARK)]
    if result.returncode != 0 or not lines:
        print(
            f"[build-service] 拒绝发布：懒加载根在构建 venv 里导不动（{result.stderr.strip()[-300:]}）",
            file=sys.stderr,
        )
        return 2
    closure = set(json.loads(lines[-1][len(_CLOSURE_MARK) :]))
    missing = _missing_lazy_modules(closure, _product_module_names())
    if missing:
        print(
            f"[build-service] 拒绝发布：运行时才懒加载的模块没进包 {missing[:10]}"
            f"（共 {len(missing)} 个）——检查 EXCLUDES / hidden import",
            file=sys.stderr,
        )
        return 2
    print(f"[build-service] 懒加载闭包断言通过：{len(roots)} 个懒加载根的 {len(closure)} 个模块均在包内")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
