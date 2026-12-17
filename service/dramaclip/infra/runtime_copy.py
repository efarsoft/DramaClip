"""本地运行环境缺失的统一文案出口。

此前八个模块各写一句「需要隔离 Python 3.x venv（引擎页「安装运行环境」）」，三种坏法：

① **版本号背错了**——CosyVoice 那两句还是「Python 3.10 conda env」的旧口径，它早在
   E-2 就并进 tts-venv（3.11）了。用户照这句话去找 conda，永远修不好。
② **把「环境坏了」说成「你需要装个 3.11」**——用户读到的是「我要换解释器」，真相是
   「已经装好的那份不缺版本，是缺组件或坏了」。IndexTTS 的 3.11 是真约束（上游 `<3.12`，
   `tests/infra/test_worker_py311_syntax.py` 守着），但它是**安装期事实**，不是失败原因。
③ **指路指到不存在的按钮**——「安装运行环境」槽位只在未安装时出现；装过但坏掉时
   界面上没有这个按钮（2026-12-08 真机六条出片全红，报错让人去点一个不在的按钮）。

文案纪律（规格 H3 三段式）：发生什么 / 为什么 / 下一步，第三步必须在界面上做得到。
版本号不背：从 venv 自己的 pyvenv.cfg 读，环境换了解释器，文案自动跟上。
"""

from __future__ import annotations

import re
from pathlib import Path

#: 机器可识别的标记：桌面端据此在失败行挂「去修复」按钮，不靠人眼读中文。
#: 改这个值必须同步 ``desktop/src/features/jobs/jobFailure.ts`` 的 ``RUNTIME_MARK``
#: ——两边各有一条测试钉住它（Python 侧 test_runtime_copy.py，桌面侧 jobFailure.test.ts）。
MISSING_RUNTIME_MARK = "本地运行环境不可用"

#: 临时绕过建议按域区分；修复入口统一去「引擎中心 · 运行环境」。
WHERE_TTS = "配音"
WHERE_ASR = "语音识别"

_VERSION_LINE = re.compile(r"^version_info\s*=\s*(\S+)", re.MULTILINE)

#: 两个域的「先绕过」建议——修环境要几分钟，出片不该为此停住。
_FALLBACK_TTS = "或者先把配音引擎临时换成免安装的 Edge / audio.cpp 预置音色，把这一条出完再修"
_FALLBACK_ASR = "或者先把识别引擎切到云端，把这一部过完再修"


def venv_python_version(venv_dir: Path) -> str:
    """从 pyvenv.cfg 读隔离环境的解释器版本（零子进程，不 import、不探测）。

    读不到返回空串——调用方据此整段省略版本，绝不猜一个版本写进文案。status 与
    capabilities 是高频端点，这里只做一次文件读。
    """
    try:
        text = (venv_dir / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = _VERSION_LINE.search(text)
    return match.group(1) if match else ""


def missing_runtime(
    engine: str,
    *,
    where: str = WHERE_TTS,
    detail: str = "",
    fallback: str = "",
    venv_python: Path | None = None,
) -> str:
    """三段式：发生了什么（含引擎与隔离环境版本）/ 为什么 / 下一步（指到常驻入口）。

    ``venv_python`` 给了才写版本号：它是诊断细节，不是要求——写「需要 3.11」会让用户
    以为要去换解释器，写「隔离 Python 3.11.16」只是告诉他这一层是什么。
    """
    version = venv_python_version(venv_python.parent.parent) if venv_python else ""
    head = f"{MISSING_RUNTIME_MARK}（{engine}" + (f" · 隔离 Python {version}" if version else "")
    head += "）"
    why = detail or "隔离运行环境缺组件，或那份环境已经坏了"
    tip = fallback or (_FALLBACK_TTS if where == WHERE_TTS else _FALLBACK_ASR)
    step = (
        "下一步：到「引擎中心 · 运行环境」页点「修复运行环境」——按已有依赖重跑一遍，"
        f"已装的轮子不会重下；{tip}。"
    )
    return f"{head}：{why}。{step}"


def missing_venv_detail(venv_python: Path) -> str:
    """解释器不在时的原因句：给路径，因为这是要人去找的东西（不是推断出来的状态）。"""
    return f"隔离环境的解释器不在：{venv_python}"
