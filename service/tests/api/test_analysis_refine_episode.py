"""「精修本集」的前置门禁：资产没下齐时必须报「还没下载」而不是通用错误。

真机形态：业主点按钮之前 Nano 的 910MB 权重与 10MB 运行时通常都不在，
这里覆盖四条拒绝路径，保证前端能据此弹出下载确认。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import RpcDomainError


@pytest.fixture
def env(memory_db: Any, tmp_path: Any) -> SimpleNamespace:
    project = projects_repo.create(memory_db, "剧", str(tmp_path))
    pid = str(project["id"])
    episodes_repo.replace_all(
        memory_db,
        pid,
        [{"episode_number": 1, "source_path": str(tmp_path / "1.mp4"), "duration": 60.0}],
    )
    episode = episodes_repo.list_by_project(memory_db, pid)[0]
    analysis_repo.upsert(
        memory_db,
        str(episode["id"]),
        asr_segments=json.dumps(
            [{"start": 0.0, "end": 1.0, "text": "我叫石头"}], ensure_ascii=False
        ),
        scene_data=None,
        audio_features=None,
    )
    context = SimpleNamespace(
        conn=memory_db,
        settings={},
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        cancel_events={},
    )
    return SimpleNamespace(context=context, episode=episode, pid=pid, tmp_path=tmp_path)


def _call(env: SimpleNamespace, project_id: str = "") -> dict[str, Any]:
    return analysis_api.refine_episode(
        env.context,
        {"project_id": project_id or env.pid, "episode_id": str(env.episode["id"])},
    )


def test_unknown_project_is_rejected(env: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as exc:
        _call(env, project_id="nope")
    assert exc.value.code == -32101


def test_episode_without_record_is_rejected(env: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as exc:
        analysis_api.refine_episode(env.context, {"project_id": env.pid, "episode_id": "nope"})
    assert exc.value.code == -32101


def test_missing_model_asset_reports_not_ready(env: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as exc:
        _call(env)
    assert exc.value.code == -32208
    assert "下载" in exc.value.message


def test_missing_runtime_reports_not_ready(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dramaclip.infra.model_manager import registry

    monkeypatch.setattr(
        registry, "find", lambda _spec, _models_dir: env.tmp_path / "fake-model"
    )
    with pytest.raises(RpcDomainError) as exc:
        _call(env)
    assert exc.value.code == -32208
    assert "运行时" in exc.value.message
