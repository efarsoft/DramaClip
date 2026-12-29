"""音色解析链（0.2.8 A 线）：全产品唯一的「这次用哪把嗓子」判断。

顺序固定，谁都不许在别处再写一遍（写了就会分叉：试听听 A、出片用 B）：

```
显式参数（段级 item.voice / 试听 voice）   ← 双人对谈、内心独白
  → 项目绑定 voice_profile_id              ← 新增
  → tts.voice.<engine> → tts.voice         ← 旧三级回退，原样保留
```

两条硬规矩，各对应一个已存在或极易发生的错：

1. **profile 的引擎与当前引擎不一致时不许「凑合用」**。拿 Kokoro 的音色名去喂 Edge，
   Edge 会静默换默认音——用户挑了一张卡，听到的却是另一把嗓子，比报错难查十倍。
   要么显式允许旁白链路覆盖引擎，要么报 `-32323`。
2. **语种不符报 `-32324`**，不换音。配音恒为中文（`lang=zh`），所以本版只有英文卡
   撞中文链路这一种真实场景。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip.engines.tts import cloud_voices
from dramaclip.engines.tts.factory import canonical_engine
from dramaclip.engines.tts.voice_capability import profile_issue

#: 音色在当前引擎上不可用（形态/引擎不匹配、卡不存在、designed 还没落种子）。
ERR_VOICE_UNAVAILABLE = -32323
#: 音色语种与链路语种不符（本版链路恒为 zh）。
ERR_VOICE_LANG = -32324

_LANG = "zh"


class VoiceUnavailable(ValueError):
    """解析不出可用的音色。`code` 直接就是 RPC 错误码，调用方不用再翻译一遍。"""

    def __init__(self, message: str, code: int = ERR_VOICE_UNAVAILABLE) -> None:
        super().__init__(message)
        self.code = code


def tag_of(profile: dict[str, Any] | None) -> str:
    """一张卡的缓存身份：`id8@fp8`。没卡=空串（历史键逐字节不变）。

    内容摘要进键而不是只用 id：同一张卡日后被换了种子音频（正常流程不会，但导入
    撞 id 时会），旧键不能继续命中。
    """
    if not profile:
        return ""
    pid = str(profile.get("id") or "")
    if not pid:
        return ""
    return f"{pid[:8]}@{str(profile.get('fingerprint') or '')[:8]}"


@dataclass(frozen=True)
class VoiceChoice:
    """解析结果：给引擎的值 + 审计与缓存要用的身份。"""

    voice: str
    engine: str
    profile_id: str = ""
    fingerprint: str = ""
    kind: str = ""
    volatile: bool = False
    lang: str = _LANG
    #: 这一把是从哪一级取到的：explicit / profile / engine_key / legacy / none。
    source: str = "none"

    @property
    def cache_tag(self) -> str:
        """缓存键里的 profile 段；没有 profile = 空串（历史键逐字节不变）。"""
        if not self.profile_id:
            return ""
        return f"{self.profile_id[:8]}@{self.fingerprint[:8]}"

def resolve(
    *,
    engine: str,
    settings: dict[str, Any],
    profile: dict[str, Any] | None = None,
    explicit: str = "",
    allow_engine_override: bool = False,
    data_dir: Path | None = None,
) -> VoiceChoice:
    """按固定顺序取一把嗓子；取不到就返回空 voice（由调用方按自己的场景报错）。"""
    # 旧设置/调用方可能传家族名（kokoro/indextts2），统一成工厂引擎再选音色键。
    engine = canonical_engine(engine)
    explicit = str(explicit or "").strip()
    if explicit:
        return VoiceChoice(voice=explicit, engine=engine, source="explicit")
    if profile is not None:
        return _from_profile(
            profile, engine, allow_engine_override=allow_engine_override, data_dir=data_dir
        )
    model = str(settings.get("tts.model") or "")
    for key, source in ((f"tts.voice.{engine}", "engine_key"), ("tts.voice", "legacy")):
        value = str(settings.get(key) or "").strip()
        if not value:
            continue
        # 引擎键是该引擎自己的显式选择，即使是旧 ID 也保留给服务商报错；
        # 旧全局键可能来自本地/Edge/另一代云端模型，不能跨体系静默继承。
        if source == "legacy" and not cloud_voices.legacy_voice_allowed(
            engine, value, model
        ):
            continue
        return VoiceChoice(voice=value, engine=engine, source=source)
    return VoiceChoice(voice="", engine=engine, source="none")


def _from_profile(
    profile: dict[str, Any],
    engine: str,
    *,
    allow_engine_override: bool,
    data_dir: Path | None = None,
) -> VoiceChoice:
    name = str(profile.get("name") or profile.get("id") or "这张音色")
    if profile.get("archived_at") is not None:
        raise VoiceUnavailable(f"「{name}」已归档，不能再用来出片")
    kind = str(profile.get("kind") or "")
    if kind == "designed":
        raise VoiceUnavailable(f"「{name}」还没落到种子音频：先选中一个候选，才能当音色用")
    if kind == "cloud_live":
        raise VoiceUnavailable(f"「{name}」依赖云端实时合成，本版不支持出片")
    lang = str(profile.get("lang") or _LANG)
    if lang and lang != _LANG:
        raise VoiceUnavailable(
            f"「{name}」是 {lang} 音色，而本条链路的配音语种是 {_LANG}——换一张同语种的卡",
            code=ERR_VOICE_LANG,
        )
    profile_engine = canonical_engine(str(profile.get("engine") or "").strip())
    if profile_engine and profile_engine != engine:
        if not allow_engine_override:
            raise VoiceUnavailable(
                f"「{name}」是给 {profile_engine} 用的，当前引擎是 {engine}"
                "——换个引擎或换张卡，不要让它凑合发声"
            )
        engine = profile_engine
    payload = str(profile.get("payload") or "").strip()
    if not payload:
        raise VoiceUnavailable(f"「{name}」没有可用的音色值（payload 为空）")
    issue = profile_issue(profile, engine=engine, data_dir=data_dir)
    if issue:
        raise VoiceUnavailable(f"「{name}」{issue}")
    return VoiceChoice(
        voice=payload,
        engine=engine,
        profile_id=str(profile.get("id") or ""),
        fingerprint=str(profile.get("fingerprint") or ""),
        kind=kind,
        volatile=bool(profile.get("volatile")),
        lang=lang or _LANG,
        source="profile",
    )


def usable(profile: dict[str, Any]) -> bool:
    """这张卡能不能点「用这个」：归档、designed、cloud_live、QC 不过都不行。"""
    if profile.get("archived_at") is not None:
        return False
    if str(profile.get("kind")) in ("designed", "cloud_live"):
        return False
    qc = profile.get("qc") or {}
    return not (str(profile.get("kind")) == "reference" and qc.get("usable") is False)
