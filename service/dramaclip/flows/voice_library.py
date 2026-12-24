"""音色库业务层（0.2.8 A 线）：建卡、回填旧设置、列卡、绑定项目。

为什么回填放 Python 不放 SQL：内容摘要是 `sha256(seed.wav)`，SQL 算不了；而且回填要
判「这个字符串是文件还是音色名」，那是业务判断，不是 DDL。

回填的三条口径（照方案 §4.2，一处都不许省）：

1. `tts.voice.<engine>` 是**真实存在的音频文件** → `kind=reference, source=auto`，
   把文件复制进 `data/voices/<id>/seed.wav` 并现算内容摘要。
2. `tts.voice.<engine>.a/.b` 是**对谈两个声部**，**非空才建**——默认值就是空串，
   空值也建行只会在界面上多两张名叫「对谈 A/B」的空卡。
3. 字符串音色（audio.cpp 的预置音色名、Edge/云端的音色名）→ `preset.local`（随模型
   目录走，稳定）/ `preset.cloud`（供应商可下线，标 `volatile`）。**设置值一律不改写**。
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from dramaclip.context import AppContext
from dramaclip.engines.tts import reference_qc, voice_chain
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo

#: 音色根目录（相对数据根）：seed/sample 都在 `voices/<id>/` 下，换机跟着数据走。
VOICES_SUBDIR = "voices"
#: 一次性回填标志：有它就不再扫第二遍（用户后来改的设置不该被重新解释成卡）。
MIGRATED_KEY = "voice.migrated_v1"

#: 哪些引擎是「云端预设」：音色名由供应商说了算，随时可能下线。
_CLOUD_ENGINES = frozenset({"edge", "dashscope", "cosyvoice_cloud", "openai_compat"})
#: 哪些引擎的预设是本地文件（随模型目录走，稳定）。
_LOCAL_PRESET_ENGINES = frozenset({"audiocpp"})

#: QC 门槛（方案 §4.1，写死不上 UI）。
_QC_MIN_S = 3.0
_QC_MAX_S = 20.0
_QC_MAX_CLIP = 0.005
_QC_MIN_SNR = 12.0
_QC_MIN_RMS = -45.0

#: 导入上限（方案 §4.3）：单文件 ≤ 8MB，超了直接报错不截断——截断一段人声
#: 等于把「参考音」剪掉一截还不知道，克隆出来的声音会跟用户听到的不一样。
MAX_IMPORT_BYTES = 8 * 1024 * 1024
#: 同名但内容不同的导入卡后缀（方案 §4.3）：绝不覆盖本地音色，只标来路。
IMPORT_SUFFIX = "（导入）"


def voices_dir(data_dir: Path) -> Path:
    return Path(data_dir) / VOICES_SUBDIR


def seed_path(data_dir: Path, profile_id: str) -> Path:
    return voices_dir(data_dir) / profile_id / "seed.wav"


def sample_path(data_dir: Path, profile_id: str) -> Path:
    return voices_dir(data_dir) / profile_id / "sample.wav"


def fingerprint_of(path: Path) -> str:
    """`sha256(文件字节)`。读不动就返回空串（空内容摘要=「没算成」，不冒充一样的声音）。"""
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def qc_of(path: Path, *, speakers: int | None = None) -> dict[str, Any]:
    """参考音质检结论（沿用 `reference_qc` 的指标口径，不发明第二套）。

    `speakers` 是「这段里有几个人在说话」，由 `measure_speakers` 量：量到多人
    就判不过（克隆会得到一把混着两个人的嗓子），量不到就写 `None`——没测就说
    没测，不许写 `True` 冒充单人。`usable` 只按已量到的项判。
    """
    quality = reference_qc.inspect_reference(Path(path))
    metrics = dict(quality.metrics)
    duration = float(metrics.get("duration_s") or 0.0)
    clip = float(metrics.get("clip_ratio") or 0.0)
    snr = float(metrics.get("snr_db") or 0.0)
    rms = float(metrics.get("rms_dbfs") or -120.0)
    reasons: list[str] = []
    if duration < _QC_MIN_S:
        reasons.append("太短，克隆会不稳（至少要 3 秒）")
    elif duration > _QC_MAX_S:
        reasons.append("太长，试听和出片都会变慢（20 秒以内够用）")
    if clip >= _QC_MAX_CLIP:
        reasons.append("录音爆音了，换一段")
    if snr < _QC_MIN_SNR:
        reasons.append("底噪太大，可以先点「清洗参考音」")
    if rms <= _QC_MIN_RMS:
        reasons.append("这段几乎是静音")
    if speakers is not None and speakers > 1:
        reasons.append(f"像是有 {speakers} 个人在说话，请剪出一个人")
    if quality.grade == "poor" and not reasons:
        reasons.extend(quality.reasons[:2] or ["参考音质量差"])
    return {
        "duration_s": round(duration, 2),
        "snr_db": round(snr, 1),
        "rms_dbfs": round(rms, 1),
        "clip_ratio": round(clip, 4),
        "grade": quality.grade,
        "single_speaker": None if speakers is None else speakers == 1,
        "usable": not reasons,
        "reason": "；".join(reasons),
    }


def measure_speakers(context: AppContext, path: Path) -> int | None:
    """这段参考音里有几个人在说话；量不到返回 `None`（没测就说没测）。

    用分析链路**同一个** ASR 引擎的说话人标签（audio.cpp MOSS Transcribe Diarize），
    不再单独引一个声纹模型：同一段音频被两套模型各判一次，吵起来没人说得清谁对，
    而且多一份权重就多一份「用户没下载就判不了」的失败面。

    云端 ASR、没装分离模型、音频读不出、转写抛错：一律 `None`。这不是失败——
    导入照常建卡，只是 QC 里写「未测」，界面据此不显示单人/多人结论。
    """
    runtime = getattr(context, "analysis_runtime", None)
    if runtime is None:
        return None
    try:
        transcriber = runtime.transcriber()
        segments = transcriber.transcribe(Path(path), "zh")
    except Exception as exc:  # noqa: BLE001 - 量不出说话人数不该让导入失败
        context.notifier.log(
            "info",
            f"说话人数未测（{type(exc).__name__}: {str(exc)[:120]}）："
            "这张卡只按时长/削波/信噪/电平判质检",
        )
        return None
    labels = {str(getattr(segment, "speaker", "") or "") for segment in segments}
    labels.discard("")
    return len(labels) if labels else None


def create_reference(
    context: AppContext,
    *,
    name: str,
    source_file: Path,
    engine: str,
    source: str = "upload",
    lang: str = "zh",
    profile_id: str | None = None,
    speakers: int | None = None,
) -> dict[str, Any]:
    """从一份音频建 `reference` 卡：复制成 seed.wav → 算内容摘要 → 质检 → 建行。

    复制而不是引用原路径：原文件会被用户删、会被剪辑工具改；`voices/<id>/seed.wav`
    是这张卡自己的真源，内容摘要也只有这样才能「不可变」。id 默认随机——按路径或按
    内容派生 id 会让「同一段声音重新导入」静默覆盖老卡，而老项目还引用着它。
    """
    src = Path(source_file)
    if not src.is_file():
        raise ValueError(f"找不到参考音频: {src}")
    pid = profile_id or f"vp_{uuid4().hex[:8]}"
    target = seed_path(context.data_dir, pid)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, target)
    qc = qc_of(target, speakers=speakers)
    row = profiles_repo.create(
        context.conn,
        name=name.strip() or src.stem,
        engine="audiocpp",
        kind="reference",
        payload=str(target.relative_to(Path(context.data_dir))).replace("\\", "/"),
        source=source,
        fingerprint=fingerprint_of(target),
        lang=lang,
        qc=qc,
        profile_id=pid,
    )
    verdict = "质检通过" if qc["usable"] else f"质检没过：{qc['reason']}"
    context.notifier.log("info", f"已建音色「{row['name']}」（{qc['duration_s']}s，{verdict}）")
    return row


def _unique_name(context: AppContext, name: str) -> str:
    """同名卡已存在时加「（导入）」后缀；后缀也撞了就递增编号。

    只在**内容不同**时走到这里（同内容在上一步已经复用老卡了）——所以后缀表达的
    是「这是另一段声音，只是名字撞了」，而不是「这是第二份一模一样的」。
    """
    taken = {str(row["name"]) for row in profiles_repo.list_all(context.conn)}
    if name not in taken:
        return name
    candidate = f"{name}{IMPORT_SUFFIX}"
    suffix = 2
    while candidate in taken:
        candidate = f"{name}{IMPORT_SUFFIX}{suffix}"
        suffix += 1
    return candidate


def import_reference(
    context: AppContext,
    *,
    name: str,
    source_file: Path,
    engine: str,
    lang: str = "zh",
    speaker_probe: Callable[[Path], int | None] | None = None,
) -> dict[str, Any]:
    """导入一段现成人声（A-M3）：查重 → 建卡 → 质检（含说话人数）。

    三条口径照方案 §4.3，一条都不许省：

    1. **同内容复用**：内容摘要相同的卡已在库里 → 返回那一条，`reused=true`，
       不建第二张。同一个人把同一段录音导两次，库里不该出现两张卡各自被项目引用。
    2. **同名不覆盖**：内容不同但名字撞了 → 新 id + 「（导入）」后缀。老卡可能
       正被某个项目引用着，覆盖它等于让那部剧悄悄换了嗓子。
    3. **硬限与软限分开**：>8MB 或读不出音频 → 直接报错（RPC 翻 -32326）；
       时长/削波/信噪/静音/多人不过 → **卡照建**，但 `usable=false` 并写明原因
       ——用户要能看到「这段为什么不能用」，而不是被一句「导入失败」挡在门外。
    """
    src = Path(source_file)
    if not src.is_file():
        raise ValueError(f"找不到参考音频: {src}")
    size = src.stat().st_size
    if size > MAX_IMPORT_BYTES:
        raise ValueError(
            f"文件 {size / 1024 / 1024:.1f}MB 超过 8MB 上限：剪出 3–20 秒的一段再导入"
        )
    digest = fingerprint_of(src)
    existing = profiles_repo.find_by_fingerprint(context.conn, digest)
    if existing is not None:
        context.notifier.log("info", f"这段声音已在库里（「{existing['name']}」），没有重复建卡")
        return {
            "profile": describe(context, existing),
            "reused": True,
            "message": f"这段声音已经在库里（「{existing['name']}」），没有重复建卡",
        }
    probe = speaker_probe or (lambda path: measure_speakers(context, path))
    try:
        speakers = probe(src)
    except Exception as exc:  # noqa: BLE001 - 探针坏了按「未测」处理，不挡导入
        context.notifier.log("info", f"说话人数未测（{type(exc).__name__}）：按时长/削波/信噪判")
        speakers = None
    final_name = _unique_name(context, name.strip() or src.stem)
    row = create_reference(
        context,
        name=final_name,
        source_file=src,
        engine=engine,
        source="upload",
        lang=lang,
        speakers=speakers,
    )
    qc = dict(row["qc"])
    verdict = (
        "质检通过"
        if qc["usable"]
        else f"质检没过：{qc['reason']}（可以改名或重传，但这条不能设为旁白）"
    )
    return {
        "profile": describe(context, row),
        "reused": False,
        "message": f"已导入「{final_name}」（{qc['duration_s']}s，{verdict}）",
    }


def describe(context: AppContext, profile: dict[str, Any]) -> dict[str, Any]:
    """给一张卡补上「能不能用」「被几个项目引用」「是不是内置」「来路与许可」。"""
    from dramaclip.flows import voice_presets

    item = dict(profile)
    item["usable"] = voice_chain.usable(profile)
    item["referenced_by"] = profiles_repo.referenced_count(context.conn, str(profile["id"]))
    item["is_builtin"] = profile["source"] == "builtin"
    # 只有内置卡有清单可查：来路与许可是「出厂即稳定」这句话的凭据，非内置卡留空。
    item["origin_note"] = (
        voice_presets.origin_note(str(profile["id"])) if item["is_builtin"] else ""
    )
    return item


def list_view(context: AppContext, *, include_archived: bool = False) -> list[dict[str, Any]]:
    """列卡：UI 与绑定预检共用这一份判断，别在前端再算一遍「能不能用」。"""
    rows = profiles_repo.list_all(context.conn, include_archived=include_archived)
    return [describe(context, row) for row in rows]


def bind_project(context: AppContext, project_id: str, profile_id: str | None) -> dict[str, Any]:
    """项目绑定/解绑。解绑=回到旧三级回退（不是「没有声音」）。"""
    bound = profiles_repo.set_project_voice(context.conn, project_id, profile_id)
    profile = profiles_repo.get(context.conn, bound) if bound else None
    return {
        "project_id": project_id,
        "voice_profile_id": bound,
        "name": profile["name"] if profile else "",
    }


def extract_from_project(
    context: AppContext, *, project_id: str, name: str = "", engine: str = ""
) -> dict[str, Any]:
    """从本剧已分析的集里挑一段主角台词，洗出参考音并建一张 `reference` 卡。

    不复用 `api/voice_prep._ensure_clone_voice`：那是出片链路里的「兜底自动提取」，
    它会顺手改写 `tts.voice.<engine>` 并持锁防并发；本函数是用户在界面上**明确点了一次**
    「从本剧提取」，只建卡、不碰项目绑定、不改全局设置——建完让人自己决定设不设。
    提取本身仍走同一套 `auto_voice`（选段 → MDX 人声分离），所以声音来源一致。
    """
    from dramaclip.engines.analysis.speaker_identity import speaker_name_of
    from dramaclip.engines.tts import auto_voice
    from dramaclip.flows import narration_inputs
    from dramaclip.infra.storage.repos import analysis as analysis_repo
    from dramaclip.infra.storage.repos import episodes as episodes_repo
    from dramaclip.infra.storage.repos import projects as projects_repo

    project = projects_repo.get(context.conn, project_id)
    if project is None:
        raise ValueError(f"项目不存在: {project_id}")
    used_engine = "audiocpp"
    episode_rows = [
        {
            "id": row["id"],
            "source_path": row["source_path"],
            "episode_number": row.get("episode_number"),
        }
        for row in episodes_repo.list_by_project(context.conn, project_id)
        if row["status"] == "done"
    ]
    analysis_by_id = {
        str(row["id"]): analysis_repo.get(context.conn, str(row["id"])) for row in episode_rows
    }
    picked = auto_voice.pick_best_span(analysis_by_id, episode_rows)
    if picked is None:
        raise ValueError(
            "本剧没有可提取的主角台词：需要至少一集分析完成，且有 4 秒以上的连续台词段。"
            "先回分析台把这一集跑完，或用「导入参考音」给一段现成人声。"
        )
    row, _start, _end, speaker = picked
    # 卡名给用户看的：分析记录里的 S03 是集内说话人标签，换成项目里改好的角色名；
    # 映射键带集号（同一标签在不同集可能是不同人），所以取被选中那一集的集号。
    raw_number = row.get("episode_number")
    episode_number = int(raw_number) if raw_number is not None else None
    mapping = narration_inputs.speaker_mapping_of(
        projects_repo.get_settings(context.conn, project_id)
    )
    speaker_label = speaker_name_of(mapping, episode_number, speaker) or speaker
    result = auto_voice.extract_auto_voice(
        {str(row["id"]): analysis_by_id.get(str(row["id"]))},
        context.data_dir,
        [{"id": row["id"], "source_path": row["source_path"]}],
    )
    profile = create_reference(
        context,
        name=name.strip() or f"{project['name']} · {speaker_label}",
        source_file=Path(result["path"]),
        engine=used_engine,
        source="auto",
    )
    return describe(context, profile)


def _engine_of_key(key: str) -> str:
    """`tts.voice.audiocpp.a` → `audiocpp`；`tts.voice.edge` → `edge`。"""
    rest = key[len("tts.voice.") :]
    return rest.split(".", 1)[0]


def _preset_kind(engine: str) -> tuple[str, bool]:
    if engine in _LOCAL_PRESET_ENGINES:
        return "preset.local", False
    if engine in _CLOUD_ENGINES:
        return "preset.cloud", True
    return "preset.cloud", True


def _slot_of(key: str, engine: str) -> str:
    """`tts.voice.audiocpp.b` → `b`；没有声部后缀 → 空串。"""
    suffix = key[len(f"tts.voice.{engine}.") :] if key.count(".") >= 3 else ""
    return suffix if suffix in ("a", "b") else ""


def migrate_legacy(context: AppContext) -> dict[str, Any]:
    """把旧设置值一次性回填成音色卡；`voice.migrated_v1` 打上就不再跑。"""
    settings = settings_repo.get_all(context.conn)
    if str(settings.get(MIGRATED_KEY) or "").strip():
        return {"migrated": False, "created": 0, "skipped": "已回填过"}
    created = 0
    for key, value in sorted(settings.items()):
        if not key.startswith("tts.voice.") or not str(value or "").strip():
            continue
        engine = _engine_of_key(key)
        raw = str(value).strip()
        slot = _slot_of(key, engine)
        prefix = f"对谈 {slot.upper()}" if slot else "本剧自动提取"
        path = Path(raw)
        if path.is_file():
            create_reference(
                context,
                name=f"{prefix} · {engine}",
                source_file=path,
                engine=engine,
                source="auto",
            )
            created += 1
            continue
        kind, volatile = _preset_kind(engine)
        profiles_repo.create(
            context.conn,
            name=f"{prefix} · {raw}" if slot else f"{raw} · {engine}",
            engine=engine,
            kind=kind,
            payload=raw,
            source="auto",
            volatile=volatile,
        )
        created += 1
    settings_repo.set_value(context.conn, MIGRATED_KEY, "1")
    if created:
        context.notifier.log("info", f"音色库已从旧设置回填 {created} 张卡（设置值未改写）")
    return {"migrated": True, "created": created, "skipped": ""}
