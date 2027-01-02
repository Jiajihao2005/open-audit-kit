# health-check · 审迹体检灯

v0.1 收官块：把 `ledger-standard` / `balance-standard` 的产出迁移进 store，再读 store 跑
**HC-01~HC-06** 六项体检检查，幂等写 `issues`，持久化闸门状态。

## 组成

- `ingest.py` 迁移接线：`ingest_ledger` / `ingest_balances`。
- `checks.py` 六检查纯函数（读 store 数据，金额一律 `Decimal` 重算，不信任落库合计列）。
- `core.py` `run_health_check(store)`：跑六检查 → 汇总闸门 → 幂等写 issues → `set_gate_status`。
- `cli.py` 命令行。

## 命令行

```bash
python3 -m shenji_healthcheck <db.sqlite> \
  [--ingest-ledger 序时账.xlsx mapping.json] \
  [--ingest-balance 余额表.xlsx mapping.json] \
  [--check]
```

迁移入库后自动跑一遍体检，打印六项 `status` 与闸门（🔴 blocked / 🟡 need_confirm / 🟢 passed）。

## 本地跑测试（无需安装，PYTHONPATH 指向各工具 src）

```bash
cd /Users/abr/Public/审迹 && \
PYTHONPATH=tools/health-check/src:tools/store/src:tools/ledger-standard/src:tools/balance-standard/src \
python3 -m unittest discover -s tools/health-check/tests -v
```

## 口径要点

- 体检灯只读 `entries` / `balances` / `vouchers`，只写 `issues`（工作流表）+ `gate_status`（`period_coverage.last_check_result` 预留）。
- `high` = 数据质量机械不一致（借贷不平 / 试算不平 / 勾稽对不上），**不是「审计风险高」**；「通过」= 未发现机械不一致，**不是「账没问题」**。
- 闸门：有 high fail → blocked；否则有 medium/low fail 或 warning 或 skip → need_confirm；全部 pass → passed。
- issue_key 稳定：`ik_ + sha1(rule_code|company|period|voucher|sorted(rows)|title)[:12]`；全量重跑幂等，修好重跑旧 issue 自动转 `resolved`。
