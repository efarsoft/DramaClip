"""自动识别人物：作业体（补质心 → 跨集对齐 → 自动起名）+ RPC 互斥。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.engines.analysis import pipeline
from dramaclip.flows import speaker_identity_flow as flow
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_clusters as clusters_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError


def _vec(*values: float) -> list[float]:
    array = np.asarray(values, dtype="float32")
    return (array / float(np.linalg.norm(array))).tolist()


class _FakeTranscriber:
    """按「集号|标签」给固定声纹：同一个人在不同集换成不同标签也能被认出来。"""

    def __init__(self, voices: dict[tuple[int, str], list[float]]) -> None:
        self.voices = voices
        self.calls: list[str] = []
        # 集 id → 集号（作业体按 episode_id 命名 wav，测试拿不到集号就从这儿查）
        self.numbers: dict[str, int] = {}

    def speaker_centroids(self, wav_path: Path, spans: list[tuple[float, float, str]]):
        number = self.numbers.get(wav_path.stem, 0)
        self.calls.append(str(wav_path))
        out = []
        for label in sorted({span[2] for span in spans}):
            centroid = self.voices.get((number, label), _vec(0.0, 0.0, 1.0))
            out.append(
                {
                    "label": label,
                    "centroid": centroid,
                    "seconds": 10.0,
                    "seg_count": 5,
                    "purity": 0.9,
                }
            )
        return out


def _context(
    memory_db: sqlite3.Connection, tmp_path: Path, transcriber: object
) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        settings={},
        analysis_runtime=SimpleNamespace(transcriber=lambda: transcriber),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
        executor=None,
        notifier=Notifier(lambda _m: None),
    )


def _project(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    lines: dict[int, list[tuple[str, str]]],
    transcriber: object | None = None,
) -> str:
    """建一个项目，lines = {集号: [(角色标签, 台词)]}，全部 done 且转写已入库。"""
    project = projects_repo.create(memory_db, "剧", str(tmp_path))
    project_id = str(project["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [
            {
                "episode_number": number,
                "source_path": str(tmp_path / f"{number}-ep.mp4"),
                "duration": 60.0,
            }
            for number in lines
        ],
    )
    by_number = {
        int(episode["episode_number"]): episode
        for episode in episodes_repo.list_by_project(memory_db, project_id)
    }
    if transcriber is not None:
        transcriber.numbers = {
            str(episode["id"]): number for number, episode in by_number.items()
        }
    for number, rows in lines.items():
        episode_id = str(by_number[number]["id"])
        episodes_repo.set_status(memory_db, episode_id, "done")
        analysis_repo.upsert(
            memory_db,
            episode_id,
            asr_segments=json.dumps(
                [
                    {"start": index * 2.0, "end": index * 2.0 + 1.5, "text": text, "speaker": label}
                    for index, (label, text) in enumerate(rows)
                ]
            ),
            scene_data=None,
            audio_features=None,
        )
    return project_id


def test_rebuild_writes_person_mapping_with_episode_keys(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """第1集角色A 与第9集角色B 是同一个演员：映射要合成一个名字，键带集号。"""
    monkeypatch.setattr(
        pipeline, "extract_audio", lambda video, wav, cancel=None: wav.write_bytes(b"")
    )
    stone = _vec(1.0, 0.0, 0.0)
    transcriber = _FakeTranscriber(
        {
            (1, "角色A"): stone,
            (1, "角色B"): _vec(0.0, 1.0, 0.0),
            (9, "角色B"): _vec(0.98, 0.05, 0.0),
        }
    )
    context = _context(memory_db, tmp_path, transcriber)
    project_id = _project(
        memory_db,
        tmp_path,
        {
            1: [("角色A", "我叫石头，你记着。"), ("角色B", "你是谁？")],
            9: [("角色B", "我石头，山东临沂人。"), ("角色A", "石头：你傻不傻？")],
        },
        transcriber,
    )

    result = flow.rebuild(context, project_id)

    assert transcriber.calls, "没有质心时必须重提声纹"
    mapping = json.loads(projects_repo.get_settings(memory_db, project_id)["speaker.mapping"])
    assert mapping["1|角色A"] == "石头"
    assert mapping["9|角色B"] == "石头", "两个人各自本集自报同名，键要分开按集写"
    assert "1|角色B" not in mapping, "本集没有取名证据：不写键，标签原样显示角色B"
    names = {person["name"]: person["episodes"] for person in result["persons"]}
    assert names["石头"] == [1, 9]
    assert len(clusters_repo.list_by_project(memory_db, project_id)) == 4
    assert result["characters"] == 2
    by_number = {
        int(episode["episode_number"]): str(episode["id"])
        for episode in episodes_repo.list_by_project(memory_db, project_id)
    }
    chars = json.loads(analysis_repo.get(memory_db, by_number[1])["characters"])
    by_label = {entry["label"]: entry for entry in chars}
    assert by_label["角色A"]["name"] == "石头"
    assert by_label["角色A"]["sample"] == "我叫石头，你记着。"
    assert by_label["角色B"]["name"] is None, "本集没有取名证据：人物表里名字就是 null"


def test_rebuild_skips_episodes_that_already_have_centroids(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        pipeline, "extract_audio", lambda video, wav, cancel=None: wav.write_bytes(b"")
    )
    transcriber = _FakeTranscriber({(1, "角色A"): _vec(1.0, 0.0, 0.0)})
    context = _context(memory_db, tmp_path, transcriber)
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "我叫石头。")]}, transcriber)

    flow.rebuild(context, project_id)
    first = len(transcriber.calls)
    assert first == 1
    again = flow.rebuild(context, project_id)
    assert len(transcriber.calls) == first, "已有质心的集不该重提"
    assert again["skipped"] == 1


def test_rebuild_keeps_manual_mapping_keys(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """人工建的裸标签键是人工覆盖：保留，且该标签不写自动键（否则带集号的会盖掉人名）。"""
    monkeypatch.setattr(
        pipeline, "extract_audio", lambda video, wav, cancel=None: wav.write_bytes(b"")
    )
    context = _context(memory_db, tmp_path, _FakeTranscriber({}))
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "随便说一句。")]})
    projects_repo.update_settings(
        memory_db,
        project_id,
        {"speaker.mapping": json.dumps({"角色A": "人工定的名字"}, ensure_ascii=False)},
    )

    flow.rebuild(context, project_id)

    mapping = json.loads(projects_repo.get_settings(memory_db, project_id)["speaker.mapping"])
    assert mapping == {"角色A": "人工定的名字"}


def test_rebuild_engine_without_speaker_centroids_degrades_silently(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """云端 ASR / 没挂 CAM++ 的引擎没有这个能力：不炸、不写假质心。"""
    context = _context(memory_db, tmp_path, SimpleNamespace())
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "你好。")]})
    result = flow.rebuild(context, project_id)
    assert result["failed"] == [1]
    assert clusters_repo.list_by_project(memory_db, project_id) == []


def test_rebuild_labels_only_engine_still_names_characters(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """MOSS 类引擎自带说话人标签但无声纹：人物表照常起名，只是不写质心。"""

    class _DiarizeOnly:
        supports_diarization = True

    context = _context(memory_db, tmp_path, _DiarizeOnly())
    project_id = _project(
        memory_db,
        tmp_path,
        {1: [("角色A", "我叫石头，你记着。"), ("角色B", "石头：走吧。")]},
    )

    result = flow.rebuild(context, project_id)

    assert result["failed"] == []
    assert result["label_only"] == 1
    assert clusters_repo.list_by_project(memory_db, project_id) == []
    mapping = json.loads(projects_repo.get_settings(memory_db, project_id)["speaker.mapping"])
    assert mapping["1|角色A"] == "石头"
    assert result["characters"] == 1


def test_rebuild_writes_characters_even_without_centroids(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """没有 CAM++ 也得有人物表：标签从转写来，名字等 mapping——宁可空名不空表。"""
    context = _context(memory_db, tmp_path, SimpleNamespace())
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "你好。"), ("角色B", "滚。")]})
    result = flow.rebuild(context, project_id)
    assert result["failed"] == [1]
    assert result["characters"] == 1
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    chars = json.loads(analysis_repo.get(memory_db, episode_id)["characters"])
    by_label = {entry["label"]: entry for entry in chars}
    assert set(by_label) == {"角色A", "角色B"}
    assert by_label["角色A"]["name"] is None
    assert by_label["角色A"]["segments"] == 1


def test_rebuild_characters_prefer_manual_bare_names(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """人工裸标签键的名字在人物表里生效——与 apply_speaker_mapping 同口径。"""
    context = _context(memory_db, tmp_path, _FakeTranscriber({}))
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "我叫石头。")]})
    projects_repo.update_settings(
        memory_db,
        project_id,
        {"speaker.mapping": json.dumps({"角色A": "人工定的名字"}, ensure_ascii=False)},
    )
    flow.rebuild(context, project_id)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    chars = json.loads(analysis_repo.get(memory_db, episode_id)["characters"])
    assert chars[0]["name"] == "人工定的名字"


def test_rebuild_rpc_refuses_while_analysis_runs(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path, _FakeTranscriber({}))
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "你好。")]})
    job_id = context.job_store.create("analysis", ref_id=project_id)
    context.job_store.mark_running(job_id)
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.rebuild_speakers(context, {"project_id": project_id})
    assert excinfo.value.code == -32205


def test_rebuild_rpc_requires_done_episodes(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    context = _context(memory_db, tmp_path, _FakeTranscriber({}))
    project = projects_repo.create(memory_db, "空剧", str(tmp_path))
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.rebuild_speakers(context, {"project_id": str(project["id"])})
    assert excinfo.value.code == -32203


def test_rebuild_rpc_submits_job(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    submitted: list[object] = []

    class _Executor:
        def submit(self, fn: object) -> None:
            submitted.append(fn)

    context = _context(memory_db, tmp_path, _FakeTranscriber({}))
    context.executor = _Executor()
    project_id = _project(memory_db, tmp_path, {1: [("角色A", "你好。")]})
    res = analysis_api.rebuild_speakers(context, {"project_id": project_id})
    assert res["job_id"]
    assert submitted, "作业必须投进执行池"
    job = context.job_store.get(res["job_id"])
    assert job is not None and job["type"] == "speakers"


def _adopt_suggestion(memory_db: sqlite3.Connection, project_id: str, label: str, name: str) -> str:
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    key = f"1|{label}"
    suggestions_repo.replace_pending(
        memory_db,
        project_id,
        [
            {
                "episode_id": episode_id,
                "episode_number": 1,
                "speaker_key": key,
                "label": label,
                "name": name,
                "confidence": "high",
                "score": 3,
                "self_reports": 0,
                "vocative_replies": 3,
                "evidence": [],
                "source": "rule",
            }
        ],
    )
    suggestions_repo.set_status(memory_db, project_id, [key], suggestions_repo.ADOPTED)
    return key


def test_rebuild_keeps_adopted_suggestion_keys(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """采纳建议写入的集号名不能在下一次声纹 rebuild 时被自报重算清掉。"""
    context = _context(memory_db, tmp_path, SimpleNamespace())
    project_id = _project(memory_db, tmp_path, {1: [("角色B", "你倒是说话啊。")]})
    key = _adopt_suggestion(memory_db, project_id, "角色B", "周大强")

    flow.rebuild(context, project_id)

    mapping = json.loads(projects_repo.get_settings(memory_db, project_id)["speaker.mapping"])
    assert mapping[key] == "周大强"


def test_rebuild_manual_bare_key_shadows_adopted_scoped_key(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """人工裸标签键仍是最高覆盖：同标签的已采纳集号键不写回，避免盖掉人工命名。"""
    context = _context(memory_db, tmp_path, SimpleNamespace())
    project_id = _project(memory_db, tmp_path, {1: [("角色B", "你倒是说话啊。")]})
    _adopt_suggestion(memory_db, project_id, "角色B", "周大强")
    projects_repo.update_settings(
        memory_db,
        project_id,
        {"speaker.mapping": json.dumps({"角色B": "人工定的名"}, ensure_ascii=False)},
    )

    flow.rebuild(context, project_id)

    mapping = json.loads(projects_repo.get_settings(memory_db, project_id)["speaker.mapping"])
    assert mapping == {"角色B": "人工定的名"}
