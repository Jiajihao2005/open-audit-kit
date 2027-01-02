"""worksheet-builder 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence

from .build import (
    ACCOUNT_SECTION_SPECS,
    GLOBAL_SECTION_SPECS,
    SECTION_KEYS,
    build_workbook,
    default_sections,
    section_manifest,
)
from .data import load_data


def _split_keys(value: str) -> List[str]:
    return [part.strip() for part in str(value).split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="worksheet-builder",
        description="把 ledger-standard + balance-standard 的产出组装成默认审计底稿 xlsx（按报表项目分科目）",
    )
    parser.add_argument("--ledger-out", required=True, metavar="DIR", help="ledger-standard 输出目录")
    parser.add_argument("--balance-out", required=True, metavar="DIR", help="balance-standard 输出目录")
    parser.add_argument("--balance-prior-out", default=None, metavar="DIR",
                        help="上期 balance-standard 输出目录（可选；给了就填损益类审定表的上期数）")
    parser.add_argument("--out", "-o", default="audit-workbook.xlsx", metavar="FILE")
    parser.add_argument("--include", default="all", metavar="KEYS",
                        help="只生成这些 section（逗号分隔；默认 all）")
    parser.add_argument("--exclude", default="", metavar="KEYS", help="排除这些 section（逗号分隔）")
    parser.add_argument("--list-sections", action="store_true", help="列出所有 section 后退出")
    return parser


def _manifest(data, enabled: List[str], out_path: Path) -> dict:
    return {
        "tool": "worksheet-builder",
        "version": "0.1.0",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "company": data.company,
        "periods": data.periods,
        "output_file": out_path.name,
        "sections": section_manifest(data, enabled),
        "stats": {
            "entries": len(data.entries),
            "balances": len(data.balances),
            "issues": len(data.issues),
            "reconcile_rows": len(data.reconcile),
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_sections:
        for spec in GLOBAL_SECTION_SPECS:
            print("%-12s %-18s %s" % (spec["key"], spec["sheet"], spec["desc"]))
        for spec in ACCOUNT_SECTION_SPECS:
            print("%-12s %-18s %s（按一级科目展开）" % (spec["key"], spec["title"], spec["desc"]))
        return 0

    if args.include.strip().lower() == "all":
        selected = default_sections()
    else:
        selected = _split_keys(args.include)

    unknown = [key for key in selected + _split_keys(args.exclude) if key not in SECTION_KEYS]
    if unknown:
        print("worksheet-builder: 未知 section：%s（用 --list-sections 看可选）" % ", ".join(unknown),
              file=sys.stderr)
        return 2

    excluded = set(_split_keys(args.exclude))
    enabled = [key for key in selected if key not in excluded]
    if not enabled:
        print("worksheet-builder: 一个 section 都没选（--include / --exclude 全排除了）", file=sys.stderr)
        return 2

    try:
        data = load_data(args.ledger_out, args.balance_out, args.balance_prior_out)
        workbook = build_workbook(data, enabled)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        workbook.save(out_path)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print("worksheet-builder: %s" % exc, file=sys.stderr)
        return 2

    manifest = _manifest(data, enabled, out_path)
    manifest_path = out_path.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    sheet_count = len(workbook.sheetnames)
    print("worksheet-builder: %d 个 section / %d 张 sheet → %s" % (len(enabled), sheet_count, out_path))
    print("  " + " · ".join(enabled))
    print("清单：%s" % manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
