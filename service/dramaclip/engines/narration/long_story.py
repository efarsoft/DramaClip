"""长剧情的窗口选择（纯规则层）：哪几集连着放。

选窗口与选场分两层：这里只回答「哪几集」——集号 → (冲突峰, 可编排) → 互不重叠的
连续集窗口；`modes_p3.build_long_story` 回答「每集怎么排」——跨集戏弧 + 每集连续
因果链（集首钩子/承接 → 冲突段 → 必要因果过场 → 集尾悬念）。

窗口宽度可配 2–5 集（默认 3）：先按配置宽度找，凑不满时逐级降到 2 集——连续可用
集只有 2 集也要出得了方案；连 2 集都没有才算不够，由调用方给明确提示，不硬凑一集。
集数是成本参数，不是质量/失败判据。
"""

from __future__ import annotations

#: 窗口宽度的可配范围与默认值（连放几集）。
WINDOW_MIN = 2
WINDOW_MAX = 5
WINDOW_DEFAULT = 3
#: settings 覆盖窗口宽度的键；非法值回落默认，越界夹回 2–5。
WINDOW_SETTING = "narration.cost.long_max_episodes"
#: 收官集悬念分对窗口排序的权重：悬念分 0~100，×0.5 最多加 50，约等于半集冲突峰。
SUSPENSE_WEIGHT = 0.5


def window_width(settings: dict[str, str] | None) -> int:
    """窗口宽度：读 settings 配置，夹到 2–5 集，缺省/非法回落 3 集。"""
    raw = str((settings or {}).get(WINDOW_SETTING) or "").strip()
    if not raw:
        return WINDOW_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        return WINDOW_DEFAULT
    return max(WINDOW_MIN, min(WINDOW_MAX, value))


def binge_windows(
    profile: dict[int, tuple[int, bool]],
    k: int,
    suspense: dict[int, float] | None = None,
    width: int = WINDOW_DEFAULT,
) -> list[list[int]]:
    """从「集号 → (冲突峰, 可编排)」里选出 K 个互不重叠的连续集窗口。

    纯函数（不碰 IO），窗口选择规则的全部分歧都在这里，测试直接打这个靶：

    - 在连续段内滑窗，窗口内每集都必须可编排（缺一集整窗弃用——连续性一断，
      「连着看」就没了立身之本）；
    - 先按配置宽度（夹到 2–5 集）滑，宽度逐级降到 2 集补齐剩余槽位——连续可用
      集只有 2 集时也要出得了方案，不返回空；
    - 同级窗口按冲突峰之和（+ 收官集悬念尾劲）降序贪心取，选中即剔除与它重叠
      的窗口；``suspense``（集号 → 0~100 悬念分，可选）给「停在钩子上」的窗口加权；
    - 输出按起始集号升序（播出顺序），不是得分顺序。
    """
    numbers = sorted(profile)
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])

    top_width = max(WINDOW_MIN, min(WINDOW_MAX, int(width)))
    limit = max(1, k)
    chosen: list[list[int]] = []
    used: set[int] = set()
    for size in range(top_width, WINDOW_MIN - 1, -1):
        if len(chosen) >= limit:
            break
        windows: list[tuple[int, list[int], float]] = []
        for run in runs:
            for i in range(len(run) - size + 1):
                span = run[i : i + size]
                if used & set(span) or not all(profile[n][1] for n in span):
                    continue
                score = float(sum(profile[n][0] for n in span))
                if suspense:
                    score += SUSPENSE_WEIGHT * float(suspense.get(span[-1], 0.0))
                windows.append((span[0], span, score))
        windows.sort(key=lambda item: (-item[2], item[0]))
        for _start, span, _score in windows:
            if len(chosen) >= limit:
                break
            if used & set(span):
                continue
            used |= set(span)
            chosen.append(span)
    chosen.sort(key=lambda span: span[0])
    return chosen
