"""一剧三版：三种叙事任务，不绑时长。

产品的裁决是「时长让位故事」（2026-09-29）：这里只规定这条片要完成哪种叙事
任务、素材范围与结尾类型，不设 60 秒/3–5 分钟/合集之类的秒数档。长度由冲突弧
或故事本身决定，出片后只如实显示实际时长，不拿时长做通过/失败门槛。
"""

from __future__ import annotations

TASK_IDS: tuple[str, ...] = ("pull_new", "follow_next", "retain")

LABELS: dict[str, str] = {
    "pull_new": "拉新",
    "follow_next": "追更",
    "retain": "留存",
}

_TASK_BLOCKS: dict[str, str] = {
    "pull_new": (
        "只打一个最强冲突：开头先给结果或反差，结尾停在证据/未决话上；"
        "不铺世界观，不补完整前史。素材可以跨集，但只服务这一个冲突。"
    ),
    "follow_next": (
        "一条片只讲一个证据或一次身份升级：开头承接上一集留下的问题，"
        "结尾卡在下一集；不把整条因果一次讲完。"
    ),
    "retain": (
        "多集因果完整：谁、要什么、谁挡、为什么翻、最后落在哪件证据上；"
        "让没看过的人也能看懂。长度由故事决定，不设秒数门槛。"
    ),
}


def block(task: str) -> str:
    """把叙事任务渲染成一段 prompt；空串=零文案/试跑未指定，不注入任何约束。"""
    task = task.strip()
    if not task:
        return ""
    if task not in _TASK_BLOCKS:
        raise ValueError(f"未知叙事任务：{task!r}（只支持 {'/'.join(TASK_IDS)}）")
    return (
        f"\n\n【本片叙事任务·{LABELS[task]}】\n"
        f"{_TASK_BLOCKS[task]}\n"
        "只锁叙事任务、素材范围、结尾类型，不锁秒数；长度由冲突弧/故事决定。"
    )
