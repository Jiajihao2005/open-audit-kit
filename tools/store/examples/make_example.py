"""生成合成样例（脱敏）供 store 演示：跑一次出一个 example-import.json。"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "example-import.json"


def _entry(
    entry_key, voucher, line, summary, account_code, account_name, debit, credit, src_row
):
    return {
        "entry_key": entry_key,
        "company": "示例科技有限公司",
        "period": "2026-07",
        "date": "2026-07-05",
        "voucher": voucher,
        "line": line,
        "summary": summary,
        "account_code": account_code,
        "account_name": account_name,
        "debit": debit,
        "credit": credit,
        "aux": None,
        "src_file": "合成序时账.xlsx",
        "src_sheet": "序时账",
        "src_row": src_row,
    }


def make_entries():
    return [
        _entry("ek_000000000001", "记-001", 1, "收到投资款", "1002", "银行存款", "100000.00", "0.00", 3),
        _entry("ek_000000000002", "记-001", 2, "收到投资款", "4001", "实收资本", "0.00", "100000.00", 4),
        _entry("ek_000000000003", "记-002", 1, "报销差旅费", "6602", "管理费用", "500.00", "0.00", 5),
        _entry("ek_000000000004", "记-002", 2, "报销差旅费", "1001", "库存现金", "0.00", "500.00", 6),
    ]


def main() -> None:
    data = {
        "client": "示例科技有限公司",
        "period": "2026-07",
        "source_file": "合成序时账.xlsx",
        "source_sha256": "0" * 64,
        "entries": make_entries(),
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote %s (%d entries)" % (OUT, len(data["entries"])))


if __name__ == "__main__":
    main()
