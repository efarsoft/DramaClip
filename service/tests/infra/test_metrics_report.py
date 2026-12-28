"""离线指标聚合：命中率、阶段求和、失败桶、坏行容错与目录发现。"""

from __future__ import annotations

import datetime
import json

import pytest

from dramaclip.infra.metrics_report import (
    candidate_files,
    filter_window,
    format_text,
    load_rows,
    parse_time_arg,
    summarize,
)


def _row(event: str, ts: int = 0, **fields) -> dict:
    return {"ts": ts, "event": event, **fields}


def _mixed_rows() -> list[dict]:
    return [
        _row("job_started", 1, job_type="analysis", queue_ms=100),
        _row("job_finished", 2, job_type="analysis", status="ok", total_ms=5000),
        _row(
            "analysis_episode",
            3,
            resumed=True,
            stages={"转写": 12.0, "场景": 3.0},
        ),
        _row("analysis_mining", 4, episodes=4, cache_hits=1),
        _row("export_finished", 5, status="failed", tts_needed=True,
             error_category="tts"),
        # TTS：一新合成、一缓存、一工作目录复用；一条失败。
        _row("tts_segment", 10, engine="edge", source="new", wall_s=2.0,
             chars=10, inferred=True, normalized=False),
        _row("tts_segment", 11, engine="edge", source="cache", wall_s=0.01,
             chars=8, inferred=False, normalized=True),
        _row("tts_segment", 12, engine="edge", source="workdir", wall_s=0.0,
             chars=5, inferred=False, normalized=True),
        _row("tts_segment_failed", 13, requested="auto", engine="dashscope",
             chars=12, wall_s=3.0, error_kind="rate_limited", attempts=2,
             http_status=429, fail_rate_limited=1, fail_timeout=1),
        _row("tts_batch", 14, segments=3, wall_s=2.1, dropped=0, fit_rounds=1,
             fit_rewritten=1, fit_accepted=1, fit_rejected_same=0,
             fit_rejected_long=0, fit_resynth_fail=0,
             engines=[{"component": "tts", "requested": "auto",
                       "resolved": "edge", "actual": "edge", "fallback": False}]),
        # 渲染两条：编码阶段 10/20 秒，片段复用 8/10，其中一条发生段级回退。
        _row("render_encode", 20, passes=1, segments=5, reused=4,
             segment_fallback=1, uniform_retry=0, codec="h264",
             requested="auto", loudness_mode="normalize",
             loudness_gain_rejected=0, loudness_tp_retries=1,
             phase_prepare_s=1, phase_build_s=2, phase_encode_s=10,
             phase_concat_s=1, phase_finalize_s=3),
        _row("render_encode", 21, passes=1, segments=5, reused=4,
             segment_fallback=0, uniform_retry=0, codec="h264",
             requested="auto", loudness_mode="normalize",
             loudness_gain_rejected=1, loudness_tp_retries=0,
             phase_prepare_s=1, phase_build_s=2, phase_encode_s=20,
             phase_concat_s=1, phase_finalize_s=3),
        # ASR：墙钟 40s 处理 200s 音频；云端切片；一条失败。
        _row("asr_transcribe", 30, component="dashscope", wall_s=10.0,
             audio_s=100.0, segments=20, chars=120, vocals_separated=False,
             vocals_requested=True, vocals_outcome="separated",
             vocals_wall_s=4.0, cloud_chunks=2, cloud_empty_chunks=1,
             cloud_net_retries=0, cloud_wall_sum_s=9.0, cloud_wall_max_s=6.0),
        _row("asr_transcribe", 31, component="dashscope", wall_s=30.0,
             audio_s=100.0, segments=22, chars=130, vocals_separated=False,
             vocals_requested=False, vocals_outcome="disabled",
             vocals_wall_s=0.0, cloud_chunks=3, cloud_empty_chunks=0,
             cloud_net_retries=2, cloud_wall_sum_s=28.0, cloud_wall_max_s=20.0),
        _row("asr_transcribe_failed", 32, component="dashscope", wall_s=5.0,
             error_kind="timeout", http_status=None),
        # VL。
        _row("vision_batch", 40, engine_kind="cloud", frames_sampled=12,
             groups=4, descriptions=4, group_workers=3, sample_wall_s=2.0,
             request_wall_s=8.0, group_call_wall_s=7.0, group_call_max_s=3.0),
        _row("vision_batch_failed", 41, engine_kind="cloud", wall_s=4.0,
             error_kind="rate_limited", http_status=429),
        # LLM。
        _row("llm_refine", 50, outcome="applied", wall_s=6.0, segments=20,
             attempts=1, guard_repairs=0, error_class=""),
        _row("llm_refine", 51, outcome="failed", wall_s=2.0, segments=20,
             attempts=2, guard_repairs=1, error_class="LlmUnavailable"),
        _row("semantic_batch", 52, wall_s=9.0, llm_calls=2, prompt_tokens=100,
             completion_tokens=50, total_tokens=150, usage_estimated=False,
             conflicts=3, highlights=5, genre_present=True,
             conflict_error="", genre_error="rate_limited"),
        _row("character_resolve_ai", 60, status="ok", wall_s=7.0,
             episodes_scanned=2, llm_candidates=4, rule_candidates=1,
             merged_rows=5),
        _row("character_resolve_ai", 61, status="failed", wall_s=3.0,
             error_kind="http_5xx", http_status=500),
    ]


