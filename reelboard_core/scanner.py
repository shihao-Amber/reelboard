"""Scan a footage folder into a browser-friendly index.

The scanner is intentionally stdlib-only.  It shells out to ffmpeg for
metadata, filmstrip thumbnails and waveform peaks, and writes everything the
web UI needs into ``data/index.json`` plus ``data/filmstrips/``.
"""

from __future__ import annotations

import array
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
    ".flv",
    ".wmv",
    ".mts",
    ".m2ts",
    ".vob",
    ".3gp",
    ".mpg",
    ".mpeg",
}

SKIP_DIRS = {".git", ".svn", "node_modules", "__pycache__", ".reelboard"}

INDEX_VERSION = 1

DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
SIZE_RE = re.compile(r"(?<![\w.])(\d{2,5})x(\d{2,5})(?![\w.])")
FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
TBR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*tbr")
ROTATE_RE = re.compile(
    r"rotation of (-?\d+(?:\.\d+)?) degrees|rotate\s*:\s*(-?\d+)", re.IGNORECASE
)
CAPTION_TS_RE = re.compile(
    r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*"
    r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
)
CJK_RE = re.compile(r"[\u3000-\u9fff\u3040-\u30ff\uff00-\uffef]")


class ScanError(RuntimeError):
    """Raised when scanning cannot start or produces no usable footage."""


# ---------------------------------------------------------------------------
# ffmpeg discovery
# ---------------------------------------------------------------------------


def _ffmpeg_candidates(explicit: str | None = None) -> Iterable[str]:
    if explicit:
        yield explicit
    for env_name in ("REELBOARD_FFMPEG", "FFMPEG"):
        value = os.environ.get(env_name)
        if value:
            yield value
    found = shutil.which("ffmpeg")
    if found:
        yield found

    repo_root = Path(__file__).resolve().parent.parent
    for rel in ("tools/ffmpeg.exe", "tools/bin/ffmpeg.exe", "bin/ffmpeg.exe", ".tools/ffmpeg.exe"):
        yield str(repo_root / rel)

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        jianying_apps = Path(local_app_data) / "JianyingPro" / "Apps"
        if jianying_apps.is_dir():
            # Highest version first.  Reusing the copy shipped with 剪映 saves a
            # download; if it is missing the user can always pass --ffmpeg.
            for exe in sorted(jianying_apps.glob("*/ffmpeg.exe"), reverse=True):
                yield str(exe)

    for path in (
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"/usr/bin/ffmpeg",
        r"/usr/local/bin/ffmpeg",
        r"/opt/homebrew/bin/ffmpeg",
    ):
        yield path


def find_ffmpeg(explicit: str | None = None) -> str:
    """Return the first usable ffmpeg executable, or raise ScanError."""

    for candidate in _ffmpeg_candidates(explicit):
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
        if candidate and shutil.which(candidate):
            return candidate
    raise ScanError(
        "找不到 ffmpeg。\n"
        "  1) 安装剪映专业版（ReelBoard 会自动复用其自带的 ffmpeg），或\n"
        "  2) 安装 ffmpeg 并加入 PATH，或\n"
        "  3) 用环境变量 REELBOARD_FFMPEG 或参数 --ffmpeg 指定 ffmpeg 路径。"
    )


def find_ffprobe(ffmpeg_path: str, explicit: str | None = None) -> str | None:
    """Find ffprobe if available.  ReelBoard falls back to parsing ffmpeg -i."""

    candidates = [explicit] if explicit else []
    sibling = Path(ffmpeg_path).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    candidates.append(str(sibling))
    candidates.append("ffprobe")
    for candidate in candidates:
        if not candidate:
            continue
        if Path(candidate).is_file():
            return str(Path(candidate))
        found = shutil.which(candidate)
        if found:
            return found
    return None


# ---------------------------------------------------------------------------
# Metadata probing
# ---------------------------------------------------------------------------


