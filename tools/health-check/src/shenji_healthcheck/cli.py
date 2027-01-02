"""审迹体检灯命令行。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from balance_standard.workbook import read_sheet_rows as read_balance_rows
from ledger_standard.workbook import read_sheet_rows as read_ledger_rows
from shenji_store import Store, StoreError

from .core import run_health_check
from .ingest import create_package_version, ingest_balances, ingest_ledger

STATUS_MARK = {"pass": "✓", "fail": "✗", "warning": "⚠", "skip": "␀"}


def _load_mapping(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _print_report(report: dict) -> None:
    print("闸门：%s" % report["gate_label"])
    for c in report["checks"]:
        print("  %s %s %s：%s" % (STATUS_MARK.get(c["status"], "?"), c["code"], c["name"], c["summary"]))
    if report["gaps"]:
        print("缺口清单：")
        for g in report["gaps"]:
            print("  - %s" % g)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="shenji_healthcheck",
        description="审迹体检灯：迁移入库 + 六项体检 + 闸门",
    )
    p.add_argument("db", metavar="db.sqlite", help="客户库 .sqlite 路径")
    p.add_argument(
        "--ingest-ledger", nargs=2, metavar=("XLSX", "MAPPING.json"),
        help="迁移入库：序时账 xlsx + 映射单",
    )
    p.add_argument(
        "--ingest-balance", nargs=2, action="append", metavar=("XLSX", "MAPPING.json"),
        help="迁移入库：科目余额表 xlsx + 映射单（可重复传，如上期+本期，供 HC-01 衔接）",
    )
    p.add_argument("--check", action="store_true", help="跑六项体检 + 闸门（迁移后默认也会跑）")
    p.add_argument("--company", default=None, help="覆盖 mapping.company")
    p.add_argument(
        "--project-company", default=None,
        help="配置审计项目公司名（写 projects.company，让 HC-01/HC-06 能执行）",
    )
    p.add_argument(
        "--period-start", default=None, metavar="YYYY-MM",
        help="审计期间起点（写 projects.period_start；可选，缺省从账期推导）",
    )
    p.add_argument(
        "--period-end", default=None, metavar="YYYY-MM",
        help="审计期间终点（写 projects.period_end；可选，缺省从账期推导）",
    )
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        store = Store.open(args.db)
    except StoreError as exc:
        print("shenji-healthcheck: %s" % exc, file=sys.stderr)
        return 2
    try:
        batch_ids = []
        ledger_entries = []
        periods = []
        company = args.project_company or args.company or ""

        if args.ingest_ledger:
            xlsx, mapping_path = args.ingest_ledger
            mapping = _load_mapping(mapping_path)
            rows = read_ledger_rows(xlsx, str(mapping["sheet"]))
            batch_id = store.create_batch(
                file_name=Path(xlsx).name,
                file_sha256=_file_sha256(xlsx),
                batch_type="序时账",
                tool="health-check",
            )
            result = ingest_ledger(
                store, rows, mapping, batch_id,
                source_file=xlsx, company=args.company or "",
            )
            batch_ids.append(batch_id)
            ledger_entries = result.entries
            company = company or str(mapping.get("company") or "")
            if result.entries:
                company = company or str(result.entries[0].get("company") or "")
                periods.extend(
                    sorted({str(e["period"]) for e in result.entries if e.get("period")})
                )
            print("ledger 入库：%d 分录 / %d 凭证（batch=%s）" % (len(result.entries), len(result.vouchers), batch_id))

        if args.ingest_balance:
            for xlsx, mapping_path in args.ingest_balance:
                mapping = _load_mapping(mapping_path)
                rows = read_balance_rows(xlsx, str(mapping["sheet"]))
                batch_id = store.create_batch(
                    file_name=Path(xlsx).name,
                    file_sha256=_file_sha256(xlsx),
                    batch_type="余额表",
                    tool="health-check",
                )
                result = ingest_balances(
                    store, rows, mapping, batch_id,
                    source_file=xlsx, company=args.company,
                    ledger_entries=ledger_entries or None,
                )
                batch_ids.append(batch_id)
                company = company or str(mapping.get("company") or "")
                if result.balances:
                    company = company or str(result.balances[0].get("company") or "")
                if mapping.get("period"):
                    periods.append(str(mapping["period"]))
                print("balance 入库：%d 余额行（batch=%s）" % (len(result.balances), batch_id))

        # D-02：一次整包（ledger + balance）合成一个快照版本，当前视图只看最新包
        if batch_ids:
            create_package_version(store, batch_ids)

        # #2：配置审计期间，让 HC-01/HC-06 能真正执行（不再恒 skip）
        period_start = args.period_start
        period_end = args.period_end
        if periods:
            if not period_start:
                period_start = min(periods)
            if not period_end:
                period_end = max(periods)
        if company or period_start or period_end:
            store.ensure_project(
                company=company or "",
                period_start=period_start or "",
                period_end=period_end or "",
            )

        report = run_health_check(store)
        _print_report(report)
        return 0
    except (StoreError, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        print("shenji-healthcheck: %s" % exc, file=sys.stderr)
        return 2
    finally:
        store.close()