def test_legacy_sections_keep_shape() -> None:
    report = summarize(_mixed_rows())
    assert report["events"] == len(_mixed_rows())
    assert report["jobs"]["analysis"]["count"] == 1
    assert report["durations"]["analysis"]["p50_ms"] == 5000
    assert report["analysis"]["episodes"] == 1
    assert report["analysis"]["resume_rate"] == 1.0
    assert report["analysis"]["stage_p50_s"]["转写"] == 12.0
    assert report["mining"]["cache_hit_rate"] == 0.25
    assert report["export"]["failures"] == {"tts": 1}


def test_top_level_stage_p50_keeps_parent_and_children_separately() -> None:
    analysis = summarize([
        _row(
            "analysis_episode",
            1,
            duration_s=17.0,
            reused_stages=["画面理解", "场景检测"],
            stages={
                "转写/场景/音频": 12.0,
                "ASR转写": 9.0,
                "场景检测": 2.0,
                "语义层": 5.0,
            },
            top_level_stages={
                "转写/场景/音频": 12.0,
                "语义层": 5.0,
            },
        )
    ])["analysis"]

    assert analysis["stage_p50_s"]["ASR转写"] == 9.0
    assert analysis["top_level_stage_p50_s"] == {
        "转写/场景/音频": 12.0,
        "语义层": 5.0,
    }
    assert analysis["reused_stages"] == {"画面理解": 1, "场景检测": 1}


def test_legacy_top_level_stages_exclude_known_aggregate_parent() -> None:
    analysis = summarize([
        _row(
            "analysis_episode",
            1,
            stages={
                "转写/场景/音频": 12.0,
                "抽音频": 1.0,
                "ASR转写": 9.0,
                "场景检测": 2.0,
                "语义层": 5.0,
            },
        )
    ])["analysis"]

    assert "转写/场景/音频" not in analysis["top_level_stage_p50_s"]
    assert analysis["top_level_stage_p50_s"] == {
        "抽音频": 1.0,
        "ASR转写": 9.0,
        "场景检测": 2.0,
        "语义层": 5.0,
    }


def test_mining_wall_time_aggregates_extract_ratio() -> None:
    report = summarize([
        _row("analysis_mining", 1, episodes=4, cache_hits=1,
             wall_s=100.0, extract_wall_s=80.0),
        _row("analysis_mining", 2, episodes=2, cache_hits=2,
             wall_s=50.0, extract_wall_s=10.0),
    ])
    mining = report["mining"]
    assert mining["wall_s_sum"] == 150.0
    assert mining["extract_wall_s_sum"] == 90.0
    # 跨批次加权，而不是各批比率的平均。
    assert mining["extract_wall_ratio"] == 0.6


