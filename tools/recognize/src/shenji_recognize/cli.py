"""shenji-recognize 命令行（最小可用，供手测）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from .core import DEFAULT_PROJECT_ID, RecognizeError, recognize_upload


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="shenji-recognize",
        description="识别一份序时账/余额表 xlsx，写批次并出识别报告（防呆）",
    )
    p.add_argument("db", help="store 的 .sqlite 文件")
    p.add_argument("file", help="要识别的 .xlsx 文件")
    p.add_argument("--kind", choices=("ledger", "balance"), required=True, help="账表类型")
    p.add_argument("--use-ai", action="store_true", help="尝试 mapping-suggest AI 提 mapping（可选）")
    p.add_argument("--project-id", default=DEFAULT_PROJECT_ID, help="单机版固定 default")
    args = p.parse_args(argv)

    try:
        _ensure_sibling_src()
        from shenji_store import Store
        store = Store.open(args.db)
        report = recognize_upload(
            args.file,
            store,
            kind=args.kind,
            project_id=args.project_id,
            use_ai=args.use_ai,
        )
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    except RecognizeError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - 环境/库错误
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


def _ensure_sibling_src() -> None:
    from pathlib import Path
    import sys
    tools_dir = Path(__file__).resolve().parents[3]
    for src in sorted(tools_dir.glob("*/src")):
        if src.is_dir() and str(src) not in sys.path:
            sys.path.insert(0, str(src))
