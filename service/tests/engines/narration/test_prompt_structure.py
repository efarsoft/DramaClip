"""生成侧提示词的结构守卫（2026-11-28 重排）。

钉住四件事，防止下一次改动静默退回旧形态：
① 硬/软分栏存在——写手知道哪些会被代码拦、哪些只扣分；
② 末尾有交稿自检——不是把规则摊完就结束；
③ 已裁决的互斥/越权措辞不再出现；
④ 规则注册表的重复句已拆开（问号配额与相邻收尾各归一条）。
"""

from __future__ import annotations

from dramaclip.engines.narration import angles, copywriter, flow_prompt, scriptwriter
from dramaclip.engines.narration.prompt_rules import RULE_TEXTS

_ADJUDICATED = ("如数家珍", "接下来呢", "先把约束放一边", "不占创意注意力")


def test_script_prompt_has_hard_soft_and_self_check() -> None:
    system = scriptwriter.system_prompt()
    assert "【结构硬约束" in system
    assert "【内容约束" in system
    assert "【评分看什么" in system
    assert "【交稿前自检】" in system


def test_copy_prompt_has_hard_soft_and_self_check() -> None:
    system = copywriter.system_prompt({}, "full_narration")
    assert "【硬约束（代码校验，违反即重写）】" in system
    assert "【软约束（评分扣分）】" in system
    assert "【交稿前自检】" in system


def test_flow_prompt_has_self_check() -> None:
    assert "【交稿前自检】" in flow_prompt.FLOW_SYSTEM


def test_angles_prompt_separates_parse_rules_from_quality() -> None:
    assert "【硬约束（解析器会校验）】" in angles._SYSTEM_PROMPT
    assert "【选题质量（决定这条片成不成立）】" in angles._SYSTEM_PROMPT


def test_adjudicated_wording_is_gone_from_generation_prompts() -> None:
    texts = (
        scriptwriter.system_prompt(),
        copywriter.system_prompt({}, "full_narration"),
        flow_prompt.FLOW_SYSTEM,
        angles._SYSTEM_PROMPT,
    )
    for token in _ADJUDICATED:
        assert not any(token in text for text in texts), token


def test_question_cap_and_ending_variety_are_not_duplicated() -> None:
    """同一句「相邻段禁止同款收尾」曾同时挂在两条规则上：配额归配额，收尾归收尾。"""
    assert "相邻段禁止同款收尾" not in RULE_TEXTS["question_ending_cap"]
    assert "相邻段禁止同款收尾" in RULE_TEXTS["no_same_ending_adjacent"]


