import json
import tempfile
import unittest
from pathlib import Path

from reelboard_core.scanner import (
    clip_id_for,
    collect_video_files,
    load_transcript,
    parse_captions,
    parse_ffmpeg_info,
    parse_transcript_json,
    sample_times,
    strip_layout,
)


SAMPLE_FFMPEG_OUTPUT = """
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'clip.mp4':
  Metadata:
    major_brand     : isom
  Duration: 00:01:23.45, start: 0.000000, bitrate: 1234 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1280x720 [SAR 1:1 DAR 16:9], 1000 kb/s, 29.97 fps, 29.97 tbr, 30k tbn
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s
"""

ROTATED_FFMPEG_OUTPUT = """
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'vertical.mp4':
  Duration: 00:00:10.00, start: 0.000000, bitrate: 500 kb/s
  Stream #0:0[0x1](und): Video: hevc (Main), yuv420p(tv), 1920x1080, 30 fps, 30 tbr, 1k tbn
    Side data:
      displaymatrix: rotation of -90.00 degrees
"""

SRT_SAMPLE = """1
00:00:01,000 --> 00:00:03,500
<i>你好</i>
世界

2
00:00:04,000 --> 00:00:05,000
Hello
world
"""

VTT_SAMPLE = """WEBVTT

NOTE this is a comment
00:00:01.000 --> 00:00:02.500 align:start position:0%
Hello
world
"""


class FfmpegInfoTests(unittest.TestCase):
    def test_parse_basic_metadata(self):
        info = parse_ffmpeg_info(SAMPLE_FFMPEG_OUTPUT)
        self.assertAlmostEqual(info["duration"], 83.45)
        self.assertEqual((info["width"], info["height"]), (1280, 720))
        self.assertAlmostEqual(info["fps"], 29.97)
        self.assertTrue(info["has_audio"])
        self.assertIsNone(info["rotation"])

    def test_rotation_swaps_display_dimensions(self):
        info = parse_ffmpeg_info(ROTATED_FFMPEG_OUTPUT)
        self.assertEqual(info["rotation"], -90)
        self.assertEqual((info["width"], info["height"]), (1080, 1920))

    def test_missing_duration_is_none(self):
        info = parse_ffmpeg_info("Input #0\n  Stream #0:0: Video: h264, 640x360, 30 fps\n")
        self.assertIsNone(info["duration"])
        self.assertFalse(info["has_audio"])


class CaptionTests(unittest.TestCase):
    def test_parse_srt_joins_lines_and_strips_tags(self):
        segments = parse_captions(SRT_SAMPLE, "srt")
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]["text"], "你好世界")
        self.assertEqual(segments[1]["text"], "Hello world")
        self.assertAlmostEqual(segments[0]["start"], 1.0)
        self.assertAlmostEqual(segments[0]["end"], 3.5)

    def test_parse_vtt_ignores_header_and_cue_settings(self):
        segments = parse_captions(VTT_SAMPLE, "vtt")
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0]["text"], "Hello world")
        self.assertAlmostEqual(segments[0]["end"], 2.5)

    def test_parse_transcript_json(self):
        payload = {"segments": [{"start": 0.5, "end": 1.5, "text": "hello"}]}
        segments = parse_transcript_json(json.dumps(payload))
        self.assertEqual(segments, [{"start": 0.5, "end": 1.5, "text": "hello"}])
        self.assertEqual(parse_transcript_json("not json"), [])
        self.assertEqual(parse_transcript_json('{"segments": "bad"}'), [])


class StripLayoutTests(unittest.TestCase):
    def test_sample_times_are_centered(self):
        self.assertEqual(sample_times(10, 4), [1.25, 3.75, 6.25, 8.75])
        self.assertEqual(sample_times(0, 4), [])
        self.assertEqual(sample_times(10, 0), [])

    def test_layout_follows_orientation(self):
        landscape = strip_layout(60, 1920, 1080)
        self.assertEqual((landscape["frames"], landscape["cols"], landscape["rows"]), (12, 6, 2))
        self.assertEqual((landscape["cellWidth"], landscape["cellHeight"]), (320, 180))

        portrait = strip_layout(60, 1080, 1920)
        self.assertEqual((portrait["frames"], portrait["cols"], portrait["rows"]), (8, 8, 1))
        self.assertEqual((portrait["cellWidth"], portrait["cellHeight"]), (180, 320))

        square = strip_layout(60, 1000, 1000)
        self.assertEqual((square["frames"], square["cols"], square["rows"]), (12, 6, 2))
        self.assertEqual((square["cellWidth"], square["cellHeight"]), (240, 240))

    def test_clip_id_is_stable_12_hex(self):
        clip_id = clip_id_for("day1/clip one.mp4")
        self.assertEqual(clip_id, clip_id_for("day1/clip one.mp4"))
        self.assertEqual(len(clip_id), 12)
        self.assertNotEqual(clip_id, clip_id_for("day2/clip one.mp4"))


class TranscriptLoadingTests(unittest.TestCase):
    def test_sidecar_takes_precedence_and_generated_json_is_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            (data_dir / "transcripts").mkdir(parents=True)
            video = root / "clip.mp4"
            video.write_bytes(b"")
            sidecar = root / "clip.srt"
            sidecar.write_text(SRT_SAMPLE, encoding="utf-8")

            segments, source = load_transcript(root, video, data_dir, "abc123")
            self.assertEqual(source, "srt")
            self.assertEqual(segments[0]["text"], "你好世界")

            sidecar.unlink()
            generated = data_dir / "transcripts" / "abc123.json"
            generated.write_text(
                json.dumps({"segments": [{"start": 1, "end": 2, "text": "generated"}]}),
                encoding="utf-8",
            )
            segments, source = load_transcript(root, video, data_dir, "abc123")
            self.assertEqual(source, "whisper")
            self.assertEqual(segments[0]["text"], "generated")


class CollectFilesTests(unittest.TestCase):
    def test_collects_videos_recursively_and_skips_data_and_hidden(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "nested").mkdir()
            (root / "a.mp4").write_bytes(b"")
            (root / "nested" / "b.MOV").write_bytes(b"")
            (root / "notes.txt").write_text("hi", encoding="utf-8")
            (root / ".hidden.mp4").write_bytes(b"")
            (root / "nested" / ".hidden-dir").mkdir()
            (root / "nested" / ".hidden-dir" / "c.mp4").write_bytes(b"")
            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "d.mp4").write_bytes(b"")

            files = collect_video_files(root, data_dir)
            names = sorted(path.name for path in files)
            self.assertEqual(names, ["a.mp4", "b.MOV"])

            flat = collect_video_files(root, data_dir, recursive=False)
            self.assertEqual([path.name for path in flat], ["a.mp4"])


if __name__ == "__main__":
    unittest.main()
