"""audit-workbench 的管线：把几个小工具串成一条线。

    ledger-standard → balance-standard → 闸门 → worksheet-builder

只做编排，不做新计算。将来加新工具（mapping-suggest / sample-select /
adjustment-import / ai-review-notes …）时，在这里加一个 stage 函数、放到合适位置；
界面读的是 flow-status.json，steps 会自己显示出来。
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import threading
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

THIS = Path(__file__).resolve()
TOOLS_DIR = THIS.parents[3]  # .../open-audit-kit/tools

VERSION = "0.1.0"

# 工具会 print，重定向的 sys.stdout 是全局的：同一时间只让一个流程跑
_RUN_LOCK = threading.Lock()

# 可下载的产物：(key, 给人看的标签, 相对 out_dir 的路径)
ARTIFACTS: List[Tuple[str, str, str]] = [
    ("workbook", "审计底稿 audit-workbook.xlsx", "audit-workbook.xlsx"),
    ("flow-status", "flow-status.json", "flow-status.json"),
    ("ledger-issues-csv", "序时账问题清单 ledger/issues.csv", "ledger/issues.csv"),
    ("ledger-issues-json", "序时账问题清单 ledger/issues.json", "ledger/issues.json"),
    ("standard-entries", "标准分录 ledger/standard_entries.csv", "ledger/standard_entries.csv"),
    ("subject-summary", "科目汇总 ledger/subject_summary.csv", "ledger/subject_summary.csv"),
    ("vouchers", "还原凭证 ledger/vouchers.json", "ledger/vouchers.json"),
    ("period-summary", "期间概览 ledger/period_summary.csv", "ledger/period_summary.csv"),
    ("excluded-ledger", "跳过行 ledger/excluded_rows.csv", "ledger/excluded_rows.csv"),
    ("balance-issues-csv", "余额表问题清单 balance/issues.csv", "balance/issues.csv"),
    ("balances-csv", "标准余额 balance/balances.csv", "balance/balances.csv"),
    ("reconcile", "账表勾稽 balance/reconcile.csv", "balance/reconcile.csv"),
    ("excluded-balance", "跳过行 balance/excluded_rows.csv", "balance/excluded_rows.csv"),
    ("ledger-log", "日志 logs/ledger.log", "logs/ledger.log"),
    ("balance-log", "日志 logs/balance.log", "logs/balance.log"),
    ("worksheet-log", "日志 logs/worksheet.log", "logs/worksheet.log"),
]
ARTIFACT_PATHS: Dict[str, str] = {key: rel for key, _label, rel in ARTIFACTS}

SEVERITIES = ("high", "medium", "low", "info")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _ensure_sibling_src() -> None:
    """直接在仓库里跑（没 pip install）时，把同级 tools/*/src 加到 sys.path。"""
    if not TOOLS_DIR.is_dir():
        return
    for src in sorted(TOOLS_DIR.glob("*/src")):
        if src.is_dir() and str(src) not in sys.path:
            sys.path.insert(0, str(src))


def _sha256_file(path: Any) -> str:
    p = Path(str(path))
    if not p.is_file():
        return ""
    digest = hashlib.sha256()
    with p.open("rb") as handle:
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


def _counts(issues: Sequence[dict]) -> Dict[str, int]:
    counter = Counter(issue.get("severity", "") for issue in issues)
    return {key: counter.get(key, 0) for key in SEVERITIES}


