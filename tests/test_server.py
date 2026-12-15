import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from reelboard_core.server import create_server, parse_range, safe_join, validate_project


def json_request(url, method="GET", payload=None, headers=None):
    data = None
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, method=method, data=data, headers=request_headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


class RangeTests(unittest.TestCase):
    def test_range_variants(self):
        self.assertEqual(parse_range("bytes=0-99", 1000), (0, 99))
        self.assertEqual(parse_range("bytes=500-", 1000), (500, 999))
        self.assertEqual(parse_range("bytes=-100", 1000), (900, 999))
        self.assertEqual(parse_range("bytes=900-2000", 1000), (900, 999))
        self.assertIsNone(parse_range("bytes=2000-", 1000))
        self.assertIsNone(parse_range("bytes=10-5", 1000))
        self.assertIsNone(parse_range("bytes=abc", 1000))
        self.assertIsNone(parse_range("bytes=0-1,3-4", 1000))
        self.assertIsNone(parse_range("bytes=-", 1000))
        self.assertIsNone(parse_range("bytes=0-", 0))


class SafeJoinTests(unittest.TestCase):
    def test_blocks_traversal_and_absolute_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "base"
            base.mkdir()
            (base / "clip.mp4").write_bytes(b"data")
            (base / "sub").mkdir()
            (base / "sub" / "clip.mp4").write_bytes(b"data")

            self.assertEqual(safe_join(base, "clip.mp4"), (base / "clip.mp4").resolve())
            self.assertEqual(safe_join(base, "sub/../clip.mp4"), (base / "clip.mp4").resolve())
            self.assertIsNone(safe_join(base, "../secret.txt"))
            self.assertIsNone(safe_join(base, str(base.parent)))
            if os.name == "nt":
                self.assertIsNone(safe_join(base, "..\\secret.txt"))


class ProjectValidationTests(unittest.TestCase):
    def test_valid_project(self):
        payload = {
            "version": 1,
            "name": "demo",
            "items": [{"clipId": "abc", "file": "a.mp4", "in": 0, "out": 1.5}],
        }
        self.assertIsNone(validate_project(payload))

    def test_invalid_projects(self):
        self.assertIsNotNone(validate_project([]))
        self.assertIsNotNone(validate_project({"items": "not-a-list"}))
        self.assertIsNotNone(validate_project({"items": ["not-an-object"]}))
        self.assertIsNotNone(
            validate_project({"items": [{"clipId": "abc", "file": "a.mp4", "in": 2, "out": 1}]})
        )
        self.assertIsNotNone(
            validate_project({"items": [{"clipId": "", "file": "a.mp4", "in": 0, "out": 1}]})
        )
        self.assertIsNotNone(
            validate_project({"items": [{"clipId": "abc", "file": "a.mp4", "in": "0", "out": 1}]})
        )


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.root = root
        self.media_dir = root / "media"
        self.media_dir.mkdir()
        self.media_bytes = bytes(range(256)) * 8
        (self.media_dir / "clip one.mp4").write_bytes(self.media_bytes)
        self.data_dir = root / "data"
        self.data_dir.mkdir()
        (self.data_dir / "filmstrips").mkdir()
        (self.data_dir / "filmstrips" / "thumb.jpg").write_bytes(b"jpeg-bytes")
        index = {
            "version": 1,
            "source": str(self.media_dir),
            "clipCount": 1,
            "clips": [
                {
                    "id": "abc123",
                    "file": "clip one.mp4",
                    "name": "clip one.mp4",
                    "duration": 10.0,
                    "filmstrip": "filmstrips/thumb.jpg",
                    "peaks": [0.1, 0.5, 1.0],
                    "transcript": [],
                }
            ],
        }
        (self.data_dir / "index.json").write_text(json.dumps(index), encoding="utf-8")
        self.projects_dir = root / "projects"
        self.server = create_server(
            data_dir=self.data_dir,
            projects_dir=self.projects_dir,
            host="127.0.0.1",
            port=0,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def test_static_index_and_data(self):
        status, headers, body = json_request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("ReelBoard", body.decode("utf-8"))
        self.assertIn("text/html", headers["Content-Type"])

        status, headers, body = json_request(self.base + "/data/index.json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["clips"][0]["id"], "abc123")
        self.assertIn("application/json", headers["Content-Type"])

    def test_media_range_and_head(self):
        url = self.base + "/media/clip%20one.mp4"
        status, headers, body = json_request(url, headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(body, self.media_bytes[10:20])
        self.assertEqual(headers["Content-Range"], f"bytes 10-19/{len(self.media_bytes)}")
        self.assertEqual(headers["Accept-Ranges"], "bytes")

        status, headers, body = json_request(url, method="HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(int(headers["Content-Length"]), len(self.media_bytes))
        self.assertEqual(body, b"")

    def test_traversal_is_rejected(self):
        status, _headers, _body = json_request(self.base + "/media/..%2f..%2fWindows%2fwin.ini")
        self.assertEqual(status, 404)
        status, _headers, _body = json_request(self.base + "/data/../index.json")
        self.assertEqual(status, 404)

    def test_project_round_trip_and_validation(self):
        payload = {
            "version": 1,
            "name": "demo",
            "items": [{"clipId": "abc123", "file": "clip one.mp4", "name": "clip one.mp4", "in": 1, "out": 2.5}],
        }
        status, _headers, body = json_request(self.base + "/api/project", "POST", payload)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

        status, _headers, body = json_request(self.base + "/api/project")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"][0]["out"], 2.5)
        saved = json.loads((self.projects_dir / "current.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["name"], "demo")

        bad = {"items": [{"clipId": "abc", "file": "a.mp4", "in": 5, "out": 1}]}
        status, _headers, _body = json_request(self.base + "/api/project", "POST", bad)
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
