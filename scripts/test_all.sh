#!/usr/bin/env bash
# 一条命令跑完 6 个工具的 unittest（本地 CI）。需要 python3 + openpyxl。
# 用法: ./scripts/test_all.sh        （可用 PYTHON=/path/to/python 覆盖解释器）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-${PY:-python3}}"
TOOLS=(evidence-lint ledger-standard balance-standard worksheet-builder mapping-suggest audit-workbench)

for tool in "${TOOLS[@]}"; do
  echo "== $tool"
  PYTHONPATH="$ROOT/tools/$tool/src" "$PY" -m unittest discover -s "$ROOT/tools/$tool/tests" -v
done

echo "all tests passed"
