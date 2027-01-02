#!/usr/bin/env bash
# 一条命令跑完全部 9 个工具的 unittest（本地 CI）。需要 python3 + openpyxl。
# 用法: ./scripts/test_all.sh        （可用 PYTHON=/path/to/python 覆盖解释器）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-${PY:-python3}}"

# tool 名 → 该工具需要的 PYTHONPATH（按各工具 README 的「跑测试」说明）
run_tool() {
  local tool="$1"
  local pp="$2"
  echo "== $tool"
  PYTHONPATH="$pp" "$PY" -m unittest discover -s "$ROOT/tools/$tool/tests" -v
}

run_tool evidence-lint      "$ROOT/tools/evidence-lint/src"
run_tool ledger-standard    "$ROOT/tools/ledger-standard/src"
run_tool balance-standard   "$ROOT/tools/balance-standard/src"
run_tool worksheet-builder  "$ROOT/tools/worksheet-builder/src"
run_tool mapping-suggest    "$ROOT/tools/mapping-suggest/src"
run_tool audit-workbench    "$ROOT/tools/audit-workbench/src"
# v0.1 新增工具
run_tool store              "$ROOT/tools/store/src"
run_tool recognize          "$ROOT/tools/recognize/src:$ROOT/tools/store/src"
run_tool health-check       "$ROOT/tools/health-check/src:$ROOT/tools/store/src:$ROOT/tools/ledger-standard/src:$ROOT/tools/balance-standard/src"

echo "all tests passed"
