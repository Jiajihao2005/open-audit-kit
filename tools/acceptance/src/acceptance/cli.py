"""acceptance 命令行：审迹 v0.2 承接与计划（E1~E4）。

每条命令输入结构化 JSON（--file）或命令行参数，不画 UI、不自创版式。
状态流转与留痕由 store 包负责；这里只做编排和打印。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from shenji_store import Store, StoreError

# E1 台账基础信息字段（ensure_project 用）
_BASE_FIELDS = ("project_name", "company", "company_code", "period_start", "period_end")

# E1 台账承接字段（update_project 白名单一致）
_ACCEPTANCE_FIELDS = (
    "engagement_type", "acceptance_decision", "acceptance_basis",
    "client_risk_rating", "partner_in_charge", "manager_in_charge",
    "agreement_signed", "agreement_date", "independence_declared",
    "predecessor_status", "materiality_confirmed", "plan_approved",
    "fee_amount", "fee_basis", "report_deadline",
)

# E2 约定书签名字段
_LETTER_SIGN_FIELDS = (
    "sign_firm_name", "sign_firm_role", "sign_client_name", "sign_client_role", "sign_date",
)

# E3 独立性声明签名字段
_INDEP_SIGN_FIELDS = (
    "sign_date", "partner_review_name", "partner_review_role", "partner_review_date",
)


def _load_json(path: str) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise StoreError("输入 JSON 顶层必须是对象")
    return data


def _print(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _cmd_ledger(store: Store, data: Dict[str, Any]) -> None:
    """建台账：确保项目存在（基础字段）+ 写 E1 承接字段。"""
    base = {k: data.get(k, "") for k in _BASE_FIELDS if k in data}
    if store.get_project() is None:
        store.ensure_project(
            project_name=base.get("project_name", "默认项目"),
            company=base.get("company", ""),
            company_code=base.get("company_code", ""),
            period_start=base.get("period_start", ""),
            period_end=base.get("period_end", ""),
        )
    acc = {k: data[k] for k in _ACCEPTANCE_FIELDS if k in data}
    if acc:
        store.update_project(**acc)
    _print({"ok": True, "project": store.get_project()})


def _cmd_letter(store: Store, data: Dict[str, Any]) -> None:
    """建约定书草稿，返回 letter_key。"""
    key = store.create_engagement_letter(**data)
    _print({"ok": True, "letter_key": key})


def _cmd_letter_sign(store: Store, key: str, data: Dict[str, Any]) -> None:
    store.sign_engagement_letter(
        key,
        sign_firm_name=data.get("sign_firm_name"),
        sign_firm_role=data.get("sign_firm_role"),
        sign_client_name=data.get("sign_client_name"),
        sign_client_role=data.get("sign_client_role"),
        sign_date=data.get("sign_date"),
    )
    _print({"ok": True, "letter": store.get_engagement_letter(key)})


def _cmd_indep(store: Store, data: Dict[str, Any]) -> None:
    """建独立性声明草稿，返回 declaration_key。"""
    key = store.create_independence_declaration(**data)
    _print({"ok": True, "declaration_key": key})


def _cmd_indep_sign(store: Store, key: str, data: Dict[str, Any]) -> None:
    store.sign_independence_declaration(
        key,
        sign_date=data.get("sign_date"),
        partner_review_name=data.get("partner_review_name"),
        partner_review_role=data.get("partner_review_role"),
        partner_review_date=data.get("partner_review_date"),
    )
    _print({"ok": True, "declaration": store.get_independence_declaration(key)})


def _cmd_predecessor(store: Store, data: Dict[str, Any], key: Optional[str]) -> None:
    """填前后任沟通：无 key 新建，有 key 更新；无前任自动标 N/A。"""
    if key:
        store.update_predecessor_communication(key, **data)
        _print({"ok": True, "comm": store.get_predecessor_communication(key)})
    else:
        comm_key = store.create_predecessor_communication(**data)
        _print({"ok": True, "comm_key": comm_key})


def _cmd_status(store: Store) -> None:
    status = store.acceptance_status()
    project = status.get("project") or {}
    _print(
        {
            "summary": {
                "agreement_signed": project.get("agreement_signed"),
                "independence_declared": project.get("independence_declared"),
                "predecessor_status": project.get("predecessor_status"),
                "materiality_confirmed": project.get("materiality_confirmed"),
                "plan_approved": project.get("plan_approved"),
            },
            "project": project,
            "engagement_letters": status.get("engagement_letters", []),
            "independence_declarations": status.get("independence_declarations", []),
            "predecessor_communications": status.get("predecessor_communications", []),
        }
    )


def _cmd_log(
    store: Store, table: Optional[str], key: Optional[str], action: Optional[str]
) -> None:
    sql = "SELECT log_id, action, target_table, target_key, before_value, after_value, reason, created_at FROM operation_logs"
    conds: list = []
    params: list = []
    if table:
        conds.append("target_table = ?")
        params.append(table)
    if key:
        conds.append("target_key = ?")
        params.append(key)
    if action:
        conds.append("action = ?")
        params.append(action)
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY created_at"
    _print(store.query(sql, params))


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="shenji-acceptance",
        description="审迹 v0.2 承接与计划（E1~E4）：建台账 / 填约定书 / 填独立性 / 填前后任 / 看状态 / 查留痕",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("ledger", help="建台账（项目基本信息 + E1 承接字段）")
    pl.add_argument("path")
    pl.add_argument("--file", required=True, help="JSON 输入（见 README 示例）")

    plet = sub.add_parser("letter", help="建业务约定书草稿（E2 字段）")
    plet.add_argument("path")
    plet.add_argument("--file", required=True)

    pls = sub.add_parser("letter-sign", help="签业务约定书（姓名+角色+日期）")
    pls.add_argument("path")
    pls.add_argument("--key", required=True, help="letter_key")
    pls.add_argument("--file", required=True)

    pi = sub.add_parser("indep", help="建独立性声明草稿（E3 字段）")
    pi.add_argument("path")
    pi.add_argument("--file", required=True)

    pis = sub.add_parser("indep-sign", help="签独立性声明（声明人签字 + 负责人复核）")
    pis.add_argument("path")
    pis.add_argument("--key", required=True)
    pis.add_argument("--file", required=True)

    pp = sub.add_parser("predecessor", help="填前后任沟通（E4 字段；无前任自动标 N/A）")
    pp.add_argument("path")
    pp.add_argument("--file", required=True)
    pp.add_argument("--key", help="comm_key，提供则更新已有记录")

    ps = sub.add_parser("status", help="看承接与计划状态")
    ps.add_argument("path")

    pg = sub.add_parser("log", help="查留痕")
    pg.add_argument("path")
    pg.add_argument("--table")
    pg.add_argument("--key")
    pg.add_argument("--action")

    args = p.parse_args(argv)
    try:
        store = Store.open(args.path)
        try:
            if args.cmd == "ledger":
                _cmd_ledger(store, _load_json(args.file))
            elif args.cmd == "letter":
                _cmd_letter(store, _load_json(args.file))
            elif args.cmd == "letter-sign":
                _cmd_letter_sign(store, args.key, _load_json(args.file))
            elif args.cmd == "indep":
                _cmd_indep(store, _load_json(args.file))
            elif args.cmd == "indep-sign":
                _cmd_indep_sign(store, args.key, _load_json(args.file))
            elif args.cmd == "predecessor":
                _cmd_predecessor(store, _load_json(args.file), args.key)
            elif args.cmd == "status":
                _cmd_status(store)
            elif args.cmd == "log":
                _cmd_log(store, args.table, args.key, args.action)
        finally:
            store.close()
    except (StoreError, ValueError, json.JSONDecodeError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    return 0
