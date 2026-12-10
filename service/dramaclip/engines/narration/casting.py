"""取材层：把「哪几集的场景」变成编排器能直接吃的、带集身份的场景表。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration.line_scoring import score_line
from dramaclip.engines.semantic.models import ConflictScore

# episode_id → 该集的取材原料。全链只用**一种**集键（episode_id）：
# `TimelineSegment.episode_id`、`episode_paths`、`zones_cache`、`overlap.source_spans`
# 都是它，再引入"按集号索引"的第二种键只会让两侧各查一半。
MaterialByEpisode = dict[str, "EpisodeMaterial"]


class EpisodeScene(ConflictScore):
    """一个冲突场景 + 它的取材身份（集号用于叙事排序，集 id 用于盖进时间轴段）。
    """

    number: int
    episode_id: str


@dataclass(frozen=True)
class EpisodeMaterial:
    """一集的取材原料：集号（人读标签 + 叙事排序）与台词表（编剧的唯一事实来源）。

    `beats`（B9）是该集音频的拍点时刻（秒，升序），供编排层把任意切点吸附到
    节拍上（engines/narration/beat_align）。默认空元组：旧库分析记录没有拍点、
    或装配层拿不到 audio_features 时，编排行为与 B9 之前逐字节一致。

    `frames`（P2c·文画咬合）是该集画面轨逐帧实据（{t,shot,scene,people,action,mood}），
    供逐段填词按取材区间切片消费。默认空元组：未跑视觉轨的集、或装配层拿不到
    visual_track 时逐段行为与之前逐字节一致（分档语义，不报错）。
    """

    number: int
    asr: list[AsrSegment]
    beats: tuple[float, ...] = ()
    frames: tuple[dict[str, str], ...] = ()
    # 本集「剧里怎么喊人」（F4）：无意冒号前缀与台词里反复出现的称呼词，
    # 由分析层 hotwords.cast_terms 统计。**只给词，不给归属**——转写标签是声纹
    # 聚簇，同一标签能混进几个人的台词，按前缀指认说话人必错。默认空元组：
    # 旧库/装配层拿不到台词时行为与之前一致。
    cast: tuple[str, ...] = ()
    # 声学静音区间（秒，升序，互不重叠）：由分析层 speech_zones 的补集导出，
    # 供台词句边界吸附做「句界落在真实停顿上」的声学精修。默认空：旧库记录
    # 无 speech_zones 或装配层拿不到 audio_features 时行为与之前一致。
    silences: tuple[tuple[float, float], ...] = ()

    def frames_in(self, start: float, end: float) -> list[dict[str, str]]:
        """取材区间 [start, end] 内的画面轨帧（t 落在区间内，按时间升序）。"""
        return [
            frame
            for frame in self.frames
            if start - 1e-6 <= float(frame.get("t") or 0.0) <= end + 1e-6
        ]

    @property
    def label(self) -> str:
        """人读集名。进编剧 prompt：跨集时间轴上「画面区间 12.0-20.0s」不说是哪一集
        就等于没说，模型无从判断两个相邻槽位是不是同一条线。"""
        return f"第{self.number}集"


def scene_visual_score(
    material: MaterialByEpisode | None, scene: EpisodeScene
) -> float:
    """场景窗口内画面轨帧的平均 watch_score（1~10），无帧返回 5.0（中性）。

    VL prompt 的 watch_score = 视觉冲击力（动作幅度/情绪浓度/反差构图），
    与台词冲突分（ConflictScore.score）正交——开场选段用两者的乘积
    取最优，不再让「画面平淡但台词猛」的场景霸占黄金 3 秒。
    """
    if material is None:
        return 5.0
    entry = material.get(scene.episode_id)
    if entry is None or not entry.frames:
        return 5.0
    inside = [
        float(frame.get("watch_score") or 5)
        for frame in entry.frames
        if float(frame.get("t") or 0) >= scene.start - 1e-6
        and float(frame.get("t") or 0) <= scene.end + 1e-6
    ]
    return sum(inside) / len(inside) if inside else 5.0


def scene_paradox_ratio(
    material: MaterialByEpisode | None, scene: EpisodeScene
) -> float:
    """场景窗口内标为「视觉悖论」的帧占比（0~1）；无帧/无标记返回 0.0。

    VL 的 ``hook_strategy=视觉悖论`` = 画面元素与身份/常识强反差（盛装配狼狈、
    豪车配工装）。抖音/快手短剧推广的开场共识是「前两秒先给最强的视觉反差」，
    所以片头首帧在「冲突分 × 视觉冲击力」之外再乘这一项——它是加成不是主判据：
    冲突分与视觉分都低时，光有反差也抢不到首帧。

    无画面轨的集恒 0.0，首帧选择与之前逐字节一致（分档语义）。
    """
    if material is None:
        return 0.0
    entry = material.get(scene.episode_id)
    if entry is None or not entry.frames:
        return 0.0
    inside = [
        frame
        for frame in entry.frames
        if float(frame.get("t") or 0) >= scene.start - 1e-6
        and float(frame.get("t") or 0) <= scene.end + 1e-6
    ]
    if not inside:
        return 0.0
    hits = sum(
        1 for frame in inside if str(frame.get("hook_strategy") or "").strip() == "视觉悖论"
    )
    return hits / len(inside)


def has_dialogue(material: MaterialByEpisode | None, scene: EpisodeScene) -> bool:
    """场景窗口与该集任一台词段相交才算「有声可放」；缺原料不误杀（整份没有或缺该集）。

    原声窗的哑段过滤口径（raw_clip 先例，2026-10-27 审计后推广到全模式）：
    「原声台词」卖点里混进整段无声动作戏，比少一段更伤。
    """
    if material is None:
        return True
    entry = material.get(scene.episode_id)
    if entry is None:
        return True
    return any(
        seg.end > scene.start and seg.start < scene.end for seg in entry.asr
    )


def episode_order(scene: EpisodeScene) -> tuple[int, float, int]:
    """跨集叙事顺序：集号（播出序）→ 集内起点 → scene_index。
    """
    return (scene.number, scene.start, scene.scene_index)


def score_order(scene: EpisodeScene) -> tuple[int, int, float, int]:
    """冲突分降序 + 确定性次键（集号、集内起点、scene_index）。
    """
    return (-scene.score, scene.number, scene.start, scene.scene_index)


def free_windows(
    occupied: list[tuple[float, float]],
    duration: float,
    *,
    min_len: float = 2.0,
) -> list[tuple[float, float]]:
    """一集里没被原声占用的连续区间（旁白可以压的画面）。

    2026-12-08 业主裁决「不限制字数，依据实际音频的时长挑选画面」：文案说完由
    TTS 给长度，画面再按这个长度去挑。旧候选池只覆盖「原声窗之间的空隙」，等于
    把文案长度上限钉死在空隙大小上——空隙 2 秒就只能写 2 秒的话。一集 100 秒、
    原声只占 40 秒，剩下 60 秒画面本来就是可以用的，没有任何理由闲置。

    返回按起点升序、长度 ≥ min_len 的区间；`occupied` 允许乱序与重叠。
    """
    if duration <= 0:
        return []
    spans = sorted(
        (max(0.0, start), min(duration, end))
        for start, end in occupied
        if end > start
    )
    free: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in spans:
        if start - cursor >= min_len:
            free.append((round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if duration - cursor >= min_len:
        free.append((round(cursor, 3), round(duration, 3)))
    return free


def stamp(
    scenes_by_episode: list[tuple[int, str, list[ConflictScore]]],
) -> list[EpisodeScene]:
    """逐集盖章：把 (集号, 集 id, 该集场景表) 摊平成带集身份的场景表。
    """
    stamped: list[EpisodeScene] = []
    for number, episode_id, scenes in scenes_by_episode:
        for scene in scenes:
            payload: dict[str, Any] = scene.model_dump()
            payload["number"] = number
            payload["episode_id"] = episode_id
            stamped.append(EpisodeScene.model_validate(payload))
    return stamped


def dialogue_of(material: MaterialByEpisode, episode_id: str) -> list[AsrSegment]:
    """某一集的台词表。**缺键即抛**，绝不退回"这一集没有台词"。
    """
    try:
        return material[episode_id].asr
    except KeyError:
        raise ValueError(
            f"集 {episode_id} 的台词转写没有装配进来：跨集取材的槽位必须按集取台词，"
            "缺键不是「这一集没有台词」"
        ) from None


def beats_of(material: MaterialByEpisode | None, episode_id: str) -> tuple[float, ...]:
    """某一集的拍点表（B9 节拍吸附用）。

    与 `dialogue_of` 相反，**缺键/缺表返回空而不抛**：台词是编剧的硬输入（缺了
    写不出解说），拍点只是切点吸附的意图来源——material 没传、这一集没装配、
    旧库分析记录没有 beats，都降级为「不吸附」，计划与 B9 之前一致。
    """
    if material is None:
        return ()
    entry = material.get(episode_id)
    return tuple(entry.beats) if entry is not None else ()


def label_of(material: MaterialByEpisode, episode_id: str) -> str:
    """某一集的人读集名（进编剧 prompt）。缺键即抛，与 `dialogue_of` 同一口径。"""
    try:
        return material[episode_id].label
    except KeyError:
        raise ValueError(f"集 {episode_id} 没有装配进取材原料表，无从给出集名") from None


# ---- A3 段长跟随台词：（交叉/超短/长剧情）共用的唯一口径 ----------------
SCENE_WINDOW_MAX_S = 8.0
# 下限与 snap_window_end 的 min_len 同口径：低于两秒的画面在竖屏上就是「闪了一下」，
# 比不卡点更伤（B9 规则）。
SCENE_WINDOW_MIN_S = 2.0
# 呼吸尾垫：台词结束瞬间切走是硬切（业主「不要硬切」）。0.5s 的取值依据：导出层
# jitter.safe_times 为避台词保护区还会把切点再挪 ±0.3s（台词保护 > 节拍），尾垫
# 0.5s 保证即使被挪走 0.3s，台词后仍有 ≥0.2s 的画面呼吸；0.3s 的尾垫被挪一次就归零。
DIALOGUE_TAIL_PAD_S = 0.5


def strongest_line(
    scene: EpisodeScene,
    segments: list[AsrSegment],
) -> tuple[str | None, tuple[float, float] | None]:
    """场景内最强金句（冲突/情绪词密度最高的对白）**及其台词 span**。

    span=(start, end) 取自同一句 AsrSegment——段长收缩（A3）与字幕选择必须看同一句，
    否则「画面长度跟 A 句走、字幕显示 B 句」又是一个各说各话的第二真相。
    无对白返回 (None, None)。同分取先出现者（max 的稳定性=原 `>` 严格比较的行为）。
    """
    inside = [
        segment
        for segment in segments
        if segment.start < scene.end and segment.end > scene.start
    ]
    if not inside:
        return None, None
    best = max(inside, key=lambda s: score_line(s.text, s.end - s.start))
    return best.text, (best.start, best.end)


def strongest_span_of(
    material: MaterialByEpisode | None, scene: EpisodeScene
) -> tuple[float, float] | None:
    """A3：某场景最强金句的台词 span（段长收缩用）。

    与 `beats_of` 同一降级口径：material 没传 / 缺该集键 / 场景内无台词 → None
    （不收缩，保持固定窗）——段长收缩和节拍吸附一样是意图层增强，不为它付
    「缺台词表就炸」的代价。与 `dialogue_of`（缺键即抛，编剧的硬输入）刻意不同。
    """
    if material is None:
        return None
    entry = material.get(scene.episode_id)
    if entry is None:
        return None
    _text, span = strongest_line(scene, entry.asr)
    return span


def fit_scene_window(
    scene_len_s: float, dialogue_span: tuple[float, float] | None
) -> float:
    """A3 段长公式（三模式唯一真相）：

    - 无台词（span=None）→ `min(场景长, 8.0)`，与固定 8s 时代逐字节一致
      （没收缩依据，收了就是拍脑袋）；
    - 有台词 → `min(场景长, clamp(台词 span + 尾垫, 2.0, 8.0))`：
      段长跟随该段实际台词时长，消除「台词 2s 说完、画面空挂 6s」（业主「蛋疼」）；
      上下限与场景边界都是既有口径，不因收缩而放松。

    调用方随后把收缩后的 end 交给 `snap_window_end` 做 B9 节拍吸附——**吸附必须
    排在收缩之后**：吸附是对最终 end 的微调（容差 0.25s），先吸附再收缩会把吸附
    结果整个丢掉，卡点失效。
    """
    if dialogue_span is None:
        return min(scene_len_s, SCENE_WINDOW_MAX_S)
    line_s = dialogue_span[1] - dialogue_span[0]
    fitted = max(
        SCENE_WINDOW_MIN_S, min(line_s + DIALOGUE_TAIL_PAD_S, SCENE_WINDOW_MAX_S)
    )
    return min(scene_len_s, fitted)


_SPAN_HEAD_PAD_S = 0.4  # 台词起播前留一口气（呼吸头垫，与尾垫对称）


def scene_window_on_span(
    scene: EpisodeScene,
    dialogue_span: tuple[float, float] | None,
    duration: float,
) -> tuple[float, float]:
    """窗口锚到台词 span（A3 锚定修正，2026-10-27 审计）：窗长已按 span 收缩，
    锚点也要跟着台词走，不能继续钉在镜头边界上。

    旧实现锚 scene.start：最强台词在场景中后段时窗尾落在句中甚至句前——字幕
    放空炮（字幕是这句、原声里没这句）、交叉原声拍错过台词。有 span 时
    从台词前 0.4s 起播（钳进场景边界）；无 span 满窗回退镜头边界（与旧行为
    逐字节一致）。返回 (start, end)，调用方随后对 end 做 B9 节拍吸附。
    """
    if dialogue_span is None:
        start = scene.start
    else:
        start = max(
            scene.start, min(dialogue_span[0] - _SPAN_HEAD_PAD_S, scene.end - duration)
        )
    return start, min(start + duration, scene.end)
