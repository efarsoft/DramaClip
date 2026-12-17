"""用固定清单对比 audio.cpp 候选 ASR 模型：逐样本与汇总字错率、耗时。

清单格式（JSON）::

    {"samples": [{"id": "s1", "audio": "C:/path/a.wav", "reference": "参考文本"}]}

运行::

    python -m tools.audiocpp_asr_eval --manifest manifest.json --data-dir data \\
        --models qwen3_asr,moss_transcribe_diarize --out result.json

`--device` 取 cpu / gpu / auto（默认 cpu），按已安装 audio.cpp 变体解析实际后端。

口径：字错率沿用 `tools.quality_eval.cer`，文本先做 NFKC 并只保留汉字与数字；
MOSS 取解析后的分段文本，其余模型取 `text`；wall_s 含共享宿主换模型与冷加载耗时。
"""

from __future__ import annotations

import argparse
import json
import time
import unicodedata
import wave
from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.asr.audiocpp import parse_result
from dramaclip.engines.tts import audiocpp_runtime
from tools.quality_eval import cer

DEFAULT_MODELS = ("qwen3_asr", "moss_transcribe_diarize", "fun_asr_nano")


def normalize_text(text: str) -> str:
    """只保留汉字与数字，去掉标点、空白和 OCR 噪点。"""
    folded = unicodedata.normalize("NFKC", text)
    return "".join(
        ch for ch in folded if ("\u4e00" <= ch <= "\u9fff") or ch.isdigit()
    )


def _wav_rate(path: Path) -> int:
    with wave.open(str(path), "rb") as wf:
        return wf.getframerate()


def _recognize(
    host: audiocpp_runtime.AudiocppHost,
    model: str,
    audio: Path,
    language: str,
) -> tuple[str, int]:
    result = host.request_task(
        model,
        {"audio": str(audio.resolve()), "language": language},
        timeout=1800,
    )
    if not isinstance(result, dict):
        raise RuntimeError(f"{model} 返回格式异常")
    if model == "moss_transcribe_diarize":
        segments = parse_result(
            result, sample_rate=_wav_rate(audio), diarize=True
        )
        return "".join(segment.text for segment in segments), len(segments)
    return str(result.get("text") or ""), 0


def evaluate(
    samples: list[dict[str, Any]],
    models: list[str],
    data_dir: Path,
    *,
    language: str = "zh",
    device: str = "cpu",
) -> dict[str, Any]:
    summary: dict[str, Any] = {"samples": len(samples), "device": device, "models": {}}
    backend, reason = audiocpp_runtime.backend_for(data_dir, device)
    summary["backend"] = backend
    for model in models:
        rows: list[dict[str, Any]] = []
        per_model: dict[str, Any] = {"samples": rows}
        host = audiocpp_runtime.acquire_host(
            data_dir, backend, requested=device, reason=reason
        )
        try:
            for sample in samples:
                audio = Path(str(sample["audio"]))
                reference = normalize_text(str(sample.get("reference") or ""))
                started = time.time()
                text, segment_count = _recognize(host, model, audio, language)
                wall_s = round(time.time() - started, 2)
                row = {
                    "id": str(sample.get("id") or audio.stem),
                    "audio": str(audio),
                    "reference_chars": len(reference),
                    "hypothesis_chars": len(normalize_text(text)),
                    "cer": round(cer(reference, normalize_text(text)), 4),
                    "wall_s": wall_s,
                    "segments": segment_count,
                    "text": text,
                }
                rows.append(row)
        finally:
            host.release()
        total_ref = sum(row["reference_chars"] for row in rows)
        weighted = (
            sum(row["cer"] * row["reference_chars"] for row in rows) / total_ref
            if total_ref
            else None
        )
        per_model["mean_cer"] = (
            round(sum(row["cer"] for row in rows) / len(rows), 4) if rows else None
        )
        per_model["weighted_cer"] = round(weighted, 4) if weighted is not None else None
        summary["models"][model] = per_model
    return summary


def _parse_models(raw: str) -> list[str]:
    values = [item.strip() for item in raw.split(",") if item.strip()]
    return values or list(DEFAULT_MODELS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS))
    parser.add_argument("--language", default="zh")
    parser.add_argument(
        "--device", default="cpu", choices=("cpu", "gpu", "auto"), help="audio.cpp 后端意图"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    samples = manifest.get("samples") if isinstance(manifest, dict) else manifest
    if not isinstance(samples, list) or not samples:
        raise SystemExit("清单缺少 samples")
    result = evaluate(
        samples,
        _parse_models(args.models),
        args.data_dir,
        language=args.language,
        device=args.device,
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
