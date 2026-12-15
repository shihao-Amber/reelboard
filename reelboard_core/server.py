"""Tiny local web server for ReelBoard.

Serves the static UI, the generated index/thumbnails, the original media
files (with HTTP Range support so <video> can seek) and a very small project
API used by the frontend to persist ``projects/current.json``.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK_SIZE = 1024 * 256
MAX_BODY_BYTES = 10 * 1024 * 1024

MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".mts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".srt": "text/plain; charset=utf-8",
    ".vtt": "text/vtt; charset=utf-8",
}


def safe_join(base: Path, relative: str) -> Path | None:
    """Resolve ``relative`` under ``base`` and refuse path traversal."""

    try:
        base_resolved = base.resolve()
        target = (base_resolved / relative).resolve()
        target.relative_to(base_resolved)
    except (OSError, ValueError):
        return None
    return target


def parse_range(value: str | None, size: int) -> tuple[int, int] | None:
    """Parse a single HTTP byte range.  Returns inclusive (start, end)."""

    if not value or size <= 0:
        return None
    match = RANGE_RE.match(value.strip())
    if not match:
        return None
    first, last = match.groups()
    if first == "" and last == "":
        return None
    if first == "":
        try:
            suffix = int(last)
        except ValueError:
            return None
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        end = size - 1
    else:
        try:
            start = int(first)
        except ValueError:
            return None
        if start >= size:
            return None
        if last == "":
            end = size - 1
        else:
            try:
                end = int(last)
            except ValueError:
                return None
            end = min(end, size - 1)
        if end < start:
            return None
    return start, end


def validate_project(payload: Any) -> str | None:
    """Return a human-readable error, or None when the project looks valid."""

    if not isinstance(payload, dict):
        return "项目必须是一个 JSON 对象"
    name = payload.get("name")
    if name is not None and not isinstance(name, str):
        return "name 必须是字符串"
    items = payload.get("items", [])
    if not isinstance(items, list):
        return "items 必须是数组"
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            return f"items[{index}] 必须是对象"
        if not isinstance(item.get("file"), str) or not item["file"]:
            return f"items[{index}].file 必须是非空字符串"
        if not isinstance(item.get("clipId"), str) or not item["clipId"]:
            return f"items[{index}].clipId 必须是非空字符串"
        start = item.get("in")
        end = item.get("out")
        for key, value in (("in", start), ("out", end)):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return f"items[{index}].{key} 必须是数字（秒）"
        if start < 0:
            return f"items[{index}].in 不能小于 0"
        if end <= start:
            return f"items[{index}] 的 out 必须大于 in"
    return None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ReelBoard/0.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        # Keep the console clean; the UI shows real errors.
        return

    # -- plumbing ---------------------------------------------------------

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def _not_found(self, message: str = "Not found") -> None:
        self._send_json({"error": message}, 404)

    def _serve_file(
        self,
        target: Path | None,
        *,
        allow_range: bool = False,
        cache_control: str = "no-cache",
    ) -> None:
        if target is None or not target.is_file():
            self._not_found()
            return
        try:
            size = target.stat().st_size
        except OSError:
            self._not_found()
            return
        suffix = target.suffix.lower()
        content_type = (
            MIME_OVERRIDES.get(suffix)
            or mimetypes.guess_type(target.name)[0]
            or "application/octet-stream"
        )

        status = 200
        start = 0
        end = size - 1
        range_header = self.headers.get("Range") if allow_range else None
        if range_header:
            parsed = parse_range(range_header, size)
            if parsed is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                return
            start, end = parsed
            status = 206

        length = end - start + 1 if size > 0 else 0
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes" if allow_range else "none")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command == "HEAD" or length <= 0:
            return

        try:
            with target.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            # The browser cancels range requests while seeking; that is normal.
            return

    # -- routing ----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)

        if path.startswith("/api/"):
            self._handle_api_get(path)
            return

        if path in ("", "/", "/index.html"):
            self._serve_file(self.web_dir / "index.html")
            return

        if path.startswith("/data/"):
            target = safe_join(self.data_dir, path[len("/data/") :])
            self._serve_file(target)
            return

        if path.startswith("/media/"):
            root = self.media_root_provider()
            if root is None:
                self._not_found("素材目录不可用，请重新运行 scan")
                return
            target = safe_join(root, path[len("/media/") :])
            self._serve_file(target, allow_range=True, cache_control="no-store")
            return

        if path == "/favicon.ico":
            icon = self.web_dir / "favicon.svg"
            self._serve_file(icon)
            return

        target = safe_join(self.web_dir, path.lstrip("/"))
        self._serve_file(target)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _handle_api_get(self, path: str) -> None:
        if path == "/api/health":
            self._send_json({"ok": True, "tool": "ReelBoard"})
            return

        if path == "/api/project":
            target = self.projects_dir / "current.json"
            if not target.is_file():
                self._not_found("no saved project")
                return
            self._serve_file(target, cache_control="no-store")
            return

        if path == "/api/info":
            info: dict[str, Any] = {
                "projectFile": "projects/current.json",
                "source": None,
                "clipCount": 0,
                "scannedAt": None,
            }
            target = self.data_dir / "index.json"
            if target.is_file():
                try:
                    index = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    index = {}
                info["source"] = index.get("source")
                info["clipCount"] = index.get("clipCount", 0)
                info["scannedAt"] = index.get("scannedAt")
                info["totalDuration"] = index.get("totalDuration")
            self._send_json(info)
            return

        self._not_found("unknown API endpoint")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path != "/api/project":
            self._not_found("unknown API endpoint")
            return

        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length or 0)
        except ValueError:
            self._send_json({"error": "invalid Content-Length"}, 400)
            return
        if length > MAX_BODY_BYTES:
            self._send_json({"error": "project file is too large"}, 413)
            return
        body = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json({"error": f"invalid JSON: {exc}"}, 400)
            return

        error = validate_project(payload)
        if error:
            self._send_json({"error": error}, 400)
            return

        try:
            self.project_lock.acquire()
            try:
                self.projects_dir.mkdir(parents=True, exist_ok=True)
                target = self.projects_dir / "current.json"
                temporary = self.projects_dir / ".current.json.tmp"
                temporary.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                os.replace(temporary, target)
            finally:
                self.project_lock.release()
        except OSError as exc:
            self._send_json({"error": f"cannot write project: {exc}"}, 500)
            return

        self._send_json({"ok": True, "items": len(payload.get("items", []))})

    # -- properties supplied by make_handler ------------------------------

    web_dir: Path
    data_dir: Path
    projects_dir: Path
    project_lock: threading.Lock
    media_root_provider: Callable[[], Path | None]


def make_handler(
    *,
    web_dir: Path,
    data_dir: Path,
    projects_dir: Path,
    media_root_provider: Callable[[], Path | None],
):
    """Create a handler class bound to the given directories."""

    lock = threading.Lock()

    class BoundHandler(_Handler):
        pass

    BoundHandler.web_dir = web_dir
    BoundHandler.data_dir = data_dir
    BoundHandler.projects_dir = projects_dir
    BoundHandler.project_lock = lock
    BoundHandler.media_root_provider = staticmethod(media_root_provider)
    return BoundHandler


def _media_root_from_index(data_dir: Path) -> Path | None:
    target = data_dir / "index.json"
    if not target.is_file():
        return None
    try:
        index = json.loads(target.read_text(encoding="utf-8"))
        source = index.get("source")
    except (OSError, json.JSONDecodeError):
        return None
    if not source:
        return None
    path = Path(source)
    return path if path.is_dir() else None


def create_server(
    *,
    data_dir: str | Path,
    projects_dir: str | Path | None = None,
    web_dir: str | Path | None = None,
    root: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    repo_root = Path(__file__).resolve().parent.parent
    data_path = Path(data_dir).expanduser().resolve()
    projects_path = (
        Path(projects_dir).expanduser().resolve()
        if projects_dir
        else repo_root / "projects"
    )
    web_path = Path(web_dir).expanduser().resolve() if web_dir else repo_root / "web"
    if not (web_path / "index.html").is_file():
        raise FileNotFoundError(f"找不到前端文件: {web_path / 'index.html'}")
    projects_path.mkdir(parents=True, exist_ok=True)

    explicit_root = Path(root).expanduser().resolve() if root else None

    def provider() -> Path | None:
        if explicit_root is not None:
            return explicit_root if explicit_root.is_dir() else None
        return _media_root_from_index(data_path)

    handler = make_handler(
        web_dir=web_path,
        data_dir=data_path,
        projects_dir=projects_path,
        media_root_provider=provider,
    )
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.reelboard_data_dir = data_path  # type: ignore[attr-defined]
    return server


def _port_in_use(host: str, port: int) -> bool:
    target = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.3)
            return probe.connect_ex((target, port)) == 0
    except OSError:
        return False


def serve(
    *,
    data_dir: str | Path,
    projects_dir: str | Path | None = None,
    web_dir: str | Path | None = None,
    root: str | Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    auto_port: bool = False,
    open_browser: bool = True,
    log: Callable[[str], None] = print,
) -> None:
    server = None
    chosen_port = port
    candidates = range(port, port + 12) if auto_port else [port]
    last_error: OSError | None = None
    for candidate in candidates:
        if _port_in_use(host, candidate):
            last_error = OSError(f"端口 {candidate} 已被占用")
            continue
        try:
            server = create_server(
                data_dir=data_dir,
                projects_dir=projects_dir,
                web_dir=web_dir,
                root=root,
                host=host,
                port=candidate,
            )
            chosen_port = candidate
            break
        except OSError as exc:
            last_error = exc
            continue
    if server is None:
        if auto_port:
            raise OSError(
                f"无法在 {host}:{port} 附近找到空闲端口，请用 --port 指定其他端口。"
            ) from last_error
        raise OSError(
            f"无法监听 {host}:{port}（端口可能被占用）。请换一个端口: --port {port + 1}"
        ) from last_error

    data_path = Path(data_dir).expanduser().resolve()
    index_path = data_path / "index.json"
    url = f"http://{host}:{chosen_port}/"
    log("")
    log(f"ReelBoard 已启动: {url}")
    if index_path.is_file():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            log(f"素材目录: {index.get('source')}")
            log(f"素材数量: {index.get('clipCount', 0)}")
        except (OSError, json.JSONDecodeError):
            pass
    else:
        log("还没有素材索引。请先运行: python reelboard.py scan \"素材目录\"")
    log("按 Ctrl+C 停止服务。")
    log("")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        log("\n已停止。")
    finally:
        server.server_close()
