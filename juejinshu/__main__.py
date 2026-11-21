"""CLI 入口：`run`（默认，桌面容器）/ `serve --port 0`（只起内核）。

`serve` 是门与调试用的入口（`analysis/uiapp.py` 起的就是它）：
读 `JJS_PORT` / `JJS_READY_FILE`，把实际端口写进 ready 文件。
"""
from __future__ import annotations

import argparse
import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="juejinshu", description="掘金鼠双盲测试")
    parser.add_argument("command", nargs="?", default="run", choices=("run", "serve"))
    parser.add_argument("--port", type=int, default=None, help="内核端口，0=随机（默认）")
    parser.add_argument("--no-browser", action="store_true", help="只起内核，不开窗口")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    if args.command == "serve":
        from .kernel.server import serve

        return serve(port=args.port)

    from .launcher import run

    return run(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    sys.exit(main())
