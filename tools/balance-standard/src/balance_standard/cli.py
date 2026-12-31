"""balance-standard 命令行入口。"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .core import (
    SEVERITY_ORDER,
    MappingError,
    analyse_balances,
    reconcile_with_ledger,
    validate_mapping,
    write_outputs,
)
from .workbook import read_sheet_rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="balance-standard",
        description="科目余额表 xlsx → 标准余额行 + 检查 + 与 ledger-standard 的序时账汇总勾稽",
    )
    parser.add_argument("input", metavar="科目余额表.xlsx")
    parser.add_argument("--mapping", "-m", required=True, metavar="mapping.json")
    parser.add_argument("--out", "-o", default="balance-out", metavar="DIR")
    parser.add_argument("--ledger-out", default=None, metavar="DIR",
                        help="ledger-standard 的输出目录（给了就做序时账汇总对账）")
    parser.add_argument("--company", default=None, help="覆盖 mapping.company")
    parser.add_argument("--fail-on", choices=["high", "medium", "low", "info", "never"], default="high")
    return parser


def _load_ledger_summary(directory: str) -> list:
    path = Path(directory) / "subject_summary.csv"
    if not path.exists():
        raise FileNotFoundError("在 %s 里找不到 subject_summary.csv（先跑 ledger-standard）" % directory)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _print_summary(result, out_dir: Path, reconciled: bool) -> None:
    stats = result.stats
    totals = stats["totals"]
    issues = stats["issues"]
    print(
        "balance-standard: %d 行数据 → %d 个科目（末级 %d）"
        % (stats["data_rows"], stats["accounts"], stats["leaf_accounts"])
    )
    print(
        "试算：期初 借 %s / 贷 %s；本期 借 %s / 贷 %s；期末 借 %s / 贷 %s"
        % (
            totals["opening_debit"], totals["opening_credit"], totals["debit"],
            totals["credit"], totals["ending_debit"], totals["ending_credit"],
        )
    )
    print(
        "问题：高 %d · 中 %d · 低 %d · 提示 %d → %s"
        % (issues["high"], issues["medium"], issues["low"], issues["info"], out_dir / "issues.csv")
    )
    if reconciled:
        rc = stats.get("reconcile", {})
        print(
            "对账：比较 %d 个科目；不一致 %d · 序时账有余额表无 %d · 余额表有序时账无 %d → %s"
            % (
                rc.get("compared", 0), rc.get("不一致", 0),
                rc.get("序时账有，余额表无", 0), rc.get("余额表有，序时账无", 0),
                out_dir / "reconcile.csv",
            )
        )
    print("输出：%s" % out_dir)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8-sig"))
        validate_mapping(mapping)
        company = args.company if args.company is not None else str(mapping.get("company") or "")
        rows = read_sheet_rows(args.input, str(mapping["sheet"]))
        result = analyse_balances(
            rows, mapping, source_file=str(args.input), source_sheet=str(mapping["sheet"]), company=company
        )
        if args.ledger_out:
            reconcile_with_ledger(result, _load_ledger_summary(args.ledger_out))
        out_dir = Path(args.out)
        write_outputs(result, out_dir, source_file=str(args.input))
    except (MappingError, FileNotFoundError, json.JSONDecodeError) as exc:
        print("balance-standard: %s" % exc, file=sys.stderr)
        return 2

    _print_summary(result, out_dir, bool(args.ledger_out))
    if args.fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[args.fail_on]
    failed = any(SEVERITY_ORDER[issue["severity"]] >= threshold for issue in result.issues)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
