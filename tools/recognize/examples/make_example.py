#!/usr/bin/env python3
"""生成合成样例（脱敏）供 shenji-recognize 演示。

    python3 make_example.py
产出一个序时账样例 + 一个科目余额表样例（带公司名 / 信用代码 / 日期 / 期间）。
"""

from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).parent
COMPANY = "示例科技有限公司"
CREDIT_CODE = "91310000MA1FL2AB3C"


def make_ledger() -> Path:
    target = HERE / "ledger-example.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "序时账"
    ws.append(["%s 统一社会信用代码：%s 序时账（合成样例）" % (COMPANY, CREDIT_CODE)])
    ws.append(["序号", "日期", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额"])
    for i, d in enumerate(
        ["2026-01-05", "2026-02-06", "2026-03-07", "2026-04-08", "2026-05-09", "2026-06-10"],
        start=1,
    ):
        ws.append([i, d, "记-%03d" % i, "合成摘要%d" % i, "1002", "银行存款", "100.00", ""])
    wb.save(target)
    return target


def make_balance() -> Path:
    target = HERE / "balance-example.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "科目余额表"
    ws.append(["%s 科目余额表（2026年7月）" % COMPANY])
    ws.append(["科目编码", "科目名称", "期初借方", "期初贷方", "本期借方", "本期贷方", "期末借方", "期末贷方"])
    for code, name in (("1002", "银行存款"), ("6001", "主营业务收入")):
        ws.append([code, name, "0.00", "0.00", "100.00", "", "100.00", ""])
    wb.save(target)
    return target


def main() -> None:
    ledger = make_ledger()
    balance = make_balance()
    print("wrote", ledger)
    print("wrote", balance)


if __name__ == "__main__":
    main()
