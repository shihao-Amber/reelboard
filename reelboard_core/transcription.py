"""Optional local transcription via faster-whisper.

faster-whisper is *not* a required dependency.  The scanner only imports this
module when the user passes ``--whisper``.  Keeping it isolated means the core
tool still works with a bare Python install.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


INSTALL_HINT = (
    "未安装 faster-whisper。需要本地转写时请先执行:\n"
    "  pip install faster-whisper\n"
    "或直接使用已有字幕文件（.srt / .vtt / .json，放在视频同目录，同名即可）。"
)


def ensure_available() -> None:
    try:
        import faster_whisper  # noqa: F401
    except ImportError as exc:  # pragma: no cover - depends on optional package
        raise RuntimeError(INSTALL_HINT) from exc


def load_model(model_size: str = "small", *, device: str = "auto", compute_type: str = "int8"):
    """Load and return a faster-whisper model."""

    ensure_available()
    from faster_whisper import WhisperModel

    return WhisperModel(model_size, device=device, compute_type=compute_type)


def transcribe(
    model: Any,
    video_path: str | Path,
    *,
    language: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Transcribe a clip.  Returns (segments, detected_language)."""

    segments_iter, info = model.transcribe(
        str(video_path),
        language=language,
        vad_filter=True,
        beam_size=5,
    )
    segments: list[dict[str, Any]] = []
    for segment in segments_iter:
        text = (segment.text or "").strip()
        if not text:
            continue
        segments.append(
            {
                "start": round(float(segment.start), 3),
                "end": round(float(segment.end), 3),
                "text": text,
            }
        )
    return segments, getattr(info, "language", None)
