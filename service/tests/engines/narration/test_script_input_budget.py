"""跨集剧本输入：预算内必须让每一集都有代表，不得按集号头部截断。"""

from __future__ import annotations

import re

from dramaclip.engines.narration import scriptwriter


def _ep(number: int, segs: int) -> dict:
    return {
        "number": number,
        "episode_id": f"e{number}",
        "duration": 160.0,
        "segments": [
            {"start": float(i), "end": float(i) + 1, "text": f"集{number}台词{i}"}
            for i in range(segs)
        ],
    }


def test_all_episodes_are_represented() -> None:
    """80 集 × 60 段 = 4800 行，远超 500 预算：旧实现只喂进前 ~10 集。"""
    inputs = [_ep(n, 60) for n in range(1, 81)]
    prompt = scriptwriter.format_transcript_episodes(inputs)
    for number in (1, 20, 40, 60, 80):
        assert f"【第{number}集】" in prompt, f"第{number}集被静默整集丢弃"
        assert f"集{number}台词" in prompt


def test_truncation_is_reported() -> None:
    prompt = scriptwriter.format_transcript_episodes([_ep(n, 60) for n in range(1, 81)])
    assert "摘录" in prompt, "未向模型说明看到的是配额摘录而非全量逐字"


def test_no_empty_episode_header() -> None:
    """一集若最终一行都没进，就不得留下孤立的集标题。"""
    prompt = scriptwriter.format_transcript_episodes([_ep(n, 60) for n in range(1, 81)])
    headers = re.findall(r"【第(\d+)集】\n([^\n]*)", prompt)
    assert headers, "未匹配到任何集块——标题格式与预期不符"
    for number, following in headers:
        assert following.strip(), f"第{number}集标题后为空"


def test_episode_tail_is_sampled_not_skipped() -> None:
    """单集内必须取到尾部——短剧高潮常在集尾，只取开头等于丢掉钩子。"""
    prompt = scriptwriter.format_transcript_episodes([_ep(1, 60), _ep(2, 60)])
    assert "集1台词59" in prompt


def test_small_project_uses_every_line() -> None:
    """集数少时不应无谓丢行：3 集 × 20 段 = 60 行，远在预算内。"""
    prompt = scriptwriter.format_transcript_episodes([_ep(n, 20) for n in (1, 2, 3)])
    assert prompt.count("台词19") == 3


def test_each_episode_states_its_time_bounds() -> None:
    """实测：模型见不到集长就编越界时间戳（单次 20 段里 16 段越过集尾），
    清洗层再把这些段整段吃掉。每集标题下必须交代可用时间上界。
    """
    prompt = scriptwriter.format_transcript_episodes([_ep(1, 20)])
    assert "本集台词截至 00:20" in prompt, "未告知模型该集台词的可用上界"
    assert "全长 02:40" in prompt, "未告知模型该集真实时长"


def test_unknown_duration_does_not_fabricate_a_length() -> None:
    """集长缺失时只能说台词截至，不能凭空报一个 00:00 的全长。"""
    ep = _ep(1, 5)
    ep.pop("duration")
    prompt = scriptwriter.format_transcript_episodes([ep])
    assert "本集台词截至 00:05" in prompt
    assert "全长" not in prompt


def test_speaker_label_rendered_when_present() -> None:
    """说话人分离开启时，台词行带聚类标签前缀——真名化是编剧 LLM 的活。"""
    ep = _ep(1, 2)
    ep["segments"][0]["speaker"] = "角色A"
    prompt = scriptwriter.format_transcript_episodes([ep])
    assert "[角色A] 集1台词0" in prompt
    assert "集1台词1" in prompt
    assert "[角色A] 集1台词1" not in prompt, "没标签的行不编造归属"


def test_speaker_absent_keeps_bare_lines() -> None:
    """分离未开启（或字段为空）：转写行保持原样，不出空括号。"""
    ep = _ep(1, 2)
    ep["segments"][0]["speaker"] = None
    prompt = scriptwriter.format_transcript_episodes([ep])
    assert "00:00-00:01 集1台词0" in prompt
    assert "[]" not in prompt and "[None]" not in prompt


def test_episode_cast_terms_rendered_under_the_header() -> None:
    """本集怎么喊人：进集标题下那一行，明说「只给叫法，谁是谁按台词判断」。"""
    ep = _ep(1, 2)
    ep["cast"] = ["大哥", "石头"]
    prompt = scriptwriter.format_transcript_episodes([ep])
    assert "本集怎么喊人：大哥、石头" in prompt
    assert "谁是谁按台词判断" in prompt
    # 没有叫法证据的集不占行
    bare = scriptwriter.format_transcript_episodes([_ep(2, 2)])
    assert "本集怎么喊人" not in bare



def test_opening_episodes_are_full_when_budget_allows() -> None:
    """开头几集整集全量：人物关系、起因和第一个反转都埋在这里，抽样会让模型猜着写。"""
    prompt = scriptwriter.format_transcript_episodes([_ep(n, 40) for n in range(1, 31)])
    for number in (1, 2, 3):
        for index in (0, 17, 39):
            assert f" 集{number}台词{index}\n" in prompt, f"第{number}集未整集全量"
    assert " 集4台词17\n" not in prompt, "第 4 集起应回到分摊预算的摘录"
    assert " 集4台词0\n" in prompt and " 集4台词39\n" in prompt
    assert "开头 3 集为整集全量逐字" in prompt


def test_opening_full_never_eats_other_episodes_floor() -> None:
    """开头集全量不得挤掉其余集的保底线：每集仍要露面。"""
    inputs = [_ep(n, 120) for n in range(1, 21)]
    prompt = scriptwriter.format_transcript_episodes(inputs)
    for number in range(1, 21):
        assert f"【第{number}集】" in prompt, f"第{number}集被开头全量挤掉了"
    lines = [line for line in prompt.splitlines() if " 集" in line and "台词" in line]
    assert len(lines) <= scriptwriter._TOTAL_LINE_CAP


def test_total_cap_can_be_lowered_in_compact_mode() -> None:
    """紧凑模式传更小的总量/每集上限时，开头全量同样跟着预算收缩。"""
    prompt = scriptwriter.format_transcript_episodes(
        [_ep(n, 40) for n in range(1, 31)],
        total_cap=160,
        episode_cap=24,
        min_lines_per_episode=1,
    )
    lines = [line for line in prompt.splitlines() if re.search(r" 集\d+台词\d+$", line)]
    assert len(lines) <= 160, f"紧凑预算下总行数越界：{len(lines)}"
    ep1 = [line for line in lines if " 集1台词" in line]
    assert len(ep1) == 24, "超长集的开头全量仍受每集上限约束"
    assert "摘录" in prompt