def test_mining_wall_time_missing_and_dirty_values_do_not_raise() -> None:
    mining = summarize([
        # 旧版本行没有计时字段。
        _row("analysis_mining", 1, episodes=1, cache_hits=0),
        # 脏值/负值不计入求和。
        _row("analysis_mining", 2, episodes=1, cache_hits=0,
             wall_s=-5, extract_wall_s="x"),
    ])["mining"]
    assert mining["wall_s_sum"] == 0.0
    assert mining["extract_wall_s_sum"] == 0.0
    assert mining["extract_wall_ratio"] is None


def test_tts_cache_and_failure_buckets() -> None:
    tts = summarize(_mixed_rows())["tts"]
    seg = tts["segments"]
    assert seg["count"] == 3
    assert seg["source"] == {"new": 1, "cache": 1, "workdir": 1}
    assert seg["new_rate"] == round(1 / 3, 3)
    assert seg["reuse_rate"] == round(2 / 3, 3)
    assert seg["chars"] == 23
    assert seg["wall_by_source_s"]["new"]["n"] == 1
    assert tts["batches"]["fit_rounds"] == 1
    assert tts["batches"]["engine_actual"] == {"edge": 1}
    fail = tts["failures"]
    assert fail["count"] == 1
    assert fail["error_kind"] == {"rate_limited": 1}
    assert fail["http_status"] == {"429": 1}
    assert fail["bucket_attempts"] == {
        "fail_rate_limited": 1,
        "fail_timeout": 1,
    }


def test_render_phases_and_rates() -> None:
    render = summarize(_mixed_rows())["render"]
    assert render["count"] == 2
    assert render["segments"] == 10
    assert render["reused"] == 8
    assert render["reuse_rate"] == 0.8
    assert render["segment_fallback"] == 1
    assert render["fallback_run_rate"] == 0.5
    assert render["uniform_retry"] == 0
    assert render["uniform_retry_rate"] == 0.0
    assert render["loudness_tp_retries"] == 1
    encode = render["phases_s"]["encode"]
    assert encode["sum"] == 30.0
    assert encode["p50"] == 10.0
    assert render["loudness_mode"] == {"normalize": 2}


def test_asr_rtf_cloud_and_failures() -> None:
    asr = summarize(_mixed_rows())["asr"]
    ok = asr["success"]
    assert ok["count"] == 2
    assert ok["audio_s"] == 200.0
    assert ok["rtf"] == 0.2
    assert ok["component"] == {"dashscope": 2}
    assert ok["vocals_outcome"] == {"separated": 1, "disabled": 1}
    assert ok["cloud"]["chunks"] == 5
    assert ok["cloud"]["empty_chunks"] == 1
    assert ok["cloud"]["net_retries"] == 2
    assert asr["failures"]["count"] == 1
    assert asr["failures"]["error_kind"] == {"timeout": 1}


def test_vision_llm_character_sections() -> None:
    report = summarize(_mixed_rows())
    vision = report["vision"]
    assert vision["success"]["groups"] == 4
    assert vision["success"]["request_wall_s"]["max"] == 8.0
    assert vision["failures"]["error_kind"] == {"rate_limited": 1}

    llm = report["llm"]
    assert llm["refine"]["outcome"] == {"applied": 1, "failed": 1}
    assert llm["refine"]["error_class"] == {"LlmUnavailable": 1}
    assert llm["semantic"]["total_tokens"] == 150
    assert llm["semantic"]["genre_error"] == {"rate_limited": 1}

    character = llm["character_resolve"]
    assert character["status"] == {"ok": 1, "failed": 1}
    assert character["error_kind"] == {"http_5xx": 1}