def _last_line(text: str, limit: int = 300) -> str:
    """错误摘要：日志里最后一行非空内容。"""
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _write_status(status_path: Path, status: Dict[str, Any], out_dir: Path) -> None:
    """把状态写盘（先写临时文件再替换，读的人不会读到半截）。顺带列出现有产物。"""
    artifacts = []
    for key, label, rel in ARTIFACTS:
        p = out_dir / rel
        if p.is_file():
            artifacts.append({"key": key, "label": label, "path": rel, "size": p.stat().st_size})
    status["artifacts"] = artifacts
    tmp = status_path.with_name(status_path.name + ".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(status_path))


def _run_tool(
    cli_main: Callable[[Sequence[str]], int],
    argv: List[str],
    log_path: Path,
) -> Tuple[int, str]:
    """跑一个工具的 main(argv)，把 stdout / stderr 收进日志。

    非 0 返回（2 = 输入有误）或抛异常：统一收成 rc=2，异常写进日志，不让服务崩。
    """
    out, err = io.StringIO(), io.StringIO()
    rc = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = int(cli_main(argv) or 0)
    except SystemExit as exc:  # argparse 出错
        code = exc.code if isinstance(exc.code, int) else 2
        err.write("\n工具要求退出：%r\n" % (exc.code,))
        rc = code or 0
    except Exception:
        err.write(traceback.format_exc())
        rc = 2
    log_text = out.getvalue() + err.getvalue()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(log_text, encoding="utf-8")
    return rc, log_text


def run_flow(
    *,
    ledger: str,
    ledger_mapping: str,
    out_dir: str,
    balance: Optional[str] = None,
    balance_mapping: Optional[str] = None,
    company: Optional[str] = None,
    display_names: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """跑完整条线，返回并写入 flow-status.json。

    state：
      built            全过：生成了 audit-workbook.xlsx
      blocked          有 high 问题：不出底稿
      missing_balance  只有序时账：还出不了底稿（要 balance + balance_mapping）
      error            输入 / mapping 读不了，或工具出错
    """
    _ensure_sibling_src()
    out_dir_path = Path(out_dir)
    ledger_out = out_dir_path / "ledger"
    balance_out = out_dir_path / "balance"
    logs_dir = out_dir_path / "logs"
    workbook_path = out_dir_path / "audit-workbook.xlsx"
    manifest_path = out_dir_path / "audit-workbook.manifest.json"
    status_path = out_dir_path / "flow-status.json"
    display_names = display_names or {}

    out_dir_path.mkdir(parents=True, exist_ok=True)
    # 每次运行先把上一次的「底稿」清掉：被拦住时不能留着旧底稿
    for stale in (workbook_path, manifest_path, status_path):
        if stale.exists():
            stale.unlink()

    status: Dict[str, Any] = {
        "tool": "audit-workbench",
        "version": VERSION,
        "generated_at": _now(),
        "state": "error",
        "inputs": {},
        "options": {"company": company or ""},
        "outputs": {
            "ledger_out": "ledger",
            "balance_out": "balance" if balance else None,
            "workbook": None,
            "status": "flow-status.json",
        },
        "steps": [],
        "counts": {key: 0 for key in SEVERITIES},
        "blockers": [],
        "warnings": [],
        "notices": [],
        "needs_human_confirmation": False,
        "next_actions": [],
        "error": None,
        "artifacts": [],
    }

    for key, path, enabled in (
        ("ledger", ledger, True),
        ("ledger_mapping", ledger_mapping, True),
        ("balance", balance, bool(balance)),
        ("balance_mapping", balance_mapping, bool(balance)),
    ):
        if not enabled:
            status["inputs"][key] = None
            continue
        p = Path(str(path))
        status["inputs"][key] = {
            "file": display_names.get(key) or p.name,
            "sha256": _sha256_file(p),
        }

    try:
        import ledger_standard.cli as ledger_cli
        import balance_standard.cli as balance_cli
        import worksheet_builder.cli as worksheet_cli
    except ImportError as exc:  # pragma: no cover - 环境问题
        status["error"] = "找不到同级 tools 模块：%s" % exc
        status["next_actions"] = ["确认在仓库里运行（tools/ 下要有 ledger-standard、balance-standard、worksheet-builder）"]
        _write_status(status_path, status, out_dir_path)
        return status

    with _RUN_LOCK:
        # ---------- 1. ledger-standard -------------------------------------
        ledger_args = [str(ledger), "--mapping", str(ledger_mapping),
                       "--out", str(ledger_out), "--fail-on", "never"]
        if company:
            ledger_args += ["--company", company]
        started = time.time()
        ledger_rc, ledger_log = _run_tool(ledger_cli.main, ledger_args, logs_dir / "ledger.log")
        status["steps"].append({
            "name": "ledger-standard", "exit": ledger_rc,
            "duration_ms": int((time.time() - started) * 1000), "log": "logs/ledger.log",
        })
        if ledger_rc != 0:
            status["state"] = "error"
            status["error"] = _last_line(ledger_log) or "ledger-standard 出错（exit %d）" % ledger_rc
            status["next_actions"] = ["看下面的错误信息，或下载 logs/ledger.log；修好序时账 / mapping 后重跑"]
            _write_status(status_path, status, out_dir_path)
            return status

        try:
            ledger_issues = json.loads((ledger_out / "issues.json").read_text(encoding="utf-8"))
        except Exception as exc:
            status["state"] = "error"
            status["error"] = "读不了 ledger-standard 的 issues.json：%s" % exc
            _write_status(status_path, status, out_dir_path)
            return status
        issues = [_compact_issue(issue, "ledger-standard") for issue in ledger_issues]

        # ---------- 2. balance-standard（可选） ----------------------------
        if balance:
            balance_args = [str(balance), "--mapping", str(balance_mapping),
                            "--out", str(balance_out), "--ledger-out", str(ledger_out),
                            "--fail-on", "never"]
            if company:
                balance_args += ["--company", company]
            started = time.time()
            balance_rc, balance_log = _run_tool(balance_cli.main, balance_args, logs_dir / "balance.log")
            status["steps"].append({
                "name": "balance-standard", "exit": balance_rc,
                "duration_ms": int((time.time() - started) * 1000), "log": "logs/balance.log",
            })
            if balance_rc != 0:
                status["state"] = "error"
                status["error"] = _last_line(balance_log) or "balance-standard 出错（exit %d）" % balance_rc
                status["next_actions"] = ["看下面的错误信息，或下载 logs/balance.log；修好科目余额表 / mapping 后重跑"]
                _write_status(status_path, status, out_dir_path)
                return status
            try:
                balance_issues = json.loads((balance_out / "issues.json").read_text(encoding="utf-8"))
            except Exception as exc:
                status["state"] = "error"
                status["error"] = "读不了 balance-standard 的 issues.json：%s" % exc
                _write_status(status_path, status, out_dir_path)
                return status
            issues += [_compact_issue(issue, "balance-standard") for issue in balance_issues]

        # ---------- 3. 闸门 -------------------------------------------------
        counts = _counts(issues)
        blockers = [issue for issue in issues if issue["severity"] == "high"]
        warnings = [issue for issue in issues if issue["severity"] in ("medium", "low")]
        notices = [issue for issue in issues if issue["severity"] == "info"]
        status["counts"] = counts
        status["blockers"] = blockers
        status["warnings"] = warnings
        status["notices"] = notices
        status["needs_human_confirmation"] = bool(warnings)
        status["steps"].append({
            "name": "gate",
            "blocked": bool(blockers),
            "warning_count": len(warnings),
            "notice_count": len(notices),
        })

        if blockers:
            status["state"] = "blocked"
            status["next_actions"] = [
                "停：有 %d 条高等级问题 —— 先看下面的阻断项（或下载 ledger/issues.csv）" % len(blockers),
                "按 issue 的规则 / 行号去改源数据或 mapping，然后重跑",
                "修完之前不会生成底稿",
            ]
            _write_status(status_path, status, out_dir_path)
            return status

        if not balance:
            status["state"] = "missing_balance"
            status["next_actions"] = [
                "还缺：科目余额表 + 它的 mapping（balance / balance_mapping）",
                "补齐后重新运行；现在只完成了 ledger-standard",
            ]
            _write_status(status_path, status, out_dir_path)
            return status

        # ---------- 4. worksheet-builder ------------------------------------
        worksheet_args = ["--ledger-out", str(ledger_out), "--balance-out", str(balance_out),
                          "--out", str(workbook_path)]
        started = time.time()
        worksheet_rc, worksheet_log = _run_tool(worksheet_cli.main, worksheet_args, logs_dir / "worksheet.log")
        status["steps"].append({
            "name": "worksheet-builder", "exit": worksheet_rc,
            "duration_ms": int((time.time() - started) * 1000), "log": "logs/worksheet.log",
        })
        if worksheet_rc != 0 or not workbook_path.exists():
            status["state"] = "error"
            status["error"] = _last_line(worksheet_log) or "worksheet-builder 没有生成底稿"
            status["next_actions"] = ["看 logs/worksheet.log"]
            _write_status(status_path, status, out_dir_path)
            return status

        status["state"] = "built"
        status["outputs"]["workbook"] = "audit-workbook.xlsx"
        status["next_actions"] = [
            "打开 audit-workbook.xlsx，人复核；先看 09_问题清单 / 10_复核记录",
            "有 %d 条中/低问题需要人确认（见下面的需确认列表）" % len(warnings)
            if warnings else "没有 high 问题；仍然需要人复核并签字（这只代表「未发现机械不一致」）",
        ]
        _write_status(status_path, status, out_dir_path)
        return status
