"""store 命令行（最小可用）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .core import Store, StoreError


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="shenji-store", description="账本数据仓库：本机 SQLite，版本可回溯"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化 / 打开一个客户库").add_argument("path")

    pv = sub.add_parser("versions", help="列版本")
    pv.add_argument("path")

    pc = sub.add_parser("current", help="看当前版本")
    pc.add_argument("path")

    pi = sub.add_parser("import-json", help="从 JSON 导入 entries 并建基线版本")
    pi.add_argument("path")
    pi.add_argument("--file", required=True, help="JSON：{client, period, source_file, entries:[...]}")

    pr = sub.add_parser("rollback", help="回滚指针到某版本（留痕，不删历史）")
    pr.add_argument("path")
    pr.add_argument("version")

    args = p.parse_args(argv)
    try:
        if args.cmd == "init":
            Store.open(args.path)
            print("ok %s" % args.path)
        elif args.cmd == "versions":
            s = Store.open(args.path)
            for v in s.list_versions():
                print(
                    "%s  %s  %s  %s"
                    % (v["version_id"], v["what_changed"], v["created_at"], v.get("note") or "")
                )
        elif args.cmd == "current":
            s = Store.open(args.path)
            print(s.current_version() or "(无)")
        elif args.cmd == "import-json":
            data = json.loads(Path(args.file).read_text(encoding="utf-8"))
            s = Store.open(args.path)
            batch_id = s.import_entries(
                client=data["client"],
                period=data["period"],
                entries=data["entries"],
                source_file=data.get("source_file", ""),
                source_sha256=data.get("source_sha256", ""),
            )
            version_id = s.create_version(batch_id, what_changed="合并")
            print(
                "batch=%s version=%s entries=%d"
                % (batch_id, version_id, len(data["entries"]))
            )
        elif args.cmd == "rollback":
            s = Store.open(args.path)
            s.rollback_to(args.version)
            print("current -> %s" % args.version)
    except StoreError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0
