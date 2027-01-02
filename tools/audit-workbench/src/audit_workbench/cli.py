"""audit-workbench 的命令行入口。

    python3 -m audit_workbench --host 127.0.0.1 --port 8765 --runs workbench-runs
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
from typing import Optional, Sequence

from . import __version__
from .server import create_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit-workbench",
        description="本地审计工作台：上传序时账 / 科目余额表 → 检查 / 闸门 → 出底稿",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，只本机可访问）")
    parser.add_argument("--port", type=int, default=8765, help="端口（默认 8765）")
    parser.add_argument("--runs", default="workbench-runs", help="运行目录（默认 ./workbench-runs）")
    parser.add_argument("--max-upload", type=int, default=300 * 1024 * 1024,
                        help="单次请求上限字节（默认 300 MB）")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        server = create_server(args.host, args.port, args.runs, max_upload=args.max_upload)
    except OSError as exc:
        print("audit-workbench: 起不了服务：%s（端口 %d 可能被占，换 --port）" % (exc, args.port),
              file=sys.stderr)
        return 2

    url = "http://%s:%d/" % (args.host, args.port)
    print("audit-workbench %s 已启动" % __version__)
    print("  打开：%s" % url)
    print("  数据只在本机（%s）；Ctrl-C 停止" % args.runs)
    print("  没有 openpyxl 的话：python3 -m pip install openpyxl")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\naudit-workbench: 停止")
        return 0
    finally:
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
