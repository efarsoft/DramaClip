"""真名映射（v0.2.5 2.2）：RPC 读写（project.settings 单键）+ 原料装配应用。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.flows import narration as flows_narration
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "work",
        settings={},
        analysis_runtime=SimpleNamespace(transcriber=lambda: SimpleNamespace(name="fake")),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
        executor=None,
        notifier=Notifier(lambda _m: None),
    )


def _project_with_episode(memory_db: sqlite3.Connection, tmp_path: Path) -> str:
    project = projects_repo.create(memory_db, "剧", str(tmp_path))
    episodes_repo.replace_all(
        memory_db,
        str(project["id"]),
        [
            {
                "episode_number": 1,
                "source_path": str(tmp_path / "ep1.mp4"),
                "duration": 60.0,
            }
        ],
    )
    return str(project["id"])


def test_speaker_mapping_write_read_round_trip(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """写→落 project.settings 单键（JSON 串）；键值去空白；读回同形。"""
    project_id = _project_with_episode(memory_db, tmp_path)
    context = _context(memory_db, tmp_path)
    res = analysis_api.speaker_mapping(
        context,
        {"project_id": project_id, "mapping": {"角色A": "汪言", " 角色B ": " 娇娇 "}},
    )
    assert res["mapping"] == {"角色A": "汪言", "角色B": "娇娇"}
    raw = projects_repo.get_settings(memory_db, project_id)["speaker.mapping"]
    assert isinstance(raw, str) and "汪言" in raw, "settings 单键存 JSON 串"
    again = analysis_api.speaker_mapping(context, {"project_id": project_id})
    assert again["mapping"] == {"角色A": "汪言", "角色B": "娇娇"}


def test_speaker_mapping_validation(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    """非对象/超量 → -32207；空键或空值条目被丢弃（清空=删映射）。"""
    project_id = _project_with_episode(memory_db, tmp_path)
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.speaker_mapping(context, {"project_id": project_id, "mapping": ["坏"]})
    assert excinfo.value.code == -32207
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.speaker_mapping(
            context,
            {"project_id": project_id, "mapping": {f"角色{k}": f"名{k}" for k in range(1001)}},
        )
    assert excinfo.value.code == -32207
    res = analysis_api.speaker_mapping(
        context, {"project_id": project_id, "mapping": {"角色A": "   ", "角色B": "娇娇"}}
    )
    assert res["mapping"] == {"角色B": "娇娇"}, "空白真名=删除该映射条目"


def test_speaker_mapping_unknown_project(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    context = _context(memory_db, tmp_path)
    with pytest.raises(RpcDomainError) as excinfo:
        analysis_api.speaker_mapping(context, {"project_id": "ghost"})
    assert excinfo.value.code == -32101


def test_apply_speaker_mapping_maps_and_passes_through() -> None:
    """映射命中替换、未映射与无标签原样；空映射原列表直通（零改动语义）。"""
    segs = [
        AsrSegment(start=0.0, end=1.0, text="甲", speaker="角色A"),
        AsrSegment(start=1.0, end=2.0, text="乙"),
    ]
    out = flows_narration._apply_speaker_mapping(segs, {"角色A": "汪言"})
    assert out[0].speaker == "汪言"
    assert out[1].speaker is None
    assert flows_narration._apply_speaker_mapping(segs, {}) is segs, "空映射直通原列表"


def test_apply_speaker_mapping_prefers_episode_scoped_key() -> None:
    """带集号的键优先：同一个「角色A」在第 9 集和第 1 集可以是两个人。

    自动识别人物写的键带集号（`9|角色A`）；裸标签键只作老数据回落。
    """
    segs = [AsrSegment(start=0.0, end=1.0, text="甲", speaker="角色A")]
    mapping = {"角色A": "旧人工名", "9|角色A": "石头"}
    scoped = flows_narration._apply_speaker_mapping(segs, mapping, episode_number=9)
    assert scoped[0].speaker == "石头"
    # 第 1 集没有带集号的键 → 回落到裸标签（兼容老的人工映射）
    fallback = flows_narration._apply_speaker_mapping(segs, mapping, episode_number=1)
    assert fallback[0].speaker == "旧人工名"


def test_speaker_mapping_of_parses_settings_json() -> None:
    assert flows_narration._speaker_mapping_of(
        {"speaker.mapping": '{"角色A": "汪言"}'}
    ) == {"角色A": "汪言"}
    assert flows_narration._speaker_mapping_of({}) == {}
    assert flows_narration._speaker_mapping_of({"speaker.mapping": "not-json"}) == {}
    assert flows_narration._speaker_mapping_of({"speaker.mapping": "42"}) == {}


def test_collect_episode_inputs_applies_mapping(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """原料装配（编剧/选题链入口）吃映射：seg.speaker 落真名。"""
    project_id = _project_with_episode(memory_db, tmp_path)
    context = _context(memory_db, tmp_path)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments=json.dumps(
            [{"start": 1.0, "end": 3.0, "text": "台词", "speaker": "角色A"}]
        ),
        scene_data=None,
        audio_features=None,
    )
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    inputs = flows_narration._collect_episode_inputs(
        context, episodes, {"角色A": "汪言"}
    )
    assert inputs[0]["segments"][0]["speaker"] == "汪言"
    unmapped = flows_narration._collect_episode_inputs(context, episodes, None)
    assert unmapped[0]["segments"][0]["speaker"] == "角色A"


def test_collect_episode_inputs_applies_episode_scoped_mapping(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """带集号的键必须在剧本链路也生效——自动识别人物写的全是这种键。

    历史缺口：`collect_episode_inputs` 调 `apply_speaker_mapping` 时没传集号，
    带集号的键永远查不到，只有人工建的裸标签生效，人物识别结果进不了剧本。
    """
    project_id = _project_with_episode(memory_db, tmp_path)
    context = _context(memory_db, tmp_path)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments=json.dumps(
            [{"start": 1.0, "end": 3.0, "text": "大哥：洗头不？", "speaker": "角色A"}]
        ),
        scene_data=None,
        audio_features=None,
    )
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    number = int(episodes[0]["episode_number"])
    inputs = flows_narration._collect_episode_inputs(
        context, episodes, {f"{number}|角色A": "石头"}
    )
    assert inputs[0]["segments"][0]["speaker"] == "石头"


def test_collect_episode_inputs_carries_cast_terms(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """本集叫法随原料进剧本：模型没有合法称呼就只能自己编。"""
    project_id = _project_with_episode(memory_db, tmp_path)
    context = _context(memory_db, tmp_path)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments=json.dumps(
            [
                {"start": 1.0, "end": 2.0, "text": "大哥：洗头不？", "speaker": "角色A"},
                {"start": 2.0, "end": 3.0, "text": "大哥：进来坐嘛。", "speaker": "角色A"},
            ]
        ),
        scene_data=None,
        audio_features=None,
    )
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    inputs = flows_narration._collect_episode_inputs(context, episodes)
    assert inputs[0]["cast"][:1] == ["大哥"]


# ---- 键规则单点（P1-3）----


def test_speaker_key_is_episode_scoped() -> None:
    """键 = 集号|标签：同一个「角色A」在不同集必须是两个键。"""
    from dramaclip.engines.analysis.speaker_identity import speaker_key

    assert speaker_key(1, "角色A") == "1|角色A"
    assert speaker_key(9, "角色A") != speaker_key(1, "角色A")


def test_speaker_name_of_prefers_scoped_then_bare() -> None:
    """回退顺序：带集号键优先，其次人工裸标签键（0.2.5 前的老形式）。"""
    from dramaclip.engines.analysis.speaker_identity import speaker_name_of

    mapping = {"1|角色A": "石头", "9|角色A": "苏婉清", "角色B": "大哥"}
    assert speaker_name_of(mapping, 1, "角色A") == "石头"
    assert speaker_name_of(mapping, 9, "角色A") == "苏婉清"
    # 该集没建键 → 回落裸标签；裸键是跨集覆盖
    assert speaker_name_of(mapping, 2, "角色A") is None
    assert speaker_name_of(mapping, 2, "角色B") == "大哥"
    assert speaker_name_of({}, 1, "角色A") is None
    assert speaker_name_of(None, 1, "角色A") is None


def test_speaker_name_of_treats_blank_as_unknown() -> None:
    """空串/纯空白不是名字：把说话人设成空串会让下游分不清「不认识」与「没说话」。"""
    from dramaclip.engines.analysis.speaker_identity import speaker_name_of

    assert speaker_name_of({"1|角色A": "", "角色A": "石头"}, 1, "角色A") == "石头"
    assert speaker_name_of({"1|角色A": "   "}, 1, "角色A") is None


def test_speaker_mapping_of_applies_global_aliases() -> None:
    from dramaclip.flows.narration_inputs import speaker_mapping_of

    mapping = speaker_mapping_of(
        {
            "speaker.mapping": json.dumps({"1|S01": "顾总", "2|S02": "婉清"}),
            "character.aliases": json.dumps({"顾总": "顾晏辰", "婉清": "苏婉清"}),
        }
    )

    assert mapping == {"1|S01": "顾晏辰", "2|S02": "苏婉清"}


def test_no_hand_rolled_mapping_key_in_package() -> None:
    """包内不得再手拼映射键：五处各拼一遍正是这条规则漂移的成因（P1-3）。

    只认 `mapping.get(f"…` 这种直查写法——单点函数内部允许拼串，但查表不许绕开它。
    """
    import re

    root = Path(__file__).resolve().parents[2] / "dramaclip"
    pattern = re.compile(r'mapping\.get\(f"')
    offenders = [
        f"{path.relative_to(root).as_posix()}:{number}"
        for path in root.rglob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == [], "手拼映射键的查表点：" + "; ".join(offenders)
