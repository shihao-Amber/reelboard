#!/usr/bin/env python3
"""ReelBoard command line entry point.

Examples:
    python reelboard.py scan "D:\\Footage"
    python reelboard.py serve
    python reelboard.py run "D:\\Footage" --port 8765
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from reelboard_core import __version__  # noqa: E402
from reelboard_core.scanner import ScanError, scan  # noqa: E402
from reelboard_core.server import serve  # noqa: E402

DEFAULT_DATA = str(REPO_ROOT / "data")
DEFAULT_PROJECTS = str(REPO_ROOT / "projects")


def _add_scan_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source", help="素材文件夹路径（会递归扫描子文件夹）")
    parser.add_argument(
        "--data",
        default=DEFAULT_DATA,
        help="索引、缩略图等生成数据的目录（默认 ./data）",
    )
    parser.add_argument("--ffmpeg", help="指定 ffmpeg 可执行文件路径")
    parser.add_argument("--ffprobe", help="指定 ffprobe 可执行文件路径")
    parser.add_argument("--workers", type=int, default=4, help="并行处理的素材数（默认 4）")
    parser.add_argument("--no-waveform", action="store_true", help="不生成音频波形")
    parser.add_argument("--no-recursive", action="store_true", help="只扫描当前文件夹，不进子目录")
    parser.add_argument("--force", action="store_true", help="忽略缓存，全部重新处理")
    parser.add_argument(
        "--whisper",
        metavar="MODEL",
        help="用 faster-whisper 本地转写（如 tiny / base / small / medium），需先 pip install faster-whisper",
    )
    parser.add_argument("--language", help="转写语言（如 zh / en；不填则自动检测）")


def _add_serve_args(parser: argparse.ArgumentParser, *, include_data: bool = True) -> None:
    if include_data:
        parser.add_argument("--data", default=DEFAULT_DATA, help="索引目录（默认 ./data）")
    parser.add_argument(
        "--projects",
        default=DEFAULT_PROJECTS,
        help="项目文件目录（默认 ./projects）",
    )
    parser.add_argument("--root", help="覆盖素材根目录（默认使用 index.json 中记录的原目录）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="端口（默认 8765；未指定时若被占用会自动向后尝试）",
    )
    parser.add_argument("--no-open", action="store_true", help="启动后不要自动打开浏览器")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reelboard",
        description="ReelBoard · 把一堆视频变成可视化的素材库和可执行的粗剪时间线",
    )
    parser.add_argument("--version", action="version", version=f"ReelBoard {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_scan = sub.add_parser("scan", help="扫描素材目录，生成索引、缩略图和波形")
    _add_scan_args(p_scan)

    p_serve = sub.add_parser("serve", help="启动本地页面")
    _add_serve_args(p_serve)

    p_run = sub.add_parser("run", help="扫描并立即启动页面（推荐）")
    _add_scan_args(p_run)
    _add_serve_args(p_run, include_data=False)

    return parser


def _scan_kwargs(args: argparse.Namespace) -> dict:
    return {
        "ffmpeg": args.ffmpeg,
        "ffprobe": args.ffprobe,
        "workers": args.workers,
        "waveform": not args.no_waveform,
        "recursive": not args.no_recursive,
        "force": args.force,
        "whisper_model": args.whisper,
        "language": args.language,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    if args.command in ("scan", "run"):
        try:
            scan(args.source, args.data, **_scan_kwargs(args))
        except ScanError as exc:
            print(f"\n错误: {exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            print("\n已取消。", file=sys.stderr)
            return 130

        if args.command == "scan":
            print()
            print("下一步: 启动页面")
            if Path(args.data).resolve() == Path(DEFAULT_DATA).resolve():
                print("  python reelboard.py serve")
            else:
                print(f'  python reelboard.py serve --data "{args.data}"')
            return 0

    if args.command in ("serve", "run"):
        try:
            serve(
                data_dir=args.data,
                projects_dir=args.projects,
                root=args.root,
                host=args.host,
                port=args.port if args.port is not None else 8765,
                auto_port=args.port is None,
                open_browser=not args.no_open,
            )
        except OSError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        except FileNotFoundError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace", line_buffering=True)  # type: ignore[attr-defined]
        sys.stderr.reconfigure(errors="replace", line_buffering=True)  # type: ignore[attr-defined]
    except Exception:
        pass
    raise SystemExit(main())
