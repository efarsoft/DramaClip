import sys
from pathlib import Path

sys.path.insert(0, r"D:\PersonProjects\DramaClip\data\models\wemm-video-2b")
sys.path.insert(0, r"D:\PersonProjects\DramaClip\tools\wemm")

import ffmpeg_media  # noqa: E402

video = Path(r"D:\PersonProjects\DramaClip\data\outputs\44cdae516e5e4c049323f550d8845547\全职妈妈的逆风翻盘_raw_clip_0ef85c.mp4")
frames, info = ffmpeg_media.decode_video(video, fps=0.5, max_frames=14, total_pixels=900000)
print("frames", frames.shape, frames.dtype, "min/max", frames.min(), frames.max())
print("info", {k: v for k, v in info.items() if k != "frames_indices"})
print("indices", info["frames_indices"])

samples = ffmpeg_media.decode_audio(video)
print("audio", samples.shape, samples.dtype, "dur", round(len(samples) / 16000, 2),
      "rms", round(float((samples ** 2).mean() ** 0.5), 4))