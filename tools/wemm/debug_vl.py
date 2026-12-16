"""看 qwen3-vl 到底返回了什么——镜头表 0 帧时用它。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"D:\PersonProjects\DramaClip")
sys.path.insert(0, str(ROOT / "service"))

from dramaclip.engines.vision.runtime import VisionSession, _prompt_for  # noqa: E402

VL_DIR = ROOT / "data/models/vl/qwen3-vl-2b"
WORK = ROOT / "service/scratch/vl_frames"

frames = sorted(WORK.glob("frame-*.png"))
print("采到帧:", len(frames), flush=True)
if not frames:
    raise SystemExit("没有帧")

session = VisionSession(
    model_id="qwen3-vl-2b",
    exe=ROOT / "data/tools/llama.cpp/llama-server.exe",
    model=VL_DIR / "Qwen3VL-2B-Instruct-Q4_K_M.gguf",
    mmproj=VL_DIR / "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf",
    requested="cpu",
    data_dir=ROOT / "data",
)
session._ensure()
print("compute:", session.compute(), flush=True)
try:
    group = frames[:2]
    raw = session._ask_group(group, len(group))
    print("---- RAW ----", flush=True)
    print(raw, flush=True)
finally:
    session.close()