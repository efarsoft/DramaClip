"""压底音量：这一段该不该把原声放出来，由「剧里此刻有没有人在说话」决定。

背景：压底音量原本是两个固定常量（旁白段 10%、衬底段 8%），全片解说等于把剧压成
无声画面——观众看「全片解说」想的是既听解说又看剧，8% 只剩背景噪音。但给用户一个
「原声比例」下拉也不是个好答案：这是听感问题，不是配置问题，多数人不会调、调错也
听不出为什么错。

所以按段自动判：

- 段窗口里有台词（ASR 语音区累计 ≥ `_DIALOGUE_MIN_S` 秒）→ 抬到 30%，让台词顶出来；
- 该段覆盖了「关键台词窗」（全片解说的场景最强 ASR span）→ 抬到 38%（关键原声）；
- 段窗口里只有氛围/音乐/动作 → 保持 8%，别跟旁白抢；
- 拿不到语音区（该集没分析、旧库记录无 audio_features）→ 回退 8%，等于现状，不猜。

为什么 30%/38% 而不是全片统一 40%：调研 §10.5 说的是「对白优先、高潮留原声」，
不是「所有对白都盖过旁白」；全片 40% 会让解说和人声互相抢，手机外放会糊。旁白一开口，
`sidechaincompress`（全片解说 ratio 4、其它模式 ratio 6）仍会让路，所以这里抬的是
「旁白停顿与让位时能不能听见剧」，不是「解说时和原声同音量叠放」（立案④禁止）。
"""

from __future__ import annotations

from collections.abc import Sequence

from dramaclip.engines.analysis.models import SpeechZone

#: 旁白段（narration）：旁白是主体，原声只是环境声，维持原口径。
_NARRATION_BED_VOLUME = "0.1"
#: 衬底段（ducked）无台词：纯氛围让路。
_DUCKED_BED_VOLUME = "0.08"
#: 衬底段（ducked）有台词：把剧放出来（旁白开口时 sidechain 仍会让路）。
_DIALOGUE_BED_VOLUME = "0.3"
#: 全片解说关键台词段：再抬一档，让名场面台词在手机外放也听得清。
_KEY_DIALOGUE_BED_VOLUME = "0.38"

#: 低于这个秒数的语音区不算「在听剧」：一声「嗯」「你敢？」不该把整段抬到 30%，
#: 那样只是把音乐和人声底噪一起放大。
_DIALOGUE_MIN_S = 0.8


def dialogue_seconds(zones: Sequence[SpeechZone] | None, start: float, end: float) -> float:
    """窗口 [start, end) 内与语音区重叠的总秒数；无语音区返回 0。

    区间先合并再求交：ASR 的句子会互相重叠（实测有一集重叠量到 2.36 倍集长），
    逐条相加会把「说了 1 秒」算成 3 秒，阈值 0.8s 就形同虚设。
    """
    if not zones or end <= start:
        return 0.0
    spans = sorted((z.start, z.end) for z in zones if z.end > z.start)
    total = 0.0
    cur_start: float | None = None
    cur_end = 0.0
    for zone_start, zone_end in spans:
        if cur_start is None or zone_start > cur_end:
            if cur_start is not None:
                total += max(0.0, min(end, cur_end) - max(start, cur_start))
            cur_start, cur_end = zone_start, zone_end
        else:
            cur_end = max(cur_end, zone_end)
    if cur_start is not None:
        total += max(0.0, min(end, cur_end) - max(start, cur_start))
    return total


def bed_volume(
    audio: str,
    *,
    zones: Sequence[SpeechZone] | None,
    start: float,
    end: float,
    lift: bool = True,
    key_dialogue: bool = False,
) -> str:
    """该段的压底音量（字符串，直接拼进滤镜）。

    `lift`：整条片有没有原声窗。对谈/独白有原声窗，剧在那些窗里已经按原音量放过，
    再抬旁白窗的底只会跟主持人抢；全片解说一个原声窗都没有，不抬就整片听不到剧。

    `key_dialogue`：全片解说里该段覆盖了场景最强台词窗（`KeyDialogueWindow`）→
    抬到关键档 38%；否则有台词走普通档 30%。其它模式不传，恒为 False。

    非旁白/衬底段（orig）也回 8%：调用方只在混音分支用它，但给个确定值比返回 None
    好——签名与测试都能拿到同一个判据。
    """
    if audio == "narration":
        return _NARRATION_BED_VOLUME
    if lift and dialogue_seconds(zones, start, end) >= _DIALOGUE_MIN_S:
        return _KEY_DIALOGUE_BED_VOLUME if key_dialogue else _DIALOGUE_BED_VOLUME
    return _DUCKED_BED_VOLUME
