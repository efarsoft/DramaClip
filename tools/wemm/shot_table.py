"""用项目现有的 whisper + qwen3-vl 拼一张「镜头表」，跟 WeMM 的音画合一份对着看。

注意：项目自带的 parse_descriptions 只认「一行一个 JSON」，而本地 qwen3-vl-2b 现在
会输出 ```json 围栏 + 多行缩进 JSON，所以走它自己的解析会得到 0 帧（实测）。
这里换成宽松解析：先抠出所有 {...}，再按出现顺序对应组内帧。

在 service venv 里跑。产物：service/scratch/shot_table.json
"""

from __future__ import annotations

import base64
import glob
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.vision.runtime import VisionSession, sample_frames_args  # noqa: E402

VIDEO = ROOT / "service/scratch/wm_src.mp4"
DURATION = 28.0
COUNT = 14
GROUP = 4
VL_DIR = ROOT / "data/models/vl/qwen3-vl-2b"
WORK = ROOT / "service/scratch/vl_frames"
FFMPEG = ROOT / "desktop/release/win-unpacked/resources/app-resources/ffmpeg/ffmpeg.exe"

PROMPT = """上面按顺序给了 {n} 张同一段连续短剧的剧照（第 1~{n} 张，来自不同时刻）。
请对每张图分别输出一行 JSON：
{{"index": 1, "scene": "场景", "people": "人物与姿态", "action": "具体动作", "mood": "情绪"}}
要求：每张单独观察，{n} 行内容必须互不相同；只描述画面本身，图中任何文字（字幕、人名条）都不是画面内容，禁止写入；
除这 {n} 行 JSON 外不要输出任何文字。"""


def transcribe() -> list[dict]:
    from faster_whisper import WhisperModel

    snap = sorted(glob.glob(str(ROOT / "data/models/asr/faster-whisper/models--Systran--faster-whisper-medium/snapshots/*")))[-1]
    model = WhisperModel(snap, device="cpu", compute_type="int8", cpu_threads=8)
    segments, _ = model.transcribe(str(VIDEO), language="zh", vad_filter=False, beam_size=5)
    return [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]


def extract_frames() -> list[Path]:
    WORK.mkdir(parents=True, exist_ok=True)
    for stale in WORK.glob("frame-*.png"):
        stale.unlink()
    args = sample_frames_args(str(VIDEO), str(WORK / "frame-%02d.png"), duration_s=DURATION, count=COUNT)
    subprocess.run([str(FFMPEG), *args], check=True)
    return sorted(WORK.glob("frame-*.png"))


def ask(session: VisionSession, frames: list[Path]) -> str:
    content: list[dict] = []
    for frame in frames:
        b64 = base64.b64encode(frame.read_bytes()).decode()
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    content.append({"type": "text", "text": PROMPT.format(n=len(frames))})
    payload = json.dumps({
        "temperature": 0, "max_tokens": 1024,
        "messages": [{"role": "user", "content": content}],
    }).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{session._port}/v1/chat/completions",
        data=payload, headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=900) as resp:
        return str(json.load(resp)["choices"][0]["message"]["content"])


def parse_loose(raw: str) -> list[dict]:
    items = []
    for blob in re.findall(r"\{[^{}]*\}", raw, re.S):
        try:
            obj = json.loads(blob)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ("scene" in obj or "action" in obj):
            items.append(obj)
    return items


def main() -> int:
    print("== 采帧 ==", flush=True)
    frames = extract_frames()
    print(f"{len(frames)} 帧", flush=True)

    print("== whisper ==", flush=True)
    lines = transcribe()
    print(f"{len(lines)} 段台词", flush=True)

    print("== qwen3-vl ==", flush=True)
    session = VisionSession(
        model_id="qwen3-vl-2b",
        exe=ROOT / "data/tools/llama.cpp/llama-server.exe",
        model=VL_DIR / "Qwen3VL-2B-Instruct-Q4_K_M.gguf",
        mmproj=VL_DIR / "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf",
        requested="cpu",
        data_dir=ROOT / "data",
    )
    descriptions: list[dict] = []
    try:
        session._ensure()
        step = DURATION / COUNT
        for g in range(0, len(frames), GROUP):
            group = frames[g:g + GROUP]
            raw = ask(session, group)
            items = parse_loose(raw)
            print(f"  第 {g // GROUP + 1} 组：请求 {len(group)} 张，解析 {len(items)} 条", flush=True)
            for i, item in enumerate(items[:len(group)]):
                index = g + i
                descriptions.append({
                    "t": round((index + 0.5) * step, 2),
                    "scene": str(item.get("scene", "")),
                    "people": str(item.get("people", "")),
                    "action": str(item.get("action", "")),
                    "mood": str(item.get("mood", "")),
                })
            if not items:
                print("  RAW:", raw[:400], flush=True)
    finally:
        session.close()

    table = []
    for seg in lines:
        mid = (seg["start"] + seg["end"]) / 2
        near = min(descriptions, key=lambda f: abs(f["t"] - mid)) if descriptions else {}
        table.append({"start": seg["start"], "end": seg["end"], "text": seg["text"],
                      "frame_t": near.get("t"),
                      "scene": near.get("scene", ""), "people": near.get("people", ""),
                      "action": near.get("action", ""), "mood": near.get("mood", "")})

    (ROOT / "service/scratch/shot_table.json").write_text(
        json.dumps({"frames": descriptions, "lines": table}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n| 时间 | 画面（qwen3-vl） | 台词（whisper） |")
    print("| --- | --- | --- |")
    for row in table:
        pic = "；".join(x for x in (row["people"], row["action"], row["mood"]) if x)
        print(f"| {row['start']:.1f}-{row['end']:.1f}s | {pic} | {row['text']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())