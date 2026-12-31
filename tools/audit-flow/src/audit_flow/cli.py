"""audit-flow：一条命令、一道闸。

只做编排，不做新计算：
    ledger-standard → balance-standard → 闸门 → worksheet-builder
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional, Sequence

THIS = Path(__file__).resolve()
TOOLS_DIR = THIS.parents[3]  # .../open-audit-kit/tools


def _ensure_sibling_src() -> None:
    """直接在仓库里跑（没 pip install）时，把同级 tools/*/src 加到 sys.path。"""
    for name in ("ledger-standard", "balance-standard", "worksheet-builder"):
        src = TOOLS_DIR / name / "src"
        if src.exists() and str(src) not in sys.path:
            sys.path.insert(0, str(src))


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _compact_issue(issue: dict, source: str) -> dict:
    location = issue.get("location") or {}
    rows = location.get("rows") or []
    parts: List[str] = []
    file_name = location.get("file") or ""
    if file_name:
        parts.append(Path(str(file_name)).name)
    if location.get("sheet"):
        parts.append(str(location["sheet"]))
    if rows:
        parts.append("行 " + ",".join(str(row) for row in rows))
    if issue.get("period"):
        parts.append(str(issue["period"]))
    if issue.get("voucher"):
        parts.append(str(issue["voucher"]))
    return {
        "source": source,
        "id": issue.get("id", ""),
        "issue_key": issue.get("issue_key", ""),
        "rule": issue.get("rule", ""),
        "severity": issue.get("severity", ""),
        "category": issue.get("category", ""),
        "title": issue.get("title", ""),
        "detail": issue.get("detail", ""),
        "where": " · ".join(parts),
        "evidence": issue.get("evidence", ""),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit-flow",
        description="一条命令：ledger-standard → balance-standard → 闸门 → worksheet-builder",
    )
    parser.add_argument("--ledger", required=True, metavar="序时账.xlsx", help="序时账 / 科目多维明细 xlsx")
    parser.add_argument("--ledger-mapping", required=True, metavar="ledger-mapping.json")
    parser.add_argument("--balance", default=None, metavar="科目余额表.xlsx",
                        help="科目余额表（不给就只跑 ledger，state=missing_balance）")
    parser.add_argument("--balance-mapping", default=None, metavar="balance-mapping.json")
    parser.add_argument("--company", default=None, help="传给 ledger / balance（覆盖 mapping.company）")
    parser.add_argument("--out", "-o", default="flow-out", metavar="DIR",
                        help="输出目录：ledger/、balance/、audit-workbook.xlsx、flow-status.json")
    return parser


def _write_status(out_dir: Path, status: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "flow-status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _counts(issues: Sequence[dict]) -> dict:
    counter = Counter(issue.get("severity", "") for issue in issues)
    return {key: counter.get(key, 0) for key in ("high", "medium", "low", "info")}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if bool(args.balance) != bool(args.balance_mapping):
        print("audit-flow: --balance 和 --balance-mapping 要一起给（要么都不给）", file=sys.stderr)
        return 2

    _ensure_sibling_src()
    try:
        import ledger_standard.cli as ledger_cli
        import balance_standard.cli as balance_cli
        import worksheet_builder.cli as worksheet_cli
    except ImportError as exc:  # pragma: no cover - 环境问题
        print("audit-flow: 找不到同级 tools 模块：%s" % exc, file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    ledger_out = out_dir / "ledger"
    balance_out = out_dir / "balance"
    logs_dir = out_dir / "logs"
    workbook_path = out_dir / "audit-workbook.xlsx"
    ledger_log_path = logs_dir / "ledger.log"
    balance_log_path = logs_dir / "balance.log"
    worksheet_log_path = logs_dir / "worksheet.log"
    logs_dir.mkdir(parents=True, exist_ok=True)

    status: dict[str, Any] = {
        "tool": "audit-flow",
        "version": "0.1.0",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "state": "error",
        "inputs": {
            "ledger": {"file": str(args.ledger), "sha256": _sha256(args.ledger) if Path(args.ledger).exists() else ""},
            "ledger_mapping": str(args.ledger_mapping),
            "balance": None,
            "balance_mapping": None,
        },
        "outputs": {
            "ledger_out": str(ledger_out),
            "balance_out": str(balance_out) if args.balance else None,
            "workbook": None,
            "status": str(out_dir / "flow-status.json"),
        },
        "steps": [],
        "counts": {"high": 0, "medium": 0, "low": 0, "info": 0},
        "blockers": [],
        "warnings": [],
        "needs_human_confirmation": False,
        "next_actions": [],
    }
    if args.balance and Path(args.balance).exists():
        status["inputs"]["balance"] = {"file": str(args.balance), "sha256": _sha256(args.balance)}
        status["inputs"]["balance_mapping"] = str(args.balance_mapping)
    elif args.balance:
        status["inputs"]["balance"] = {"file": str(args.balance), "sha256": ""}
        status["inputs"]["balance_mapping"] = str(args.balance_mapping)

    # ---------- 1. ledger-standard -----------------------------------------
    ledger_args = [str(args.ledger), "--mapping", str(args.ledger_mapping),
                   "--out", str(ledger_out), "--fail-on", "never"]
    if args.company:
        ledger_args += ["--company", args.company]
    ledger_stdout = io.StringIO()
    ledger_stderr = io.StringIO()
    with contextlib.redirect_stdout(ledger_stdout), contextlib.redirect_stderr(ledger_stderr):
        ledger_rc = ledger_cli.main(ledger_args)
    ledger_log_path.write_text(ledger_stdout.getvalue() + ledger_stderr.getvalue(), encoding="utf-8")
    status["steps"].append({"name": "ledger-standard", "exit": ledger_rc, "log": str(ledger_log_path)})
    if ledger_rc == 2:
        status["state"] = "error"
        status["next_actions"] = ["看 logs/ledger.log，修输入 / mapping 后重跑同一条命令"]
        _write_status(out_dir, status)
        print(ledger_log_path.read_text(encoding="utf-8"), file=sys.stderr)
        return 2

    ledger_issues = json.loads((ledger_out / "issues.json").read_text(encoding="utf-8"))
    issues = [_compact_issue(issue, "ledger-standard") for issue in ledger_issues]

    # ---------- 2. balance-standard（可选） --------------------------------
    balance_issues: list = []
    if args.balance:
        balance_args = [str(args.balance), "--mapping", str(args.balance_mapping),
                        "--out", str(balance_out), "--ledger-out", str(ledger_out),
                        "--fail-on", "never"]
        if args.company:
            balance_args += ["--company", args.company]
        balance_stdout = io.StringIO()
        balance_stderr = io.StringIO()
        with contextlib.redirect_stdout(balance_stdout), contextlib.redirect_stderr(balance_stderr):
            balance_rc = balance_cli.main(balance_args)
        balance_log_path.write_text(balance_stdout.getvalue() + balance_stderr.getvalue(), encoding="utf-8")
        status["steps"].append({"name": "balance-standard", "exit": balance_rc, "log": str(balance_log_path)})
        if balance_rc == 2:
            status["state"] = "error"
            status["next_actions"] = ["看 logs/balance.log，修科目余额表 / mapping 后重跑同一条命令"]
            _write_status(out_dir, status)
            print(balance_log_path.read_text(encoding="utf-8"), file=sys.stderr)
            return 2
        balance_issues = json.loads((balance_out / "issues.json").read_text(encoding="utf-8"))
        issues += [_compact_issue(issue, "balance-standard") for issue in balance_issues]

    # ---------- 3. 闸门 ----------------------------------------------------
    counts = _counts(issues)
    blockers = [issue for issue in issues if issue["severity"] == "high"]
    warnings = [issue for issue in issues if issue["severity"] in ("medium", "low")]
    status["counts"] = counts
    status["blockers"] = blockers
    status["warnings"] = warnings
    status["needs_human_confirmation"] = bool(warnings)
    status["steps"].append({
        "name": "gate",
        "blocked": bool(blockers),
        "warning_count": len(warnings),
    })

    if blockers:
        status["state"] = "blocked"
        status["next_actions"] = [
            "停：有 %d 条高等级问题 —— 先看 %s" % (len(blockers), ledger_out / "issues.csv"),
            "按 issue 的 rule / rows 去改源数据或 mapping，然后重跑同一条命令",
            "修完之前不会生成底稿",
        ]
        _write_status(out_dir, status)
        print("audit-flow: ⛔ 闸门拦住：高 %d · 中 %d · 低 %d · 提示 %d"
              % (counts["high"], counts["medium"], counts["low"], counts["info"]))
        print("先看：%s" % (ledger_out / "issues.csv"))
        return 1

    if not args.balance:
        status["state"] = "missing_balance"
        status["next_actions"] = [
            "还缺：科目余额表 + mapping（--balance / --balance-mapping）",
            "给了之后重跑同一条命令；现在只完成了 ledger-standard",
        ]
        _write_status(out_dir, status)
        print("audit-flow: 只跑完 ledger-standard。缺科目余额表 → state=missing_balance")
        print("当前：高 0 / 中 %d / 低 %d" % (counts["medium"], counts["low"]))
        return 2

    # ---------- 4. worksheet-builder --------------------------------------
    worksheet_stdout = io.StringIO()
    worksheet_stderr = io.StringIO()
    with contextlib.redirect_stdout(worksheet_stdout), contextlib.redirect_stderr(worksheet_stderr):
        worksheet_rc = worksheet_cli.main([
            "--ledger-out", str(ledger_out), "--balance-out", str(balance_out),
            "--out", str(workbook_path),
        ])
    worksheet_log_path.write_text(worksheet_stdout.getvalue() + worksheet_stderr.getvalue(), encoding="utf-8")
    status["steps"].append({"name": "worksheet-builder", "exit": worksheet_rc, "log": str(worksheet_log_path)})
    if worksheet_rc != 0:
        status["state"] = "error"
        status["next_actions"] = ["看 logs/worksheet.log；worksheet-builder 生成失败"]
        _write_status(out_dir, status)
        print(worksheet_stderr.getvalue(), file=sys.stderr)
        return 2

    status["state"] = "built"
    status["outputs"]["workbook"] = str(workbook_path)
    status["next_actions"] = [
        "打开 %s，人复核；先看 09_问题清单 / 10_复核记录" % workbook_path,
        "有 %d 条中/低问题需要人确认（见 flow-status.json 的 warnings）" % len(warnings)
        if warnings else "自动检查没过 high 问题；还是需要人复核并签字",
    ]
    _write_status(out_dir, status)

    print("audit-flow: ✅ state=built → %s" % workbook_path)
    print("高 %d · 中 %d · 低 %d · 提示 %d"
          % (counts["high"], counts["medium"], counts["low"], counts["info"]))
    if warnings:
        print("⚠️ 中/低问题 %d 条 → 需人确认；见 flow-status.json warnings" % len(warnings))
    print("flow-status.json: %s" % (out_dir / "flow-status.json"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
