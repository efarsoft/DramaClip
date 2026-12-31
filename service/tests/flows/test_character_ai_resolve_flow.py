"""character_resolve_flow.resolve_ai：打桩 LLM，不发网络。

覆盖：未配置/无对白/模型不可用的可行动错误、LLM 结果落库、幻觉键清洗、
与规则候选融合、已采纳裁决不被重跑覆盖、空模型结果不清空旧待确认。
"""

from __future__ import annotations

import json
import types
import urllib.error

import pytest

from dramaclip.engines.semantic import llm_client
from dramaclip.flows import character_resolve_flow
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo

NOW = 1_700_000_000_000


def _project(conn, project_id: str = "p1") -> None:
    conn.execute(
        "INSERT INTO projects (id, name, source_path, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'ready', ?, ?)",
        (project_id, "测试剧", f"/src/{project_id}", NOW, NOW),
    )


def _episode(conn, episode_id: str, number: int, segments: list[dict]) -> None:
    conn.execute(
        "INSERT INTO episodes (id, project_id, episode_number, source_path, status, created_at)"
        " VALUES (?, 'p1', ?, ?, 'done', ?)",
        (episode_id, number, f"/src/{number}.mp4", NOW),
    )
    conn.execute(
        "INSERT INTO episode_analysis (id, episode_id, asr_segments, analyzed_at)"
        " VALUES (?, ?, ?, ?)",
        (f"a-{episode_id}", episode_id, json.dumps(segments, ensure_ascii=False), NOW),
    )
    conn.commit()


def _ctx(conn, settings: dict | None = None):
    return types.SimpleNamespace(conn=conn, settings=settings or {})


def _family_lines() -> list[dict]:
    # 称谓为主、无硬自报：规则引擎大概率零产出，正是 LLM 要补的场景。
    return [
        {"speaker": "S01", "text": "妈，你怎么来了。", "start": 0.0, "end": 1.5},
        {"speaker": "S02", "text": "我来看看我儿子。", "start": 2.0, "end": 3.5},
        {"speaker": "S01", "text": "顾总还在等我。", "start": 4.0, "end": 5.5},
    ]


class _FakeClient:
    def __init__(self, raw):
        self.raw = raw
        self.prompts: list[tuple[str, str]] = []

    def chat_json(self, system: str, user: str):
        self.prompts.append((system, user))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


def _install_llm(monkeypatch, configured: bool = True, raw=None):
    client = _FakeClient(raw if raw is not None else {"characters": []})
    monkeypatch.setattr(llm_client, "is_configured", lambda settings: configured)
    monkeypatch.setattr(
        character_resolve_flow.llm_client, "is_configured", lambda settings: configured
    )
    monkeypatch.setattr(
        character_resolve_flow.llm_client,
        "client_for",
        lambda settings, site=None, **kw: client,
    )
    return client


def test_resolve_ai_persists_llm_suggestions_and_drops_hallucination(
    memory_db, monkeypatch
) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    raw = {
        "characters": [
            {"speaker_key": "1|S02", "name": "母亲", "confidence": "high",
             "reason": "被喊妈且自称母亲"},
            {"speaker_key": "9|S99", "name": "幻觉", "confidence": "high"},
        ]
    }
    client = _install_llm(monkeypatch, raw=raw)

    result = character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")

    assert result["episodes_scanned"] == 1
    assert result["llm_candidates"] == 1
    assert result["sources"]["llm"] == 1
    pending = result["suggestions"]
    assert len(pending) == 1
    item = pending[0]
    assert item["speaker_key"] == "1|S02"
    assert item["episode_id"] == "e1"
    assert item["name"] == "母亲"
    assert item["source"] == "llm"
    assert item["evidence"][0]["kind"] == "llm"
    # 对白确实送进了模型。
    assert "1|S02" in client.prompts[0][1]


