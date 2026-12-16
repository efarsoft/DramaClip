"""独立 Python 拉取的多源回退（装测 10061 实锤的修复面）。

单镜像被拒/毒化即全链死、死本地代理连镜像都毒死——阶梯 = 镜像逐个换 +
末轮剥代理。只测阶梯编排本身（_run_uv 打桩，桩打 uv_sources 模块全局——
_create_venv 裸名调用解析在定义侧），不做真网络。
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from dramaclip.infra import net
from dramaclip.infra.model_manager import uv_sources


def test_without_proxy_strips_and_pins_noproxy() -> None:
    env = {
        "HTTP_PROXY": "http://127.0.0.1:7890",
        "https_proxy": "http://127.0.0.1:7890",
        "ALL_PROXY": "socks5://127.0.0.1:7890",
        "PATH": "kept",
        "UV_HTTP_TIMEOUT": "120",
    }
    clean = uv_sources._without_proxy(env)
    for key in uv_sources._PROXY_ENV_KEYS:
        assert key not in clean
    assert clean["NO_PROXY"] == "*" and clean["no_proxy"] == "*"
    assert clean["PATH"] == "kept", "非代理键原样保留"


def _fake_run_uv(monkeypatch: pytest.MonkeyPatch, fail_first: int) -> list[dict[str, Any]]:
    """记录每次调用的 (env_patch, strip_proxy)；前 fail_first 次抛 RuntimeError。"""
    calls: list[dict[str, Any]] = []

    def _fake(uv: Path, venv: Path, *args: str, **kwargs: Any) -> None:
        calls.append(
            {
                "args": args,
                "env_patch": kwargs.get("env_patch"),
                "strip_proxy": kwargs.get("strip_proxy"),
            }
        )
        if len(calls) <= fail_first:
            raise RuntimeError(f"uv venv 失败（exit 2）: 第 {len(calls)} 次失败")

    monkeypatch.setattr(uv_sources, "_run_uv", _fake)
    return calls


def test_create_venv_uses_bundled_python_without_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_run_uv(monkeypatch, fail_first=0)
    py = tmp_path / "python.exe"
    py.write_bytes(b"")
    uv_sources._create_venv(tmp_path / "uv.exe", tmp_path / "venv", python_exe=py)
    assert len(calls) == 1
    args = calls[0]["args"]
    assert "--no-python-downloads" in args
    assert str(py) in args
    assert calls[0]["env_patch"] == {"UV_PYTHON_DOWNLOADS": "never"}


def test_create_venv_falls_back_to_next_mirror(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_run_uv(monkeypatch, fail_first=1)
    uv_sources._create_venv(tmp_path / "uv.exe", tmp_path / "venv")
    assert len(calls) == 2, "首镜像失败应立即换下一来源"
    mirrors = [c["env_patch"]["UV_PYTHON_INSTALL_MIRROR"] for c in calls]
    assert mirrors[0] == uv_sources._PYTHON_MIRRORS[0]
    assert mirrors[1] == uv_sources._PYTHON_MIRRORS[1]
    assert all(c["strip_proxy"] is False for c in calls[:2]), "非末轮不动代理环境"


def test_create_venv_strips_proxy_on_final_attempt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_run_uv(monkeypatch, fail_first=len(uv_sources._PYTHON_MIRRORS) - 1)
    uv_sources._create_venv(tmp_path / "uv.exe", tmp_path / "venv")
    assert len(calls) == len(uv_sources._PYTHON_MIRRORS)
    assert calls[-1]["strip_proxy"] is True, (
        "末轮（GitHub 直连）必须剥代理：镜像源国内可达，死本地代理只会毒死连接"
    )
    assert calls[-1]["env_patch"]["UV_PYTHON_INSTALL_MIRROR"] == uv_sources._PYTHON_MIRRORS[-1]


def test_create_venv_all_sources_fail(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_run_uv(monkeypatch, fail_first=99)
    with pytest.raises(RuntimeError, match="全部来源失败"):
        uv_sources._create_venv(tmp_path / "uv.exe", tmp_path / "venv")
    assert len(calls) == len(uv_sources._PYTHON_MIRRORS), "阶梯必须走满"


# ---- 失败后由看门确认代理已死 → 剥代理重跑 ----


def _fake_subprocess(
    monkeypatch: pytest.MonkeyPatch, codes: list[int]
) -> list[dict[str, Any]]:
    """按顺序给出各次 uv 调用的退出码（用完沿用最后一个），并记下每次的环境。"""
    calls: list[dict[str, Any]] = []

    def fake(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"cmd": cmd, "env": kwargs["env"]})
        code = codes[min(len(calls) - 1, len(codes) - 1)]
        return subprocess.CompletedProcess(cmd, code, stdout="", stderr="网络失败")

    monkeypatch.setattr(uv_sources.subprocess, "run", fake)
    return calls


@pytest.fixture()
def _proxy_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """配一个没人应答的代理（回环 0 端口，连接当场被拒）；结束还原看门状态。"""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:0")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:0")
    net._reset()
    yield
    net._reset()


def test_run_uv_retries_without_proxy_when_proxy_is_dead(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, _proxy_env: None
) -> None:
    """pip 各批次不在换源阶梯里，死代理同样毒死它们：看门确认已死就剥代理重跑。"""
    calls = _fake_subprocess(monkeypatch, codes=[1, 0])
    uv_sources._run_uv(tmp_path / "uv.exe", tmp_path / "venv", "pip", "install", "torch")
    assert len(calls) == 2
    assert calls[0]["cmd"] == calls[1]["cmd"], "同一条命令，只换环境"
    assert calls[0]["env"]["HTTP_PROXY"] == "http://127.0.0.1:0"
    assert "HTTP_PROXY" not in calls[1]["env"]
    assert calls[1]["env"]["NO_PROXY"] == "*"


def test_run_uv_does_not_retry_when_proxy_is_alive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """代理活着说明失败另有原因（磁盘满、镜像缺包……）：原样报错，不重跑长安装批。"""
    calls = _fake_subprocess(monkeypatch, codes=[1])
    monkeypatch.setattr(uv_sources.net, "guard", lambda **kwargs: False)
    with pytest.raises(RuntimeError, match="网络失败"):
        uv_sources._run_uv(tmp_path / "uv.exe", tmp_path / "venv", "pip", "install", "torch")
    assert len(calls) == 1


def test_run_uv_round_already_without_proxy_is_not_retried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """换源阶梯的末轮本来就剥了代理：再失败就是真失败，不去问看门。"""
    calls = _fake_subprocess(monkeypatch, codes=[1])

    def never(**kwargs: Any) -> bool:
        raise AssertionError("已剥代理的一轮不该再走看门")

    monkeypatch.setattr(uv_sources.net, "guard", never)
    with pytest.raises(RuntimeError):
        uv_sources._run_uv(
            tmp_path / "uv.exe", tmp_path / "venv", "venv", "x", strip_proxy=True
        )
    assert len(calls) == 1


def test_run_uv_without_proxies_reports_failure_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """没配代理：看门判不了死，失败只报一次，报错里带输出与落盘位置。"""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(key, raising=False)
    calls = _fake_subprocess(monkeypatch, codes=[1])
    with pytest.raises(RuntimeError) as raised:
        uv_sources._run_uv(tmp_path / "uv.exe", tmp_path / "venv", "pip", "install", "torch")
    assert len(calls) == 1
    assert "网络失败" in str(raised.value)
    assert (tmp_path / "uv-last-error.log").exists()
