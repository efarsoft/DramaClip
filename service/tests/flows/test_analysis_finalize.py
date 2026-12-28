"""分析成功收尾编排：人物 → 自动命名 → 故事线的顺序、开关与故障隔离。"""

from __future__ import annotations

import threading
from types import SimpleNamespace

from dramaclip.flows import analysis_job


class _Progress:
    def set_progress(self, *args, **kwargs) -> None:
        pass


class _Notify:
    def progress(self, *args, **kwargs) -> None:
        pass

    def log(self, *args, **kwargs) -> None:
        pass


def _context(settings: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        job_store=_Progress(), notifier=_Notify(), settings=settings or {}
    )


def _patch_steps(monkeypatch, calls: list[str], *, settle_raises: bool = False) -> None:
    def _rebuild(context, project_id, **kwargs):
        calls.append("speaker")

    def _settle(context, project_id, *, run_ai):
        calls.append(f"naming:ai={run_ai}")
        if settle_raises:
            raise RuntimeError("命名炸了")
        return {"auto_adopted": 0, "pending": 0}

    def _generate(context, project_id, **kwargs):
        calls.append("storyline")

    def _narrative(context, project_id, **kwargs):
        calls.append("narrative")
        return {"state": "ready"}

    monkeypatch.setattr(
        "dramaclip.flows.speaker_identity_flow.rebuild", _rebuild
    )
    monkeypatch.setattr(
        "dramaclip.flows.character_resolve_flow.auto_settle", _settle
    )
    monkeypatch.setattr("dramaclip.flows.storyline_flow.generate", _generate)
    monkeypatch.setattr(
        "dramaclip.flows.overview_flow.generate_narrative", _narrative
    )


def test_finalize_runs_naming_before_storyline(monkeypatch) -> None:
    calls: list[str] = []
    _patch_steps(monkeypatch, calls)

    analysis_job._finalize_identity_and_storyline(
        _context(), "job", "proj", threading.Event()
    )

    assert calls == ["speaker", "naming:ai=True", "storyline", "narrative"]


def test_finalize_respects_naming_switches(monkeypatch) -> None:
    calls: list[str] = []
    _patch_steps(monkeypatch, calls)

    analysis_job._finalize_identity_and_storyline(
        _context({"analysis.auto_naming": "0"}), "job", "proj", threading.Event()
    )
    assert calls == ["speaker", "storyline", "narrative"], "关闭自动命名后不应调用 settle"

    calls.clear()
    analysis_job._finalize_identity_and_storyline(
        _context({"analysis.auto_character_ai": "0"}),
        "job",
        "proj",
        threading.Event(),
    )
    assert "naming:ai=False" in calls


def test_finalize_storyline_still_runs_when_naming_fails(monkeypatch) -> None:
    calls: list[str] = []
    _patch_steps(monkeypatch, calls, settle_raises=True)

    analysis_job._finalize_identity_and_storyline(
        _context(), "job", "proj", threading.Event()
    )

    assert calls == ["speaker", "naming:ai=True", "storyline", "narrative"]
    # 命名失败只告警，不阻断故事线与梗概收尾。


class _RecordingProgress:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def set_progress(self, *args, **kwargs) -> None:
        self.calls.append(args)


class _RecordingNotify:
    def __init__(self) -> None:
        self.logs: list[tuple] = []

    def progress(self, *args, **kwargs) -> None:
        pass

    def log(self, level: str, message: str, **kwargs) -> None:
        self.logs.append((level, message))


def test_ocr_draft_skipped_without_bars_or_when_cancelled(monkeypatch) -> None:
    def fail_generate(*_args, **_kwargs):
        raise AssertionError("不应生成草稿")

    monkeypatch.setattr("dramaclip.flows.storyline_flow.generate", fail_generate)
    monkeypatch.setattr(
        "dramaclip.flows.overview_flow.generate_narrative", fail_generate
    )

    analysis_job._generate_ocr_story_draft(
        _context(), "job", "proj", threading.Event(), {}
    )
    cancelled = threading.Event()
    cancelled.set()
    analysis_job._generate_ocr_story_draft(
        _context(), "job", "proj", cancelled, {"ep": [object()]}
    )


def test_ocr_draft_failure_is_warned_not_raised(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("LLM 不可用")

    monkeypatch.setattr("dramaclip.flows.storyline_flow.generate", boom)
    monkeypatch.setattr(
        "dramaclip.flows.overview_flow.generate_narrative",
        lambda *_args, **_kwargs: {"state": "unavailable"},
    )
    notify = _RecordingNotify()
    context = SimpleNamespace(
        job_store=_RecordingProgress(), notifier=notify, settings={}
    )

    analysis_job._generate_ocr_story_draft(
        context, "job", "proj", threading.Event(), {"ep": [object()]}
    )

    assert notify.logs[0][0] == "warn"
    assert "字幕故事线草稿未生成" in notify.logs[0][1]


def test_ocr_draft_generates_storyline_then_narrative(monkeypatch) -> None:
    calls: list[str] = []

    def _storyline(*_args, **_kwargs):
        calls.append("storyline")
        return {"state": "ready", "basis_episodes": [1]}

    def _narrative(*_args, **_kwargs):
        calls.append("narrative")
        return {"state": "ready"}

    monkeypatch.setattr("dramaclip.flows.storyline_flow.generate", _storyline)
    monkeypatch.setattr("dramaclip.flows.overview_flow.generate_narrative", _narrative)

    analysis_job._generate_ocr_story_draft(
        _context(), "job", "proj", threading.Event(), {"ep": [object()]}
    )

    assert calls == ["storyline", "narrative"]


def test_narrative_draft_failure_is_warned_not_raised(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("梗概服务不可用")

    monkeypatch.setattr("dramaclip.flows.overview_flow.generate_narrative", boom)
    notify = _RecordingNotify()
    context = SimpleNamespace(
        job_store=_RecordingProgress(), notifier=notify, settings={}
    )

    analysis_job._generate_narrative_draft(context, "job", "proj", stage="字幕")

    assert notify.logs[0][0] == "warn"
    assert "梗概草稿未生成" in notify.logs[0][1]