def parse_ffmpeg_info(text: str) -> dict[str, Any]:
    """Parse the stderr output of ``ffmpeg -hide_banner -i file``.

    This is the fallback path for environments (e.g. 剪映's bundled ffmpeg)
    where ffprobe is not available.
    """

    duration: float | None = None
    match = DURATION_RE.search(text)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    width = height = None
    fps: float | None = None
    has_audio = False
    rotation: int | None = None

    for line in text.splitlines():
        if "Audio:" in line:
            has_audio = True
        if "Video:" in line:
            if width is None:
                size = SIZE_RE.search(line)
                if size:
                    width, height = int(size.group(1)), int(size.group(2))
            if fps is None:
                rate = FPS_RE.search(line) or TBR_RE.search(line)
                if rate:
                    try:
                        fps = float(rate.group(1))
                    except ValueError:
                        pass
        rot = ROTATE_RE.search(line)
        if rot and rotation is None:
            try:
                rotation = int(round(float(rot.group(1) or rot.group(2))))
            except (TypeError, ValueError):
                pass

    if rotation is not None and abs(rotation) % 180 == 90 and width and height:
        width, height = height, width

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "has_audio": has_audio,
        "rotation": rotation,
    }


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_ratio(value: Any) -> float | None:
    if not value:
        return None
    text = str(value)
    if "/" in text:
        left, _, right = text.partition("/")
        numerator, denominator = _to_float(left), _to_float(right)
        if numerator is None or denominator in (None, 0):
            return None
        result = numerator / denominator
        return round(result, 4) if result > 0 else None
    result = _to_float(text)
    return round(result, 4) if result and result > 0 else None


def _probe_with_ffprobe(path: Path, ffprobe: str) -> dict[str, Any] | None:
    command = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError:
        return None

    streams = payload.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return None

    duration = _to_float((payload.get("format") or {}).get("duration"))
    if duration is None:
        duration = _to_float(video.get("duration"))
    if duration is None:
        for stream in streams:
            duration = duration or _to_float(stream.get("duration"))
    if duration is None:
        return None

    width = int(video.get("width") or 0) or None
    height = int(video.get("height") or 0) or None
    fps = _parse_ratio(video.get("avg_frame_rate")) or _parse_ratio(video.get("r_frame_rate"))

    rotation: int | None = None
    for side_data in video.get("side_data_list") or []:
        if "rotation" in side_data:
            value = _to_float(side_data.get("rotation"))
            if value is not None:
                rotation = int(round(value))
                break
    if rotation is None:
        tags = video.get("tags") or {}
        value = _to_float(tags.get("rotate"))
        if value is not None:
            rotation = int(round(value))
    if rotation is not None and abs(rotation) % 180 == 90 and width and height:
        width, height = height, width

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": fps,
        "has_audio": has_audio,
        "rotation": rotation,
    }


def _probe_with_ffmpeg(path: Path, ffmpeg: str) -> dict[str, Any] | None:
    command = [ffmpeg, "-hide_banner", "-i", str(path)]
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    info = parse_ffmpeg_info(completed.stderr or "")
    if not info["duration"] or not info["width"] or not info["height"]:
        return None
    return info


def probe_video(path: Path, ffmpeg: str, ffprobe: str | None = None) -> dict[str, Any] | None:
    if ffprobe:
        info = _probe_with_ffprobe(path, ffprobe)
        if info:
            return info
    return _probe_with_ffmpeg(path, ffmpeg)


# ---------------------------------------------------------------------------
# Filmstrip thumbnails
# ---------------------------------------------------------------------------


def strip_frame_count(duration: float) -> int:
    """Fallback frame count helper (kept for old callers and tests)."""

    if duration >= 8:
        return 12
    if duration >= 3:
        return 8
    return 4


def strip_layout(
    duration: float,
    width: int | None,
    height: int | None,
) -> dict[str, int]:
    """Choose a contact-sheet grid based on the clip's orientation.

    Landscape clips become a 6x2 grid of 16:9 cells, square-ish clips a 6x2
    grid of square cells and portrait clips a single row of 8 tall cells.
    All cells use a fixed size with letterboxing so one clip cannot make the
    card absurdly tall.
    """

    aspect = (float(width) / height) if width and height else 16.0 / 9.0
    if aspect < 0.8:
        frames, cols, rows, cell_w, cell_h = 8, 8, 1, 180, 320
    elif aspect >= 1.2:
        frames, cols, rows, cell_w, cell_h = 12, 6, 2, 320, 180
    else:
        frames, cols, rows, cell_w, cell_h = 12, 6, 2, 240, 240
    return {
        "frames": frames,
        "cols": cols,
        "rows": rows,
        "cellWidth": cell_w,
        "cellHeight": cell_h,
    }


