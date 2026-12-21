"""ASR 引擎门面：audio.cpp（MOSS）与云端引擎（百炼 / OpenAI 兼容）。

旧本地 Python 转写引擎（faster-whisper / FunASR / Paraformer / SenseVoice /
Fun-ASR-Nano）已退役；本文件只做保留下来的引擎与公共工具 re-export。
"""

from __future__ import annotations

from dramaclip.engines.analysis import pause_split as pause_split
from dramaclip.engines.analysis.asr.audiocpp import (
    AudiocppAsrEngine as AudiocppAsrEngine,
)
from dramaclip.engines.analysis.asr.cloud import (
    DashscopeCloudAsrEngine as DashscopeCloudAsrEngine,
)
from dramaclip.engines.analysis.asr.common import (
    AsrEngine as AsrEngine,
)
from dramaclip.engines.analysis.asr.common import (
    simplify as simplify,
)
from dramaclip.engines.analysis.asr.openai_compat import (
    OpenaiCompatAsrEngine as OpenaiCompatAsrEngine,
)
from dramaclip.engines.analysis.diarize import (
    _assign_speakers as _assign_speakers,
)
from dramaclip.engines.analysis.diarize import (
    _speaker_label as _speaker_label,
)
from dramaclip.engines.analysis.diarize import (
    _spk_spans as _spk_spans,
)
