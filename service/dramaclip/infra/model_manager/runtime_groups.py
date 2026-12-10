"""本地运行时的「分析与 TTS 依赖组」：安装、跳过判据与结尾验收。

自 ``tts_runtime`` 拆出（该文件顶在棘轮台账上，只许降不许升）。这里收两件事：
装 funasr 组与 kokoro 组（含中文 g2p），以及装完之后逐组验一遍导入——跳过判据与
结尾验收必须同口径，否则会留下「装机成功、中文合不出来」的假绿。

为什么判据是 import 探针而不是标记文件：存量已装 venv 没有新依赖组，标记会说谎；
探针只在安装流程里跑（秒到十秒级），不进 status 这类高频端点。
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PYPI_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"

# 本地 ASR（funasr，E-2 并入）：pin 与 dev 主 venv 实装一致（1.4.16 实测）。
# fbank 后端用 kaldi-native-fbank（funasr 1.4 缺 fbank 实现时报 "torchaudio is
# not installed"——torchaudio 与 torch 强耦合难装，knf 是无 torch 依赖的独立
# C++ 实现，同 pyproject ml 组的既定取舍）。其余推理期依赖（librosa/soundfile/
# scipy/pyyaml/modelscope/jieba）已被双栈组覆盖，不重复 pin。
ANALYSIS_EXTRAS = [
    "funasr==1.4.16",
    "kaldi-native-fbank==1.22.3",
    "kaldiio==2.18.1",
    "jaconv==0.5.0",
    "opencc-python-reimplemented==0.1.7",
]
# 本地 TTS（kokoro，E-2 并入）：kokoro 包顶层 import torch+transformers，只能
# 在本 venv 执行。misaki 取 [zh] extra（中文 g2p：jieba+pypinyin+num2words，
# 解析器自取）；espeak-ng 不需要（zh 路径不走 espeak）。transformers 沿用双栈
# 组的 4.52.1 pin——kokoro 只用 AlbertConfig 稳定 API，兼容性由尾部自检把守。
KOKORO_EXTRAS = [
    "kokoro==0.9.4",
    "misaki[zh]==0.9.4",
]

#: 结尾验收要探的依赖组与它的人读名字。kokoro 必须带 misaki.zh：只验 kokoro 会让
#: 「装机成功」与「中文合得出来」之间留一道假绿（2026-12-10 实锤：ordered_set 缺失）。
GROUP_CHECKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("funasr",), "本地 ASR"),
    (("kokoro", "misaki.zh"), "本地 TTS（含中文 g2p）"),
)


def venv_imports_ok(py: Path, modules: tuple[str, ...]) -> bool:
    """venv 解释器内逐个 import 全过才真：依赖组的可重入跳过判据。"""
    probe = subprocess.run(  # noqa: S603 - 固定解释器固定参数
        [str(py), "-c", "; ".join(f"import {m}" for m in modules)],
        capture_output=True,
        timeout=120,
        creationflags=_NO_WINDOW,
        check=False,
    )
    return probe.returncode == 0


def install_groups(
    uv: Path,
    venv: Path,
    py: Path,
    *,
    run_uv: Callable[..., None],
    check_cancel: Callable[[], None],
    progress: Callable[[float, str], None],
) -> None:
    """外加分析与 kokoro 两个依赖组；已装（探针通过）就跳过，省一次全量下载。

    ``run_uv`` 由调用方注入：uv 的执行细节（镜像、代理回退、报错材料）留在
    ``uv_sources``，这里只关心「装哪一组、装没装过」。
    """
    if not venv_imports_ok(py, ("funasr",)):
        progress(60, "安装分析依赖组（funasr，本地 ASR）")
        run_uv(uv, venv, "pip", "install", *ANALYSIS_EXTRAS, "--index-url", _PYPI_MIRROR)
    check_cancel()
    # kokoro 组必须探到 misaki.zh：只探本体时，早先装过 kokoro（只有 misaki[en]）的
    # 存量 venv 恒判「已装」，中文 g2p 的 ordered-set/cn2an 永远补不进来。
    if not venv_imports_ok(py, ("kokoro", "misaki.zh")):
        progress(66, "安装 kokoro 依赖组（本地 TTS，含中文 g2p）")
        run_uv(uv, venv, "pip", "install", *KOKORO_EXTRAS, "--index-url", _PYPI_MIRROR)
    check_cancel()


def assert_groups_importable(py: Path) -> None:
    """结尾验收：与 install_groups 的跳过判据同口径，缺任何一组都不许报「安装成功」。"""
    for modules, label in GROUP_CHECKS:
        if not venv_imports_ok(py, modules):
            raise RuntimeError(f"自检失败：{' + '.join(modules)} 导入异常（{label}），可重试修复")


__all__ = [
    "ANALYSIS_EXTRAS",
    "GROUP_CHECKS",
    "KOKORO_EXTRAS",
    "assert_groups_importable",
    "install_groups",
    "venv_imports_ok",
]