def sample_times(duration: float, count: int) -> list[float]:
    """Evenly spaced sample timestamps at the centre of each strip cell."""

    if count <= 0 or duration <= 0:
        return []
    return [round(duration * (index + 0.5) / count, 3) for index in range(count)]


def _run_ffmpeg(command: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None


def make_filmstrip(
    ffmpeg: str,
    source: Path,
    output: Path,
    duration: float,
    *,
    width: int | None = None,
    height: int | None = None,
    timeout: float = 300,
) -> bool:
    """Create a contact-sheet grid for a clip.

    Each cell is a frame extracted at an evenly spaced timestamp.  Using
    ``-ss`` before ``-i`` for each input keeps long recordings fast: ffmpeg
    seeks instead of decoding the entire file.  A one-pass fps/tile fallback
    handles unusual files where one of the seeks yields no frame.
    """

    layout = strip_layout(duration, width, height)
    frames = layout["frames"]
    cols = layout["cols"]
    cell_w = layout["cellWidth"]
    cell_h = layout["cellHeight"]
    gap = 2
    times = sample_times(duration, frames)
    if not times:
        return False
    output.parent.mkdir(parents=True, exist_ok=True)

    base = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    command = list(base)
    for timestamp in times:
        command.extend(["-ss", f"{timestamp:.3f}", "-i", str(source)])

    filters: list[str] = []
    labels: list[str] = []
    scale = (
        f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
        f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
    )
    for index in range(frames):
        filters.append(f"[{index}:v]{scale}[v{index}]")
        labels.append(f"[v{index}]")
    positions = []
    for index in range(frames):
        column = index % cols
        row = index // cols
        positions.append(f"{column * (cell_w + gap)}_{row * (cell_h + gap)}")
    filters.append(
        "".join(labels)
        + f"xstack=inputs={frames}:layout={'|'.join(positions)}:fill=black[out]"
    )
    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[out]",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(output),
        ]
    )

    first = _run_ffmpeg(command, timeout)
    if first is not None and first.returncode == 0 and output.is_file() and output.stat().st_size > 0:
        return True

    try:
        output.unlink()
    except OSError:
        pass

    fps = frames / max(duration, 0.1)
    fallback = base + [
        "-i",
        str(source),
        "-an",
        "-vf",
        (
            f"fps={fps:.6f},"
            f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
            f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,"
            f"tile={cols}x{layout['rows']}"
        ),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(output),
    ]
    second = _run_ffmpeg(fallback, min(timeout, 300))
    return (
        second is not None
        and second.returncode == 0
        and output.is_file()
        and output.stat().st_size > 0
    )


# ---------------------------------------------------------------------------
# Waveform peaks
# ---------------------------------------------------------------------------


def extract_peaks(
    ffmpeg: str,
    source: Path,
    *,
    buckets: int = 160,
    sample_rate: int = 4000,
    timeout: float = 900,
) -> list[float]:
    """Return normalised peak amplitudes (0..1) for the clip's audio track."""

    command = [
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "-",
    ]
    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []

    raw = completed.stdout or b""
    usable = len(raw) - (len(raw) % 2)
    if usable <= 0:
        return []

    samples = array.array("h")
    samples.frombytes(raw[:usable])
    if sys.byteorder == "big":
        samples.byteswap()
    total = len(samples)
    if total == 0:
        return []

    count = min(buckets, total)
    step = total / count
    peaks: list[float] = []
    overall = 0.0
    for index in range(count):
        start = int(index * step)
        end = min(total, max(start + 1, int((index + 1) * step)))
        chunk = samples[start:end]
        if len(chunk) == 0:
            peaks.append(0.0)
            continue
        peak = max(abs(max(chunk)), abs(min(chunk))) / 32768.0
        overall = max(overall, peak)
        peaks.append(peak)

    if overall <= 0:
        return [0.0] * len(peaks)
    return [round(min(1.0, peak / overall), 4) for peak in peaks]


# ---------------------------------------------------------------------------
# Captions / transcripts
# ---------------------------------------------------------------------------


def _caption_seconds(hours: str | None, minutes: str, seconds: str, millis: str) -> float:
    return (
        int(hours or 0) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis.ljust(3, "0")[:3]) / 1000.0
    )


