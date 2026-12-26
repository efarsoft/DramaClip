"""自动识别人物（业主裁定 2026-12-05：不做人工确认）。

做三件事，一次跑完：
1. 逐集从**已存段落的时间轴**重提声纹质心（不重转写），落 `speaker_clusters`；
2. 跨集对齐成「人」（`engines/analysis/speaker_identity.align`），同一个人换了
   集内角色号也认得出；
3. 从台词取真名（自报姓名/被称呼，证据不够就留跨集统一编号），把
   `{"9|角色A": "石头"}` 写回 project.settings 的 `speaker.mapping`。

键带集号是必须的：同一个键 `角色A` 在第 1 集和第 9 集指两个不同的人。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, cast

from dramaclip.engines.analysis import pipeline
from dramaclip.engines.analysis.speaker_identity import (
    mapping_of,
    speaker_key,
    speaker_name_of,
)
from dramaclip.infra import config
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import speaker_clusters as clusters_repo
from dramaclip.infra.storage.repos import speaker_suggestions as suggestions_repo

SPEAKER_MAPPING_SETTINGS_KEY = config.SPEAKER_MAPPING_KEY
_WAV_DIR = "speakers"

# 只做按集命名，不做跨集身份合并（2026-12-05 真机否决）：CAM++ 质心余弦在这批
# 带 BGM 的短剧上没有分辨力——《莞城》15 集两两比，任意两个簇都在 0.6~0.8，而
# 真正不同的人只有 0.49；开着合并，15 集会被串成一个「石头」（实测踩过）。
# 质心照旧落库留作校准样本，等有可靠阈值再恢复跨集合人。


def rebuild(
    context: Any,
    project_id: str,
    *,
    job_id: str | None = None,
    cancel: threading.Event | None = None,
    only_missing: bool = True,
) -> dict[str, Any]:
    """重算整剧人物表；返回 {persons: [{name, episodes}], skipped, failed}。

    `only_missing=True` 只给还没有质心的集补算（分析完一集顺手跑一次的路径），
    已经算过的集直接复用——不然每加一集就把全剧音频重提一遍。
    """
    episodes = [
        episode
        for episode in episodes_repo.list_by_project(context.conn, project_id)
        if episode["status"] == "done"
    ]
    known = {
        str(row["episode_id"])
        for row in clusters_repo.list_by_project(context.conn, project_id)
    }
    transcriber = _transcriber(context)
    failed: list[int] = []
    label_only = 0
    pending = [
        episode
        for episode in episodes
        if not (only_missing and str(episode["id"]) in known)
    ]
    total = max(len(pending), 1)
    for index, episode in enumerate(pending):
        if cancel is not None and cancel.is_set():
            return {"persons": _persons_of(context, project_id), "skipped": index, "failed": failed}
        episode_id = str(episode["id"])
        number = int(episode["episode_number"])
        message = f"人物识别 {index}/{len(pending)} · 第{number}集"
        _progress(context, job_id, index / total * 100.0, message)
        try:
            centroids = _centroids_for(context, transcriber, episode)
        except Exception:  # noqa: BLE001 - 单集提不出声纹不能让整批量塌；如实记账
            centroids = None
        if centroids:
            clusters_repo.replace_for_episode(context.conn, episode_id, project_id, centroids)
        elif getattr(transcriber, "supports_diarization", False) and _labels_of(
            context, episode_id
        ):
            label_only += 1
        else:
            failed.append(number)
        _progress(
            context,
            job_id,
            (index + 1) / total * 100.0,
            f"人物识别 {index + 1}/{len(pending)} · 第{number}集",
        )

    mapping = _write_mapping(context, project_id)
    characters_count = _write_characters(context, project_id)
    persons = _persons_of(context, project_id, mapping)
    if job_id is not None:
        names = "｜".join(
            f"{person['name']}（{len(person['episodes'])} 集）" for person in persons[:8]
        )
        base = f"人物识别：{names}" if names else "人物识别：没有可对齐的集"
        context.notifier.log("info", f"{base}；人物表已落库 {characters_count} 集", job_id=job_id)
        if failed:
            context.notifier.log(
                "warn",
                "人物识别：第 "
                f"{'、'.join(str(n) for n in failed)} 集提不出声纹"
                "（缺 CAM++ 或音频读不到），这些集保留原标签",
                job_id=job_id,
            )
    return {
        "persons": persons,
        "skipped": len(episodes) - len(pending),
        "failed": failed,
        "label_only": label_only,
        "characters": characters_count,
    }


def _transcriber(context: Any) -> Any:
    runtime = getattr(context, "analysis_runtime", None)
    if runtime is None:
        return None
    return runtime.transcriber()


def _centroids_for(
    context: Any, transcriber: Any, episode: dict[str, Any]
) -> list[dict[str, Any]] | None:
    """提一集的质心：从库里已存的段落时间轴取片段，重抽音频算声纹。"""
    if transcriber is None:
        return None
    extract = getattr(transcriber, "speaker_centroids", None)
    if extract is None:
        return None  # 云端 ASR / 未带 CAM++ 的引擎：这条能力不存在，静默跳过
    episode_id = str(episode["id"])
    record = analysis_repo.get(context.conn, episode_id)
    if record is None or not record["asr_segments"]:
        return None
    spans = _spans_of(record["asr_segments"])
    if not spans:
        return None
    wav_path = context.work_dir / _WAV_DIR / f"{episode_id}.wav"
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        pipeline.extract_audio(Path(str(episode["source_path"])), wav_path)
        return cast(list[dict[str, Any]] | None, extract(wav_path, spans))
    finally:
        wav_path.unlink(missing_ok=True)


def _spans_of(raw: str) -> list[tuple[float, float, str]]:
    """库里段落 → [(start, end, 角色标签)]；没有标签的段不参与（沉默/旁白）。"""
    try:
        segments = json.loads(raw)
    except (TypeError, ValueError):
        return []
    spans: list[tuple[float, float, str]] = []
    for item in segments:
        if not isinstance(item, dict):
            continue
        speaker = str(item.get("speaker") or "").strip()
        if not speaker:
            continue
        try:
            start = float(item["start"])
            end = float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start:
            spans.append((start, end, speaker))
    return spans


def _labels_of(context: Any, episode_id: str) -> list[dict[str, Any]]:
    """从已存转写段落汇总本集的说话人标签（不依赖声纹质心）。"""
    record = analysis_repo.get(context.conn, episode_id)
    if record is None or not record["asr_segments"]:
        return []
    try:
        segments = json.loads(record["asr_segments"])
    except (TypeError, ValueError):
        return []
    stats: dict[str, dict[str, Any]] = {}
    for item in segments:
        if not isinstance(item, dict):
            continue
        label = str(item.get("speaker") or "").strip()
        if not label:
            continue
        try:
            duration = max(0.0, float(item["end"]) - float(item["start"]))
        except (KeyError, TypeError, ValueError):
            duration = 0.0
        entry = stats.setdefault(label, {"label": label, "seconds": 0.0, "seg_count": 0})
        entry["seconds"] += duration
        entry["seg_count"] += 1
    return [stats[label] for label in sorted(stats)]


def _texts_by_episode_label(context: Any, project_id: str) -> dict[str, list[str]]:
    """「集号|标签」→ 该角色在本集的台词（取名的证据来源）。"""
    out: dict[str, list[str]] = {}
    episodes = episodes_repo.list_by_project(context.conn, project_id)
    for episode in episodes:
        record = analysis_repo.get(context.conn, str(episode["id"]))
        if record is None or not record["asr_segments"]:
            continue
        try:
            segments = json.loads(record["asr_segments"])
        except (TypeError, ValueError):
            continue
        number = int(episode["episode_number"])
        for item in segments:
            if not isinstance(item, dict):
                continue
            speaker = str(item.get("speaker") or "").strip()
            text = str(item.get("text") or "").strip()
            if speaker and text:
                out.setdefault(speaker_key(number, speaker), []).append(text)
    return out


def _write_mapping(context: Any, project_id: str) -> dict[str, str]:
    """对齐 + 起名 → 写回 project.settings（保留人工建的裸标签键）。"""
    rows = clusters_repo.list_by_project(context.conn, project_id)
    covered = {(str(row["episode_id"]), str(row["label"])) for row in rows}
    for episode in episodes_repo.list_by_project(context.conn, project_id):
        episode_id = str(episode["id"])
        number = int(episode["episode_number"])
        for item in _labels_of(context, episode_id):
            label = str(item["label"])
            if (episode_id, label) in covered:
                continue
            rows.append({**item, "episode_id": episode_id, "episode_number": number})
    if not rows:
        return {}
    texts = _texts_by_episode_label(context, project_id)
    # 取名要台词作证据（自报姓名/被称呼），挂在行上随 align 一起走
    for row in rows:
        row["texts"] = texts.get(speaker_key(row["episode_number"], str(row["label"])), [])
    # 没证据的行不写键：本集标签原样显示「角色A」，比硬塞一个「角色7」干净；
    # 旧版本写过的自动键会被这次重写清掉（merged 只留手动裸键）。
    auto = mapping_of(rows)
    # 已采纳的命名建议（人工采纳与高置信自动采纳同表同状态）是显式集级裁决：
    # mapping_of 每轮只从自报证据重算，若不把它们并回来，adopt 写入的集号键会在
    # 下一次 rebuild 被当成「无证据自动键」清掉。
    adopted = {
        str(row["speaker_key"]): str(row["name"]).strip()
        for row in suggestions_repo.list_by_project(
            context.conn, project_id, status=suggestions_repo.ADOPTED
        )
        if str(row.get("name") or "").strip()
    }
    settings = projects_repo.get_settings(context.conn, project_id)
    current = _parse_mapping(settings.get(SPEAKER_MAPPING_SETTINGS_KEY))
    # 人工建的裸标签键是人工覆盖：原样保留，且该标签**不写**集号键——
    # 消费端「集号|标签 → 裸标签」，两键并存时带集号的会盖掉人工改的名字。
    manual = {key: value for key, value in current.items() if "|" not in key}

    def _unshadowed(items: dict[str, str]) -> dict[str, str]:
        return {
            key: value
            for key, value in items.items()
            if key.partition("|")[2] not in manual
        }

    merged = dict(manual)
    merged.update(_unshadowed(auto))
    # 采纳裁决压过本轮自报猜测；裸标签人工键仍在更上层（已在过滤时排除同标签集号键）。
    merged.update(_unshadowed(adopted))
    projects_repo.update_settings(
        context.conn,
        project_id,
        {SPEAKER_MAPPING_SETTINGS_KEY: json.dumps(merged, ensure_ascii=False)},
    )
    return merged


def _write_characters(context: Any, project_id: str) -> int:
    """把每集人物表落 `episode_analysis.characters`（业主 2026-12-08：识别结果要能查证）。

    每个标签一条：`{label, name, segments, sample}`。name 取「集号|标签」自动键，
    人工裸标签键优先——与 `narration_inputs.apply_speaker_mapping` 同口径；
    没取名证据的就是 null，宁可少猜不可乱猜。转写缺失/坏 JSON 的集跳过：
    保持原值不写空表，别把旧账盖掉。
    """
    mapping = _parse_mapping(
        projects_repo.get_settings(context.conn, project_id).get(SPEAKER_MAPPING_SETTINGS_KEY)
    )
    written = 0
    for episode in episodes_repo.list_by_project(context.conn, project_id):
        if episode["status"] != "done":
            continue
        episode_id = str(episode["id"])
        record = analysis_repo.get(context.conn, episode_id)
        if record is None or not record["asr_segments"]:
            continue
        try:
            segments = json.loads(record["asr_segments"])
        except (TypeError, ValueError):
            continue
        counts: dict[str, int] = {}
        samples: dict[str, str] = {}
        for item in segments:
            if not isinstance(item, dict):
                continue
            label = str(item.get("speaker") or "").strip()
            text = str(item.get("text") or "").strip()
            if not label:
                continue
            counts[label] = counts.get(label, 0) + 1
            if label not in samples and text:
                samples[label] = text
        if not counts:
            continue
        number = int(episode["episode_number"])
        characters = []
        for label in sorted(counts, key=lambda lb: -counts[lb]):
            name = speaker_name_of(mapping, number, label)
            characters.append(
                {
                    "label": label,
                    "name": name,
                    "segments": counts[label],
                    "sample": samples.get(label, "")[:60],
                }
            )
        analysis_repo.set_characters(
            context.conn, episode_id, json.dumps(characters, ensure_ascii=False)
        )
        written += 1
    return written


def _parse_mapping(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {
        str(key).strip(): str(value).strip()
        for key, value in parsed.items()
        if str(key).strip() and str(value).strip()
    }


def _persons_of(
    context: Any, project_id: str, mapping: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """按名字归并出人物表：[{name, episodes, labels}]，集号升序。"""
    table = mapping if mapping is not None else _parse_mapping(
        projects_repo.get_settings(context.conn, project_id).get(SPEAKER_MAPPING_SETTINGS_KEY)
    )
    people: dict[str, dict[str, Any]] = {}
    for key, name in table.items():
        if "|" not in key:
            continue
        number, _, label = key.partition("|")
        try:
            episode_number = int(number)
        except ValueError:
            continue
        person = people.setdefault(name, {"name": name, "episodes": [], "labels": []})
        if episode_number not in person["episodes"]:
            person["episodes"].append(episode_number)
        person["labels"].append(label)
    for person in people.values():
        person["episodes"].sort()
    return sorted(
        people.values(),
        key=lambda person: (-len(person["episodes"]), person["episodes"][0]),
    )


def _progress(context: Any, job_id: str | None, percent: float, message: str) -> None:
    if job_id is None:
        return
    context.job_store.set_progress(job_id, round(percent, 1), message)
    context.notifier.progress(job_id, round(percent, 1), message)
