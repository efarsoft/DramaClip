"""B10 六维文案评分（引擎层）：解析防御、加权总分、确定性排序、prompt 行为锚点。

评分模块只产出排序、建议和维度分；低分 L2 由 quality_gate 单独判定，不形成硬门禁。
LLM 替身形状学 test_titles / test_angles（按队列应答 chat_json，不真调）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines import llm_prompts
from dramaclip.engines.narration import variant_scoring
from dramaclip.engines.semantic.llm_client import LlmUnavailable
from tests.llm_stub import patch_client_for

_SETTINGS = {"llm.base_url": "https://x/v1", "llm.model": "m", "llm.api_key": "k"}

_FULL_DIMS = {
    "hook_power": 8,
    "rhythm": 7,
    "emotion_curve": 6,
    "conflict_clarity": 7,
    "cta_pull": 9,
    "visual_potential": 6,
}


def _row(plan_id: str, index: int = 1, mode: str = "full_narration") -> dict[str, Any]:
    return {
        "id": plan_id,
        "narration_mode": mode,
        "angle": f"角度{index}",
        "variant_index": index,
        "plan_data": {
            "mode": mode,
            "timeline": [{"episode_id": "ep1", "start": 0.0, "end": 3.0}],
            "narration_texts": [{"id": "n1", "text": f"方案{index}的解说文案，后面更狠"}],
        },
    }


class FakeClient:
    """按队列应答 chat_json；队列剩一条时重复应答（学 test_angles.FakeLlm）。"""

    def __init__(self, queue: list[Any]) -> None:
        self.queue = queue
        self.systems: list[str] = []
        self.users: list[str] = []
        self.calls = 0

    def chat_json(self, system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        self.calls += 1
        self.systems.append(system)
        self.users.append(user)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        if isinstance(item, Exception):
            raise item
        return item


def _score(
    monkeypatch: pytest.MonkeyPatch,
    queue: list[Any],
    rows: list[dict[str, Any]],
    **settings: str,
) -> tuple[dict[str, dict[str, Any]], FakeClient]:
    client = FakeClient(queue)
    patch_client_for(monkeypatch, variant_scoring, lambda *a, **k: client)
    out = variant_scoring.score_variants(rows, {**_SETTINGS, **settings})
    return out, client


def _payload(entries: list[tuple[int, dict[str, Any], str]]) -> dict[str, Any]:
    return {
        "scores": [
            {"index": index, "dims": dims, "suggestion": suggestion}
            for index, dims, suggestion in entries
        ]
    }


def _sent_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """批内按 plan id 的确定性哈希乱序送评（测试必须按同一顺序构造应答）。"""
    import hashlib

    return sorted(
        rows,
        key=lambda row: hashlib.sha256(str(row.get("id", "")).encode("utf-8")).hexdigest(),
    )


# ── prompt 形状（钉行为锚点，防退化成抽象形容词） ─────────────────────────────


def test_prompt_carries_behavior_anchors_for_every_dim(monkeypatch) -> None:
    _, client = _score(monkeypatch, [_payload([(1, _FULL_DIMS, "建议")])], [_row("p1")])
    system = client.systems[0]
    assert "行为锚点" in system, "评分 prompt 必须声明按行为锚点打分"
    for dim in variant_scoring.DIMENSIONS:
        assert dim in system, f"prompt 少了维度 {dim}"
    # 每维都要有 9/7/5/3/1 五档具体描述：数锚点档位标记的出现次数
    for mark in ("9=", "7=", "5=", "3=", "1="):
        assert system.count(mark) >= len(variant_scoring.DIMENSIONS), (
            f"锚点档位 {mark} 不足六维各一条——prompt 退化成抽象形容词了"
        )
    assert "suggestion" in system and "index" in system, "输出契约没写进 prompt"


def test_cta_anchor_mentions_share_worthiness() -> None:
    prompt = variant_scoring._SYSTEM_PROMPT
    assert "转发语" in prompt and "名场面共鸣" in prompt


def test_hook_anchor_requires_immersion_and_gap() -> None:
    """R5-2a：hook_power 判「代入点+预期差」；裸强刺激（当众打脸）移出满分锚点。

    判据依据与 A/B 证据见 docs/research/2026-12-09-r5-2a-hook-power.md；
    本测试只钉 prompt 形状：新锚点在场、旧满分锚点降档、5 档承接旧高分形态。
    """

    prompt = variant_scoring._SYSTEM_PROMPT
    assert "代入点" in prompt and "预期差" in prompt, "9 档必须判代入点与预期差"
    assert "当众打脸" not in prompt, "纯强刺激不再是满分锚点，降档进 5 分带"
    assert "只有冲突事件没有预期差" in prompt, "5 档必须显式承接旧高分的失败形态"


def test_format_variant_keeps_original_dialogue_in_timeline_order() -> None:
    """对白/对谈模式评的是成片：不能只把旁白桥送进模型而丢掉原声回合。"""
    row = {
        "id": "p1",
        "narration_mode": "dual_host_chat",
        "angle": "坑底求救",
        "plan_data": {
            "mode": "dual_host_chat",
            "timeline": [
                {
                    "episode_id": "ep1",
                    "start": 0.0,
                    "end": 2.0,
                    "audio": "ducked",
                    "narration_id": "n1",
                    "subtitle_text": "压底原声不应与旁白重复展示",
                },
                {
                    "episode_id": "ep1",
                    "start": 2.0,
                    "end": 5.0,
                    "audio": "original",
                    "subtitle_text": "坑底有人喊爸救我",
                },
            ],
            "narration_texts": [{"id": "n1", "text": "三百万和一条人命，他选了钱。"}],
        },
    }

    text = variant_scoring.format_variant(1, row)

    assert text.index("三百万和一条人命") < text.index("【原声】坑底有人喊爸救我")
    assert "压底原声不应与旁白重复展示" not in text
    assert "dual_host_chat" in text


def test_scoring_prompt_reads_short_drama_clip_as_timeline() -> None:
    prompt = variant_scoring._SYSTEM_PROMPT
    assert "【原声】" in prompt
    assert "短剧剪辑成片" in prompt
    assert "原声对白" in prompt


def test_six_dimensions_and_weights_frozen() -> None:
    assert variant_scoring.WEIGHTS == {
        "hook_power": 0.25,
        "rhythm": 0.12,
        "emotion_curve": 0.12,
        "conflict_clarity": 0.16,
        "cta_pull": 0.25,
        "visual_potential": 0.10,
    }, "先数据验证再决定是否独立成维——本批不动六维结构"


def test_prompt_registered_for_editing(monkeypatch) -> None:
    """与 titles/angles 同形：默认值在引擎模块，settings 可覆盖。"""
    assert "prompt.variant_scoring_system" in llm_prompts.SPEC_BY_KEY
    _, client = _score(
        monkeypatch,
        [_payload([(1, _FULL_DIMS, "建议")])],
        [_row("p1")],
        **{"prompt.variant_scoring_system": "只回 JSON。"},
    )
    assert client.systems[0] == "只回 JSON。"


# ── 一批多 variant：单次调用 ────────────────────────────────────────────────


def test_one_batch_is_scored_in_a_single_call(monkeypatch) -> None:
    rows = [_row(f"p{i}", i) for i in (1, 2, 3)]
    sent = _sent_order(rows)
    out, client = _score(
        monkeypatch,
        [_payload([(pos, _FULL_DIMS, f"建议{pos}") for pos in (1, 2, 3)])],
        rows,
    )
    assert client.calls == 1, f"一批 3 条应只发一次请求，实得 {client.calls} 次"
    assert set(out) == {"p1", "p2", "p3"}
    for pos, row in enumerate(sent, start=1):
        assert out[row["id"]]["suggestion"] == f"建议{pos}", "应答按序号映射回 plan_id"
        assert out[row["id"]]["dims"] == {k: float(v) for k, v in _FULL_DIMS.items()}
    user = client.users[0]
    for pos, row in enumerate(sent, start=1):
        assert f"[方案 {pos}]" in user and f"方案{row['variant_index']}的解说文案" in user


def test_unconfigured_llm_raises(monkeypatch) -> None:
    client = FakeClient([_payload([(1, _FULL_DIMS, "建议")])])
    patch_client_for(monkeypatch, variant_scoring, lambda *a, **k: client)
    with pytest.raises(LlmUnavailable, match="引擎"):
        variant_scoring.score_variants([_row("p1")], {})
    assert client.calls == 0, "未配置就该在发请求之前停下"


def test_empty_rows_never_call_the_llm(monkeypatch) -> None:
    out, client = _score(monkeypatch, [_payload([])], [])
    assert out == {} and client.calls == 0


# ── 解析防御：钳 1-10、坏维度丢弃、整条丢弃 ─────────────────────────────────


def test_dims_are_clamped_and_bad_dims_dropped(monkeypatch) -> None:
    dims = {
        "hook_power": 12,  # 越上界 → 钳到 10
        "rhythm": -3,  # 越下界 → 钳到 1
        "emotion_curve": "很好",  # 非数值 → 丢弃
        "bogus_dim": 9,  # 未知维度 → 丢弃
        "conflict_clarity": 7,
        "cta_pull": 8,
        "visual_potential": 6,
    }
    out, _ = _score(monkeypatch, [_payload([(1, dims, "建议")])], [_row("p1")])
    parsed = out["p1"]["dims"]
    assert parsed["hook_power"] == 10.0
    assert parsed["rhythm"] == 1.0
    assert "emotion_curve" not in parsed and "bogus_dim" not in parsed
    assert set(parsed) == {"hook_power", "rhythm", "conflict_clarity", "cta_pull",
                           "visual_potential"}
    # 缺维不假装满分：total 只按在场维度归一
    expected = variant_scoring.weighted_total(parsed)
    assert out["p1"]["total"] == expected


def test_variant_without_any_valid_dim_is_dropped(monkeypatch) -> None:
    rows = [_row("p1"), _row("p2", 2)]
    sent = _sent_order(rows)
    payload = [
        (pos, {"bogus": 5} if row["id"] == "p1" else _FULL_DIMS, "空话")
        for pos, row in enumerate(sent, start=1)
    ]
    out, _ = _score(monkeypatch, [_payload(payload)], rows)
    assert set(out) == {"p2"}, "一个合法维度都没有的条目是幻觉，不该落进结果"


def test_out_of_range_index_is_ignored(monkeypatch) -> None:
    out, _ = _score(
        monkeypatch,
        [_payload([(1, _FULL_DIMS, "建议"), (99, _FULL_DIMS, "越界")])],
        [_row("p1")],
    )
    assert set(out) == {"p1"}


def test_bad_shape_raises_value_error(monkeypatch) -> None:
    with pytest.raises(ValueError, match="scores"):
        _score(monkeypatch, [{"nope": 1}], [_row("p1")])


# ── 失败重试与留痕 ──────────────────────────────────────────────────────────


def test_bad_response_is_retried_then_accepted(monkeypatch) -> None:
    out, client = _score(
        monkeypatch,
        [{"nope": 1}, _payload([(1, _FULL_DIMS, "建议")])],
        [_row("p1")],
    )
    assert client.calls == 2
    assert "p1" in out


def test_llm_failure_leaves_a_trace_and_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """两次尝试全败：抛给调用方降级（api 层 catch），但往返必须留痕可复盘。"""
    client = FakeClient([LlmUnavailable("网关 502")])
    patch_client_for(monkeypatch, variant_scoring, lambda *a, **k: client)
    with pytest.raises(ValueError, match="文案评分"):
        variant_scoring.score_variants([_row("p1")], _SETTINGS, trace_dir=tmp_path)
    assert client.calls == variant_scoring._ATTEMPTS
    traces = list(tmp_path.glob("llm_variant_scoring_*.json"))
    assert len(traces) == 1, f"评分失败未留痕：{sorted(p.name for p in traces)}"
    blob = json.loads(traces[0].read_text(encoding="utf-8"))
    assert blob["engine"] == "variant_scoring"
    assert len(blob["attempts"]) == 2
    assert all("网关 502" in str(item.get("error")) for item in blob["attempts"])


# ── 纯函数：加权总分与排序 ──────────────────────────────────────────────────


def test_weighted_total_is_a_weighted_sum_on_the_same_scale() -> None:
    assert variant_scoring.weighted_total({k: 10.0 for k in variant_scoring.DIMENSIONS}) == 10.0
    assert variant_scoring.weighted_total({k: 1.0 for k in variant_scoring.DIMENSIONS}) == 1.0
    # hook 与 cta_pull 是转化质量线的两端，权重必须并列最高
    weights = variant_scoring.WEIGHTS
    top = max(weights.values())
    assert weights["hook_power"] == top and weights["cta_pull"] == top
    assert sum(weights.values()) == pytest.approx(1.0)
    # 单维拉动可读：hook 满分其余 1 分，total 应显著高于 1
    mixed = {k: 1.0 for k in variant_scoring.DIMENSIONS}
    mixed["hook_power"] = 10.0
    assert variant_scoring.weighted_total(mixed) > 2.0


def test_weighted_total_renormalizes_when_dims_missing() -> None:
    partial = {"hook_power": 10.0, "cta_pull": 10.0}
    assert variant_scoring.weighted_total(partial) == 10.0
    with pytest.raises(ValueError):
        variant_scoring.weighted_total({})


def test_rank_orders_by_total_desc_and_breaks_ties_by_variant_index() -> None:
    rows = [
        {"id": "b", "score_total": 7.0, "variant_index": 2},
        {"id": "a", "score_total": 7.0, "variant_index": 1},
        {"id": "c", "score_total": 9.5, "variant_index": 3},
        {"id": "d", "score_total": 3.0, "variant_index": 1},
    ]
    ranked = variant_scoring.rank_variants(rows)
    assert [row["id"] for row in ranked] == ["c", "a", "b", "d"]


def test_rank_without_scores_keeps_the_current_order_verbatim() -> None:
    """硬验收：全无分数时返回值与入参逐项同序同对象——现状的逐字节降级。"""
    rows = [
        {"id": "x", "score_total": None, "variant_index": 2},
        {"id": "y", "score_total": None, "variant_index": 1},
        {"id": "z", "score_total": None, "variant_index": 3},
    ]
    ranked = variant_scoring.rank_variants(rows)
    assert ranked == rows
    assert [id(row) for row in ranked] == [id(row) for row in rows]


def test_rank_puts_unscored_rows_after_scored_ones_in_original_order() -> None:
    rows = [
        {"id": "u1", "score_total": None, "variant_index": 1},
        {"id": "s1", "score_total": 5.0, "variant_index": 2},
        {"id": "u2", "score_total": None, "variant_index": 3},
        {"id": "s2", "score_total": 8.0, "variant_index": 4},
    ]
    ranked = variant_scoring.rank_variants(rows)
    assert [row["id"] for row in ranked] == ["s2", "s1", "u1", "u2"]


def test_batch_order_is_independent_of_input_order(monkeypatch) -> None:
    """同一批方案换个输入顺序，送评 prompt 与映射结果完全相同（消位置效应）。"""
    rows = [_row(f"p{i}", i) for i in (1, 2, 3)]
    payload = [_payload([(pos, _FULL_DIMS, f"建议{pos}") for pos in (1, 2, 3)])]
    out_a, client_a = _score(monkeypatch, payload, rows)
    out_b, client_b = _score(monkeypatch, payload, list(reversed(rows)))
    assert client_a.users[0] == client_b.users[0]
    assert out_a == out_b


def test_scoring_prompt_carries_high_praise_structure_card() -> None:
    """评分端对照卡：让裁判认得高赞结构（正面对照），而不只是防错锚点。"""
    prompt = variant_scoring._SYSTEM_PROMPT
    assert "好结构对照" in prompt
    for marker in ("动作开场", "一句一个动作", "透过程不透结果", "转折后跟事实", "半拍"):
        assert marker in prompt, f"对照卡缺要素：{marker}"
    assert "各维档位仍以上面锚点为准" in prompt, "对照卡不得凌驾行为锚点"


def test_scoring_prompt_structure_card_grows_with_research() -> None:
    """补充调研（投流爆量拆解）：五个新形态进对照卡（按开场/中段/收尾分组）。"""
    prompt = variant_scoring._SYSTEM_PROMPT
    assert "开场：" in prompt and "中段：" in prompt and "收尾：" in prompt, "对照卡要按结构分段"
    for marker in (
        "高光/结果前置",
        "憋屈拉满再翻转",
        "反差对撞",
        "对比复现递进",
        "抱一个具体问题",
    ):
        assert marker in prompt, f"对照卡缺新要素：{marker}"
    # 锚点优先声明仍在（对照卡只做识别辅助，不改档位）
    assert "各维档位仍以上面锚点为准" in prompt
