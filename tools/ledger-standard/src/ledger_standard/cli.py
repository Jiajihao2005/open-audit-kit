"""ledger-standard 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Optional, Sequence

from .core import SEVERITY_ORDER, MappingError, analyse, validate_mapping, write_outputs
from .workbook import read_sheet_rows

FAIL_ON_CHOICES = ["high", "medium", "low", "info", "never"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ledger-standard",
        description="序时账 xlsx → 标准分录行 / 还原凭证 / 科目汇总表 + 问题清单",
    )
    parser.add_argument("input", metavar="序时账.xlsx", help="序时账 .xlsx 文件")
    parser.add_argument("--mapping", "-m", required=True, metavar="mapping.json", help="映射单 JSON")
    parser.add_argument("--out", "-o", default="ledger-out", metavar="DIR", help="输出目录（默认 ledger-out）")
    parser.add_argument("--company", default=None, help="覆盖 mapping.company（多主体时可批量跑）")
    parser.add_argument(
        "--fail-on",
        choices=FAIL_ON_CHOICES,
        default="high",
        help="有该级别或以上的问题时返回退出码 1（默认 high；never 永不失败）",
    )
    return parser


def _print_summary(result, out_dir: Path) -> None:
    stats = result.stats
    issues = stats["issues"]
    rules = Counter(issue["rule"] for issue in result.issues)
    top = "、".join("%s×%d" % (rule, count) for rule, count in rules.most_common(5))
    print(
        "ledger-standard: %d 行数据 → %d 条标准分录 / %d 张凭证 / %d 个科目"
        % (stats["data_rows"], stats["entries"], stats["vouchers"], stats["accounts"])
    )
    print("借贷合计：借 %s · 贷 %s" % (stats["debit_total"], stats["credit_total"]))
    print(
        "问题：高 %d · 中 %d · 低 %d · 提示 %d  → %s"
        % (issues["high"], issues["medium"], issues["low"], issues["info"], out_dir / "issues.csv")
    )
    if top:
        print("规则命中：" + top)
    print("输出：%s" % out_dir)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8-sig"))
        validate_mapping(mapping)
        company = args.company if args.company is not None else str(mapping.get("company") or "")
        rows = read_sheet_rows(args.input, str(mapping["sheet"]))
        result = analyse(
            rows,
            mapping,
            source_file=str(args.input),
            source_sheet=str(mapping["sheet"]),
            company=company,
        )
        out_dir = Path(args.out)
        write_outputs(result, out_dir, source_file=str(args.input))
    except (MappingError, FileNotFoundError, json.JSONDecodeError) as exc:
        print("ledger-standard: %s" % exc, file=sys.stderr)
        return 2

    _print_summary(result, out_dir)

    if args.fail_on == "never":
        return 0
    threshold = SEVERITY_ORDER[args.fail_on]
    failed = any(SEVERITY_ORDER[issue["severity"]] >= threshold for issue in result.issues)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