def test_resolve_ai_remembers_global_aliases(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(
        monkeypatch,
        raw={
            "characters": [
                {
                    "speaker_key": "1|S02",
                    "name": "苏婉清",
                    "confidence": "high",
                    "aliases": ["妈", "婉清"],
                    "reason": "被喊妈且回应",
                }
            ]
        },
    )

    character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")

    settings = json.loads(
        memory_db.execute(
            "SELECT settings FROM projects WHERE id='p1'"
        ).fetchone()[0]
    )
    aliases = json.loads(settings["character.aliases"])
    assert aliases["妈"] == "苏婉清"
    assert aliases["婉清"] == "苏婉清"


def test_resolve_ai_not_configured_is_actionable(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(monkeypatch, configured=False)

    with pytest.raises(ValueError, match="模型中心"):
        character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")
    assert suggestions_repo.list_by_project(memory_db, "p1") == []


def test_resolve_ai_without_dialogue_raises(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _install_llm(monkeypatch, configured=True)

    with pytest.raises(ValueError, match="已转写"):
        character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")


def test_resolve_ai_model_unavailable_wraps_error(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(monkeypatch, raw=llm_client.LlmUnavailable("connection reset"))

    with pytest.raises(ValueError, match="暂不可用|请求失败"):
        character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")


def test_resolve_ai_empty_model_and_rules_keeps_existing_pending(
    memory_db, monkeypatch
) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    # 先放一条旧待确认建议。
    suggestions_repo.replace_pending(
        memory_db,
        "p1",
        [{
            "episode_id": "e1", "episode_number": 1, "speaker_key": "1|S09",
            "label": "S09", "name": "旧猜测", "confidence": "low", "score": 1,
            "self_reports": 0, "vocative_replies": 0, "evidence": [],
        }],
    )
    # 模型只返回幻觉键，规则对这组称谓也无产出。
    _install_llm(monkeypatch, raw={"characters": [
        {"speaker_key": "8|S01", "name": "幻觉", "confidence": "high"}
    ]})

    with pytest.raises(ValueError, match="没有给出可采纳"):
        character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")

    pending = suggestions_repo.list_by_project(
        memory_db, "p1", status=suggestions_repo.PENDING
    )
    assert [row["speaker_key"] for row in pending] == ["1|S09"]


def test_resolve_ai_rerun_keeps_adopted_name(memory_db, monkeypatch) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(monkeypatch, raw={"characters": [
        {"speaker_key": "1|S01", "name": "顾先生", "confidence": "high"}
    ]})

    first = character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")
    key = first["suggestions"][0]["speaker_key"]
    suggestions_repo.set_status(memory_db, "p1", [key], suggestions_repo.ADOPTED)

    # 第二次模型改了名；已采纳行不得被顶回 pending 或改名。
    _install_llm(monkeypatch, raw={"characters": [
        {"speaker_key": "1|S01", "name": "顾晏辰", "confidence": "high"}
    ]})
    second = character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")
    assert second["suggestions"] == []

    rows = suggestions_repo.list_by_project(memory_db, "p1")
    assert len(rows) == 1
    assert rows[0]["status"] == "adopted"
    assert rows[0]["name"] == "顾先生"


def test_resolve_ai_merges_rule_and_llm_by_key(memory_db, monkeypatch) -> None:
    _project(memory_db)
    # 呼语应答：规则可高置信得到 S02=子瑶。
    lines = []
    for turn in range(3):
        base = turn * 4.0
        lines.append({"speaker": "S01", "text": "子瑶，你听我解释。",
                      "start": base, "end": base + 1.5})
        lines.append({"speaker": "S02", "text": f"我不听{turn}",
                      "start": base + 2.0, "end": base + 3.5})
    _episode(memory_db, "e1", 1, lines)
    # LLM 给另一个无规则的标签补名；对 S02 给更高的全名但同 high 档，规则优先。
    _install_llm(monkeypatch, raw={"characters": [
        {"speaker_key": "1|S01", "name": "顾晏辰", "confidence": "medium"},
        {"speaker_key": "1|S02", "name": "顾子瑶", "confidence": "high"},
    ]})

    result = character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")
    by_key = {row["speaker_key"]: row for row in result["suggestions"]}

    assert by_key["1|S01"]["name"] == "顾晏辰"
    assert by_key["1|S01"]["source"] == "llm"
    assert by_key["1|S02"]["name"] == "子瑶"
    assert by_key["1|S02"]["source"] == "rule"


def _ai_events(data_dir) -> list[dict]:
    path = data_dir / "logs" / "metrics.jsonl"
    assert path.is_file()
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def test_resolve_ai_success_records_metric(
    memory_db, monkeypatch, tmp_path
) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(
        monkeypatch,
        raw={"characters": [
            {"speaker_key": "1|S02", "name": "母亲", "confidence": "high"}
        ]},
    )
    ctx = _ctx(memory_db)
    ctx.data_dir = tmp_path

    character_resolve_flow.resolve_ai(ctx, "p1")

    rows = [r for r in _ai_events(tmp_path) if r["event"] == "character_resolve_ai"]
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "ok"
    assert row["episodes_scanned"] == 1
    assert row["llm_candidates"] == 1
    assert row["wall_s"] >= 0
    # 人名/对白不得进指标。
    assert "母亲" not in (tmp_path / "logs" / "metrics.jsonl").read_text("utf-8")


def test_resolve_ai_http_failure_records_classified_metric(
    memory_db, monkeypatch, tmp_path
) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    http_err = urllib.error.HTTPError(
        "https://example.invalid/x", 429, "rate", {}, None
    )
    failure = llm_client.LlmUnavailable("重试耗尽")
    failure.__cause__ = http_err
    _install_llm(monkeypatch, raw=failure)
    ctx = _ctx(memory_db)
    ctx.data_dir = tmp_path

    with pytest.raises(ValueError, match="暂不可用|请求失败"):
        character_resolve_flow.resolve_ai(ctx, "p1")

    rows = [r for r in _ai_events(tmp_path) if r["event"] == "character_resolve_ai"]
    assert len(rows) == 1
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_kind"] == "rate_limited"
    assert rows[0]["http_status"] == 429


def test_resolve_ai_empty_candidates_records_empty_metric(
    memory_db, monkeypatch, tmp_path
) -> None:
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(
        monkeypatch,
        raw={"characters": [{"speaker_key": "9|S99", "name": "幻觉"}]},
    )
    ctx = _ctx(memory_db)
    ctx.data_dir = tmp_path

    with pytest.raises(ValueError, match="没有给出可采纳"):
        character_resolve_flow.resolve_ai(ctx, "p1")

    rows = [r for r in _ai_events(tmp_path) if r["event"] == "character_resolve_ai"]
    assert len(rows) == 1
    assert rows[0]["status"] == "empty"
    assert rows[0]["error_kind"] == "no_valid_candidates"


def test_resolve_ai_without_data_dir_still_works(memory_db, monkeypatch) -> None:
    # 既有调用方/测试 context 无 data_dir：埋点静默，不影响解析与报错。
    _project(memory_db)
    _episode(memory_db, "e1", 1, _family_lines())
    _install_llm(monkeypatch, raw=llm_client.LlmUnavailable("down"))

    with pytest.raises(ValueError):
        character_resolve_flow.resolve_ai(_ctx(memory_db), "p1")
