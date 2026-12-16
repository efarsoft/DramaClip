"""在 CPU 上跑 WeMM-Video，对比音画联合理解和现有 ASR 的差别。

与官方 examples/transformers_video.py 的差异：可指定 device / dtype，
CPU 上默认 float32（Intel 无 AVX512-BF16，bf16 反而更慢），并打印分段耗时。

用法：
    cd D:\\PersonProjects\\DramaClip
    .\\service\\.venv\\Scripts\\python.exe tools\\wemm\\run_wemm.py ^
        --video "data\\outputs\\...\\xxx.mp4" ^
        --prompt "..." --max-new-tokens 256
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

DTYPES = {"float32": "float32", "bfloat16": "bfloat16", "float16": "float16"}


def prepare_inputs(processor, video: Path, prompt: str, *, fps=None, max_frames=None, total_pixels=None):
    sampling = {
        key: value
        for key, value in {"fps": fps, "max_frames": max_frames, "total_pixels": total_pixels}.items()
        if value is not None
    }
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "video_audio", "video": str(video), **sampling},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    return processor.apply_chat_template(
        messages,
        tokenize=True,
        return_dict=True,
        return_tensors="pt",
        add_generation_prompt=True,
        enable_thinking=False,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=r"D:\PersonProjects\DramaClip\data\models\wemm-video-2b")
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--prompt", help="提示词；--prompt-file 优先")
    ap.add_argument("--prompt-file", help="UTF-8 提示词文件，避免命令行中文编码问题")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--dtype", default="bfloat16", choices=list(DTYPES))
    ap.add_argument("--attn", default="sdpa", help="CPU 不支持 flash_attention_2，默认 sdpa")
    ap.add_argument("--decoder", default="ffmpeg", choices=["ffmpeg", "torchcodec"],
                    help="ffmpeg=用系统 ffmpeg.exe 解码（Windows 上绕开 torchcodec 的 DLL 问题）")
    ap.add_argument("--fps", type=float)
    ap.add_argument("--max-frames", type=int)
    ap.add_argument("--total-pixels", type=int)
    ap.add_argument("--max-new-tokens", type=int, default=256)
    args = ap.parse_args()

    if not args.video.is_file():
        raise SystemExit(f"视频不存在: {args.video}")

    if args.prompt_file:
        from pathlib import Path as _P
        args.prompt = _P(args.prompt_file).read_text(encoding="utf-8").strip()
    if not args.prompt:
        raise SystemExit("需要 --prompt 或 --prompt-file")

    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    t0 = time.time()
    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    print(f"[{time.time() - t0:.1f}s] processor 就绪", flush=True)

    if args.decoder == "ffmpeg":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ffmpeg_media
        ffmpeg_media.patch(processor)

    t1 = time.time()
    model = AutoModelForImageTextToText.from_pretrained(
        args.model,
        trust_remote_code=True,
        dtype=getattr(torch, DTYPES[args.dtype]),
        device_map=None,
        attn_implementation=args.attn,
    ).to(args.device)
    model.eval()
    # qformer / audio_proj 在仓库代码里硬编码 bfloat16 构建，加载后统一 dtype，
    # 否则 CPU 上会报 "mixed dtype (CPU): expect parameter to have scalar type of Float"
    want = getattr(torch, DTYPES[args.dtype])
    if any(p.dtype != want for p in model.parameters()):
        model = model.to(want)
    print(f"[{time.time() - t1:.1f}s] model 就绪 ({args.device}/{args.dtype})", flush=True)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import compat_patch
    compat_patch.apply()

    t2 = time.time()
    inputs = prepare_inputs(
        processor, args.video, args.prompt,
        fps=args.fps, max_frames=args.max_frames, total_pixels=args.total_pixels,
    )
    inputs = {k: (v.to(model.device) if hasattr(v, "to") else v) for k, v in inputs.items()}
    print(f"[{time.time() - t2:.1f}s] 输入编码完成, input_ids={tuple(inputs['input_ids'].shape)}", flush=True)

    t3 = time.time()
    with torch.inference_mode():
        output = model.generate(**inputs, max_new_tokens=args.max_new_tokens, do_sample=False)
    gen = output[0, inputs["input_ids"].shape[1]:]
    text = processor.tokenizer.decode(gen, skip_special_tokens=True)
    print(f"[{time.time() - t3:.1f}s] 生成完成, {len(gen)} tokens", flush=True)

    print("\n===== OUTPUT =====\n" + text.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())