def test_time_span() -> None:
    time_info = summarize([
        _row("a", 1_000),
        _row("b", 61_000),
    ])["time"]
    assert time_info["first_ts"] == 1000
    assert time_info["last_ts"] == 61000
    assert time_info["span_s"] == 60.0


def test_empty_and_dirty_rows_do_not_raise() -> None:
    report = summarize([])
    assert report["events"] == 0
    assert report["time"] is None
    assert report["tts"]["segments"]["count"] == 0
    assert report["render"]["phases_s"] == {}
    assert report["asr"]["success"]["rtf"] is None
    # 缺字段/坏类型行。
    dirty = summarize([
        {"event": "tts_segment"},
        {"event": "render_encode", "segments": "x", "phase_encode_s": None},
        {"event": "asr_transcribe", "wall_s": -1},
    ])
    assert dirty["tts"]["segments"]["count"] == 1
    assert dirty["render"]["segments"] == 0
    text = format_text(dirty)
    assert "tts" in text and "render" in text


def test_load_rows_skips_bad_lines_and_sorts(tmp_path) -> None:
    path = tmp_path / "metrics.jsonl"
    path.write_text(
        "\n".join([
            json.dumps({"ts": 30, "event": "b"}),
            "not-json{",
            json.dumps({"ts": 10, "event": "a"}),
            "",
        ]),
        encoding="utf-8",
    )
    rows = load_rows([path])
    assert [r["event"] for r in rows] == ["a", "b"]


def test_candidate_files_accepts_logs_and_data_root(tmp_path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "metrics.jsonl").write_text("", encoding="utf-8")
    (logs / "metrics.20260101.jsonl").write_text("", encoding="utf-8")

    assert len(candidate_files(logs)) == 2
    assert len(candidate_files(tmp_path)) == 2
    assert candidate_files(tmp_path / "missing") == []
    single = logs / "metrics.jsonl"
    assert candidate_files(single) == [single]


def test_filter_window_inclusive_and_drops_untimestamped() -> None:
    rows = [
        _row("a", 1),
        _row("b", 2),
        _row("c", 3),
        {"event": "no_ts"},
    ]
    assert [r["event"] for r in filter_window(rows, since_ms=2, until_ms=3)] == [
        "b",
        "c",
    ]
    # 只给下界：上不封顶；无时间戳行仍剔除。
    assert [r["event"] for r in filter_window(rows, since_ms=2)] == ["b", "c"]
    # 不给边界时不做过滤（返回拷贝），保留无时间戳的旧行。
    assert len(filter_window(rows)) == 4


def test_episode_wall_duration_only_counts_success() -> None:
    analysis = summarize([
        _row("analysis_episode", 1, duration_s=100.0, stages={}),
        _row("analysis_episode", 2, duration_s=200.0, stages={}),
        # 失败事件的 duration 是“到失败为止”，不得计入成功单集耗时分布。
        _row("analysis_episode_failed", 3, duration_s=5.0, stages={}),
        # 缺 duration 的旧版本行不影响分布。
        _row("analysis_episode", 4, stages={}),
    ])["analysis"]
    dist = analysis["episode_wall_s"]
    assert dist is not None
    assert dist["n"] == 2
    assert dist["avg"] == 150.0
    assert dist["max"] == 200.0


def test_parse_time_arg_accepts_common_forms() -> None:
    assert parse_time_arg("2026-12-26") == int(
        datetime.datetime(2026, 12, 26).timestamp() * 1000
    )
    assert parse_time_arg("2026-12-26 17:30") == int(
        datetime.datetime(2026, 12, 26, 17, 30).timestamp() * 1000
    )
    assert parse_time_arg("2026-12-26T17:30:05") == int(
        datetime.datetime(2026, 12, 26, 17, 30, 5).timestamp() * 1000
    )
    with pytest.raises(ValueError, match="无法解析"):
        parse_time_arg("上周")
