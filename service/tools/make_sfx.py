"""生成随包转场音效（0.2.8 E2）：`resources/sfx/{whoosh,ding}.wav`。

**为什么自己合成而不是找 CC0 素材**：方案写的是「只用 CC0，随包 <1MB，许可登记进
docs/third-party」。自己合成满足同一条底线且更彻底——没有第三方权利可登记，
也就不存在「素材来源忘了记」的风险；两段各 ~120KB，随包体积可以忽略。

两段的做法都是「听得见但不抢戏」：

- whoosh：白噪声切成低/高两段，低段先响后收、高段后起再收，合起来是一次「呼——」。
  噪声没有音高，落在任何调性的 BGM 里都不打架。
- ding：1.2kHz 正弦 + 二次谐波，指数衰减，只在金句/CTA 出现处响一次。

响度在生成时就落到床锚附近（−26 LUFS）：混音层不再做增益，也就没有音量滑杆。

用法（生成一次即可，产物进仓）：

    python service/tools/make_sfx.py
"""

from __future__ import annotations

from pathlib import Path

from dramaclip.infra.ffmpeg import runner

#: 音效落盘目标响度：床锚 −28 LUFS 再高 2 LU——要能听出来，但不许盖住人声。
TARGET_LUFS = -26.0
_RATE = 48000


def _loudnorm() -> str:
    return f"loudnorm=I={TARGET_LUFS}:TP=-3:LRA=7"


def whoosh_graph() -> str:
    """低段起、高段落：一次 1.2s 的「呼——」。"""
    return (
        "anoisesrc=color=white:amplitude=0.6:duration=1.2,"
        "highpass=f=180,asplit=2[lo][hi];"
        "[lo]lowpass=f=1100,afade=t=in:st=0:d=0.30,afade=t=out:st=0.55:d=0.55[low];"
        "[hi]highpass=f=2400,afade=t=in:st=0.42:d=0.48,afade=t=out:st=1.02:d=0.18[high];"
        "[low][high]amix=inputs=2:normalize=0,"
        "afade=t=in:st=0:d=0.04,afade=t=out:st=1.10:d=0.10,"
        f"aformat=channel_layouts=stereo,{_loudnorm()}"
    )


def ding_graph() -> str:
    """1.2kHz 加二次谐波，指数衰减；尾音留 0.4s。"""
    return (
        "sine=frequency=1200:sample_rate=48000:duration=1.4,"
        "aeval='0.72*sin(2*PI*1200*t)+0.28*sin(2*PI*2400*t)':c=stereo,"
        "afade=t=in:st=0:d=0.004,afade=t=out:st=0.9:d=0.45,"
        f"aformat=channel_layouts=stereo,{_loudnorm()}"
    )


def _render(name: str, graph: str, out_dir: Path) -> Path:
    out = out_dir / f"{name}.wav"
    runner.run(
        [
            "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-filter_complex", graph,
            "-t", "1.5", "-ar", str(_RATE), "-c:a", "pcm_s16le",
            str(out),
        ],
        timeout_s=120,
    )
    return out


def main() -> int:
    out_dir = Path(__file__).resolve().parents[2] / "resources" / "sfx"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, graph in (("whoosh", whoosh_graph()), ("ding", ding_graph())):
        out = _render(name, graph, out_dir)
        print(f"{out.name}  {out.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