def _clean_caption_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\\[^}]*\}", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _join_caption_lines(parts: list[str]) -> str:
    joined = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not joined:
            joined = part
        elif CJK_RE.search(joined[-1]) or CJK_RE.search(part[0]):
            joined += part
        else:
            joined += " " + part
    return joined


def parse_captions(text: str, kind: str = "srt") -> list[dict[str, Any]]:
    """Parse SRT or WebVTT text into ``[{start, end, text}]`` segments."""

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments: list[dict[str, Any]] = []
    current: tuple[float, float] | None = None
    buffer: list[str] = []

    def flush() -> None:
        nonlocal current, buffer
        if current and buffer:
            cleaned = [
                _clean_caption_text(re.sub(r"<[^>]+>", "", line))
                for line in buffer
            ]
            joined = _join_caption_lines([line for line in cleaned if line])
            if joined:
                segments.append(
                    {
                        "start": round(current[0], 3),
                        "end": round(current[1], 3),
                        "text": joined,
                    }
                )
        current = None
        buffer = []

    for raw_line in lines:
        line = raw_line.replace("\ufeff", "").rstrip()
        match = CAPTION_TS_RE.search(line)
        if match:
            flush()
            hours_a, minutes_a, seconds_a, millis_a, hours_b, minutes_b, seconds_b, millis_b = match.groups()
            start = _caption_seconds(hours_a, minutes_a, seconds_a, millis_a)
            end = _caption_seconds(hours_b, minutes_b, seconds_b, millis_b)
            if end > start:
                current = (start, end)
            continue
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        if current is None:
            # SRT cue numbers and VTT header junk.
            continue
        if kind == "srt" and stripped.isdigit() and not buffer:
            continue
        buffer.append(stripped)
    flush()
    return segments


def parse_transcript_json(text: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(payload, dict):
        for key in ("segments", "transcript", "items", "cues"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            payload = []
    if not isinstance(payload, list):
        return []

    segments: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        raw_text = item.get("text", item.get("content", ""))
        text_value = _clean_caption_text(str(raw_text or ""))
        start = _to_float(item.get("start"))
        end = _to_float(item.get("end"))
        if not text_value or start is None or end is None or end <= start:
            continue
        segments.append({"start": round(start, 3), "end": round(end, 3), "text": text_value})
    return segments


def parse_transcript_text(text: str, suffix: str) -> list[dict[str, Any]]:
    suffix = suffix.lower()
    if suffix == ".json":
        return parse_transcript_json(text)
    return parse_captions(text, "vtt" if suffix == ".vtt" else "srt")


def load_transcript(
    source_root: Path,
    video_path: Path,
    data_dir: Path,
    clip_id: str,
) -> tuple[list[dict[str, Any]], str | None]:
    """Prefer a sidecar caption file next to the video, then generated JSON."""

    for suffix in (".srt", ".vtt", ".json"):
        candidate = video_path.with_suffix(suffix)
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            segments = parse_transcript_text(text, suffix)
            if segments:
                return segments, suffix.lstrip(".")

    generated = data_dir / "transcripts" / f"{clip_id}.json"
    if generated.is_file():
        try:
            text = generated.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            text = ""
        segments = parse_transcript_json(text)
        if segments:
            return segments, "whisper"
    return [], None


# ---------------------------------------------------------------------------
# File collection and scan
# ---------------------------------------------------------------------------


def collect_video_files(
    source: Path,
    data_dir: Path | None = None,
    *,
    recursive: bool = True,
) -> list[Path]:
    source = source.resolve()
    data_resolved = data_dir.resolve() if data_dir else None
    results: list[Path] = []

    if recursive:
        for dirpath, dirnames, filenames in os.walk(source):
            current = Path(dirpath)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in SKIP_DIRS
                and not name.startswith(".")
                and (data_resolved is None or (current / name).resolve() != data_resolved)
            )
            for filename in filenames:
                if filename.startswith("."):
                    continue
                path = current / filename
                if path.suffix.lower() in VIDEO_EXTENSIONS:
                    results.append(path)
    else:
        for path in source.iterdir():
            if (
                path.is_file()
                and not path.name.startswith(".")
                and path.suffix.lower() in VIDEO_EXTENSIONS
            ):
                results.append(path)

    def sort_key(path: Path) -> tuple[float, str]:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return (-mtime, path.name.lower())

    results.sort(key=sort_key)
    return results


def clip_id_for(relative_path: str) -> str:
    return hashlib.sha1(relative_path.encode("utf-8")).hexdigest()[:12]


def _load_old_index(data_dir: Path) -> dict[str, dict[str, Any]]:
    index_path = data_dir / "index.json"
    if not index_path.is_file():
        return {}
    try:
        payload = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    old: dict[str, dict[str, Any]] = {}
    for clip in payload.get("clips", []):
        if isinstance(clip, dict) and clip.get("file"):
            old[clip["file"]] = clip
    return old


def _write_index(data_dir: Path, index: dict[str, Any]) -> None:
    target = data_dir / "index.json"
    temporary = data_dir / ".index.json.tmp"
    temporary.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)


