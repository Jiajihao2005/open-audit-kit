"""evidence-lint 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from .core import Corpus, FindingReport, lint_findings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evidence-lint",
        description="回查 AI 审计 finding 里的引文是否真在原文语料中。",
    )
    parser.add_argument(
        "findings",
        nargs="+",
        metavar="FINDINGS.json",
        help="findings 文件：JSON 数组，或含 findings 数组的对象",
    )
    parser.add_argument(
        "--corpus",
        "-c",
        action="append",
        required=True,
        metavar="PATH",
        help="原文语料（文件或目录，可重复；目录里读 .txt/.md/.csv/.tsv/.json）",
    )
    parser.add_argument(
        "--min-len",
        type=int,
        default=6,
        metavar="N",
        help="单段引文最少字数（默认 6）",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读的 JSON")
    parser.add_argument("--show-pass", action="store_true", help="同时列出通过的 finding")
    return parser


def load_findings(paths: Sequence[str]) -> List[dict]:
    findings: List[dict] = []
    for raw in paths:
        path = Path(raw)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise ValueError("读不了 findings 文件 %s：%s" % (path, exc))
        if isinstance(data, dict):
            if "findings" not in data:
                raise ValueError("%s 里没有 findings 字段" % path)
            data = data["findings"]
        if not isinstance(data, list):
            raise ValueError("%s 的 findings 必须是数组" % path)
        findings.extend(data)
    return findings


def _render_text(reports: Sequence[FindingReport], show_pass: bool) -> str:
    lines: List[str] = []
    for report in reports:
        if report.ok and not show_pass:
            continue
        mark = "✓" if report.ok else "✗"
        lines.append(
            "%s #%d %s · %s"
            % (mark, report.index + 1, report.voucher or "?", report.title or "?")
        )
        for problem in report.problems:
            lines.append("    " + problem)
        if report.ok and show_pass:
            matched = sum(1 for quote in report.quotes if quote.ok)
            lines.append("    ✓ 已核实 %d 段引文" % matched)
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        findings = load_findings(args.findings)
        corpus = Corpus.from_paths(args.corpus)
    except (OSError, ValueError) as exc:
        print("evidence-lint: %s" % exc, file=sys.stderr)
        return 2

    if len(corpus) == 0:
        print(
            "evidence-lint: 语料里没有可读的文本文件（目录里只认 %s）"
            % " ".join(sorted({".txt", ".md", ".csv", ".tsv", ".json"})),
            file=sys.stderr,
        )
        return 2

    reports = lint_findings(findings, corpus, min_len=args.min_len)
    failed = sum(1 for report in reports if not report.ok)
    passed = len(reports) - failed
    payload = {
        "ok": failed == 0,
        "findings": len(reports),
        "passed": passed,
        "failed": failed,
        "results": [report.to_dict() for report in reports],
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        text = _render_text(reports, args.show_pass)
        if text:
            print(text)
            print()
        print(
            "evidence-lint: %d findings, %d passed, %d failed"
            % (len(reports), passed, failed)
        )
        if failed:
            print("提示：找不到引文 ≠ 一定有错；先回原文核实，不要改字去凑。")

    return 0 if failed == 0 else 1
