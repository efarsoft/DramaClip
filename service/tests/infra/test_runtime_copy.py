"""运行环境缺失文案：三段式、版本号读自 pyvenv.cfg、入口指向常驻按钮。

2026-12-08 真机六条出片全红，报错原文是「需要隔离 Python 3.11 venv（引擎页「安装
运行环境」）」——版本号其实是对的（tts-venv 就是 3.11.16，IndexTTS 上游 `<3.12`），
但用户读到的是「我该去装个 3.11」，而真相是「装好的那份坏了」；更糟的是那个按钮
只在未安装时出现，装过就找不到。这里钉住三件事：说清是什么坏了、版本号不许背死、
下一步必须是界面上点得到的。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dramaclip.infra import runtime_copy


def _venv(root: Path, version_info: str | None) -> Path:
    """造一个只有 pyvenv.cfg 的 venv 目录，返回解释器路径。"""
    venv = root / "tts-venv"
    (venv / "Scripts").mkdir(parents=True)
    if version_info is not None:
        (venv / "pyvenv.cfg").write_text(
            "home = C:/python\n"
            "implementation = CPython\n"
            f"version_info = {version_info}\n"
            "include-system-site-packages = false\n",
            encoding="utf-8",
        )
    py = venv / "Scripts" / "python.exe"
    return py


def test_message_is_three_parts_and_points_at_a_real_button(tmp_path: Path) -> None:
    py = _venv(tmp_path, "3.11.16")
    text = runtime_copy.missing_runtime(
        "IndexTTS", detail=runtime_copy.missing_venv_detail(py), venv_python=py
    )

    assert text.startswith(runtime_copy.MISSING_RUNTIME_MARK)
    assert "IndexTTS" in text
    assert "隔离 Python 3.11.16" in text, "版本号是诊断细节，要写就写真的"
    assert "下一步" in text
    assert "修复运行环境" in text, "第三步必须是装过环境之后仍然点得到的那个按钮"
    assert "安装运行环境" not in text, "那个槽位装完就消失，不能再把人指过去"


def test_version_comes_from_the_venv_not_from_a_constant(tmp_path: Path) -> None:
    """环境换了解释器，文案跟着换——背死的版本号是下一次撒谎的种子。"""
    py = _venv(tmp_path, "3.12.7")
    text = runtime_copy.missing_runtime("Kokoro", venv_python=py)

    assert "3.12.7" in text
    assert "3.11" not in text


def test_unknown_version_is_omitted_instead_of_guessed(tmp_path: Path) -> None:
    """读不到 pyvenv.cfg 就整段省略，不许拿一个默认版本顶上。"""
    py = _venv(tmp_path, None)
    text = runtime_copy.missing_runtime("IndexTTS", venv_python=py)

    assert "隔离 Python" not in text
    assert "下一步" in text


def test_no_venv_python_means_no_version_segment_at_all() -> None:
    text = runtime_copy.missing_runtime("CosyVoice", detail="隔离环境的解释器不在")
    assert "隔离 Python" not in text
    assert "隔离环境的解释器不在" in text


@pytest.mark.parametrize(
    ("where", "expected_tab", "expected_alternative"),
    [
        (runtime_copy.WHERE_TTS, "引擎中心 · 运行环境", "Edge / audio.cpp 预置音色"),
        (runtime_copy.WHERE_ASR, "引擎中心 · 运行环境", "云端"),
    ],
)
def test_each_domain_points_to_unified_runtime_and_keeps_fallback(
    where: str, expected_tab: str, expected_alternative: str
) -> None:
    """修复入口统一到运行环境页；临时绕过建议仍按域区分。"""
    text = runtime_copy.missing_runtime("X", where=where)
    assert expected_tab in text
    assert expected_alternative in text


def test_venv_detail_carries_the_path_someone_must_go_look_at(tmp_path: Path) -> None:
    py = _venv(tmp_path, "3.11.16")
    detail = runtime_copy.missing_venv_detail(py)
    assert str(py) in detail