def scan(
    source: str | Path,
    data_dir: str | Path,
    *,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
    workers: int = 4,
    waveform: bool = True,
    recursive: bool = True,
    force: bool = False,
    whisper_model: str | None = None,
    language: str | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Scan ``source`` and write ``data/index.json``."""

    source_path = Path(source).expanduser().resolve()
    data_path = Path(data_dir).expanduser().resolve()
    if not source_path.is_dir():
        raise ScanError(f"素材目录不存在: {source_path}")

    if whisper_model:
        from .transcription import ensure_available

        try:
            ensure_available()
        except RuntimeError as exc:
            raise ScanError(str(exc)) from exc

    ffmpeg_exe = find_ffmpeg(ffmpeg)
    ffprobe_exe = find_ffprobe(ffmpeg_exe, ffprobe) if ffprobe is None else ffprobe
    if ffprobe_exe and not Path(ffprobe_exe).is_file() and not shutil.which(ffprobe_exe):
        ffprobe_exe = None

    film_dir = data_path / "filmstrips"
    transcript_dir = data_path / "transcripts"
    film_dir.mkdir(parents=True, exist_ok=True)
    transcript_dir.mkdir(parents=True, exist_ok=True)

    files = collect_video_files(source_path, data_path, recursive=recursive)
    if not files:
        supported = " ".join(sorted(VIDEO_EXTENSIONS))
        raise ScanError(f"目录里没有找到视频文件: {source_path}\n支持的格式: {supported}")

    log(f"素材目录: {source_path}")
    log(f"ffmpeg: {ffmpeg_exe}")
    log(f"ffprobe: {ffprobe_exe or '不可用，改用 ffmpeg -i 解析'}")
    log(f"找到 {len(files)} 个视频文件，开始扫描 (workers={workers})")

    old_index = _load_old_index(data_path)
    lock = threading.Lock()
    done = 0

    def process(path: Path) -> tuple[dict[str, Any] | None, str | None]:
        nonlocal done
        relative = path.relative_to(source_path).as_posix()
        clip_id = clip_id_for(relative)
        try:
            stat = path.stat()
            size = stat.st_size
            mtime = stat.st_mtime
            old = old_index.get(relative)
            reuse = False
            if not force and old and old.get("id") == clip_id:
                try:
                    reuse = (
                        int(old.get("size", -1)) == size
                        and abs(float(old.get("mtime", 0)) - mtime) < 1e-6
                        and bool(old.get("filmstrip"))
                        and (data_path / str(old["filmstrip"])).is_file()
                        and (not waveform or isinstance(old.get("peaks"), list))
                        and "duration" in old
                        and old.get("stripCols")
                        and old.get("stripRows")
                    )
                except (TypeError, ValueError):
                    reuse = False

            warning: str | None = None
            if reuse:
                duration = float(old["duration"])
                width = old.get("width")
                height = old.get("height")
                fps = old.get("fps")
                has_audio = bool(old.get("hasAudio", False))
                strip = old.get("filmstrip")
                layout = strip_layout(duration, width, height)
                strip_frames = int(old.get("stripFrames") or layout["frames"])
                strip_cols = int(old.get("stripCols") or layout["cols"])
                strip_rows = int(old.get("stripRows") or layout["rows"])
                peaks = old.get("peaks") if waveform else []
                peaks = peaks if isinstance(peaks, list) else []
            else:
                info = probe_video(path, ffmpeg_exe, ffprobe_exe)
                if not info or not info.get("duration"):
                    return None, "无法读取视频信息（可能不是有效的视频文件）"
                duration = round(float(info["duration"]), 3)
                width = info.get("width")
                height = info.get("height")
                fps = info.get("fps")
                has_audio = bool(info.get("has_audio"))
                layout = strip_layout(duration, width, height)
                strip_frames = layout["frames"]
                strip_cols = layout["cols"]
                strip_rows = layout["rows"]
                strip_name = f"{clip_id}.jpg"
                strip_path = film_dir / strip_name
                strip = f"filmstrips/{strip_name}"
                try:
                    ok = make_filmstrip(
                        ffmpeg_exe,
                        path,
                        strip_path,
                        duration,
                        width=width,
                        height=height,
                    )
                except Exception as exc:  # noqa: BLE001 - keep scanning other clips
                    ok = False
                    warning = f"生成缩略图异常: {exc}"
                if not ok:
                    strip = None
                    warning = warning or "生成缩略图失败"
                peaks = []
                if waveform and has_audio:
                    try:
                        peaks = extract_peaks(ffmpeg_exe, path)
                    except Exception as exc:  # noqa: BLE001
                        peaks = []
                        warning = (warning + "；" if warning else "") + f"生成波形异常: {exc}"

            transcript, transcript_source = load_transcript(
                source_path, path, data_path, clip_id
            )
            clip = {
                "id": clip_id,
                "file": relative,
                "name": path.name,
                "duration": duration,
                "width": width,
                "height": height,
                "fps": fps,
                "size": size,
                "mtime": mtime,
                "hasAudio": has_audio,
                "filmstrip": strip,
                "stripFrames": strip_frames,
                "stripCols": strip_cols,
                "stripRows": strip_rows,
                "peaks": peaks,
                "transcript": transcript,
                "transcriptSource": transcript_source,
            }
            with lock:
                done += 1
                suffix = f"  [警告: {warning}]" if warning else ""
                log(f"[{done}/{len(files)}] {relative}  ({duration:.1f}s){suffix}")
            return clip, None
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the scan
            with lock:
                done += 1
                log(f"[{done}/{len(files)}] 跳过 {relative}: {exc}")
            return None, str(exc)

    results: list[tuple[dict[str, Any], str | None]] = []
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        for clip, error in pool.map(process, files):
            if clip is not None:
                results.append((clip, error))

    clips = [clip for clip, _warning in results]

    if whisper_model:
        from .transcription import load_model, transcribe

        log(f"加载 Whisper 模型: {whisper_model}（首次使用会下载模型）")
        try:
            model = load_model(whisper_model)
        except Exception as exc:  # noqa: BLE001
            raise ScanError(f"加载 Whisper 模型失败: {exc}") from exc
        total_missing = sum(1 for clip in clips if not clip.get("transcript"))
        if total_missing:
            log(f"开始转写 {total_missing} 条素材…")
        for position, clip in enumerate(clips, start=1):
            if clip.get("transcript"):
                continue
            video_path = source_path / clip["file"]
            log(f"[转写 {position}/{total_missing}] {clip['file']}")
            try:
                segments, detected_language = transcribe(model, video_path, language=language)
            except Exception as exc:  # noqa: BLE001
                log(f"  转写失败: {exc}")
                continue
            if not segments:
                continue
            target = transcript_dir / f"{clip['id']}.json"
            payload = {
                "segments": segments,
                "language": detected_language,
                "model": whisper_model,
                "createdAt": datetime.now().isoformat(timespec="seconds"),
            }
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            clip["transcript"] = segments
            clip["transcriptSource"] = "whisper"

    # Drop thumbnails for clips that disappeared since the last scan.
    keep_strips = {Path(clip["filmstrip"]).name for clip in clips if clip.get("filmstrip")}
    for stale in film_dir.glob("*.jpg"):
        if stale.name not in keep_strips:
            try:
                stale.unlink()
            except OSError:
                pass

    total_duration = round(sum(float(clip["duration"]) for clip in clips), 3)
    index = {
        "version": INDEX_VERSION,
        "tool": "ReelBoard",
        "scannedAt": datetime.now().isoformat(timespec="seconds"),
        "source": str(source_path),
        "ffmpeg": ffmpeg_exe,
        "clipCount": len(clips),
        "totalDuration": total_duration,
        "clips": clips,
    }
    _write_index(data_path, index)
    log(f"索引已写入: {data_path / 'index.json'}")
    log(f"共 {len(clips)} 条素材，总时长 {total_duration:.1f}s")
    return index
