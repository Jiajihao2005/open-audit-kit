"""mapping-suggest 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from . import ai
from .suggest import KINDS, SuggestError, remember_mapping, suggest_mapping


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mapping-suggest",
        description="让 AI 看账表的表头与前几行，提出 mapping.json（列→字段）；代码校验，人确认后再用",
    )
    parser.add_argument("input", metavar="账表.xlsx", help="序时账或科目余额表 .xlsx")
    parser.add_argument("--kind", "-k", required=True, choices=KINDS,
                        help="ledger（序时账）或 balance（科目余额表）")
    parser.add_argument("--out", "-o", default=None, metavar="mapping.json",
                        help="输出 mapping 路径（默认 <input>.mapping.json）")
    parser.add_argument("--sheet", default=None, help="只看这个 sheet（可选）")
    parser.add_argument("--period", default=None, help="覆盖期间 YYYY-MM（balance 用；AI 读不出来时给）")
    parser.add_argument("--company", default=None, help="覆盖公司名（可选）")
    parser.add_argument("--no-cache", action="store_true", help="不用表头指纹缓存，强制调 AI")
    parser.add_argument("--remember", action="store_true",
                        help="人确认后：把这份 mapping 按表头指纹存进缓存（同格式下次 0 次 AI）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    out_path = Path(args.out) if args.out else Path(args.input).with_suffix(".mapping.json")
    try:
        suggestion = suggest_mapping(
            args.input, args.kind, period=args.period, company=args.company,
            use_cache=not args.no_cache, only_sheet=args.sheet,
        )
    except (ai.AIError, SuggestError, FileNotFoundError, ValueError) as exc:
        print("mapping-suggest: %s" % exc, file=sys.stderr)
        return 2

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(suggestion.mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta_path = out_path.with_suffix(".suggest.json")
    meta_path.write_text(
        json.dumps({
            "meta": suggestion.meta,
            "notes": suggestion.notes,
            "uncertain": suggestion.uncertain,
            "mapping": suggestion.mapping,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    meta = suggestion.meta
    if meta.get("cached"):
        print("mapping-suggest: 命中表头指纹缓存（没调 AI）→ %s" % out_path)
    else:
        print("mapping-suggest: AI（%s）提了 mapping → %s（尝试 %d 次）"
              % (meta.get("model", ""), out_path, int(meta.get("attempts") or 0)))
    print("  sheet=%s · data_start_row=%s · 列 %d 个"
          % (suggestion.mapping.get("sheet"), suggestion.mapping.get("data_start_row"),
             len(suggestion.mapping.get("columns") or {})))
    for item in suggestion.uncertain:
        print("  不确定：%s — %s" % (item.get("field") or "?", item.get("reason") or ""))
    for note in suggestion.notes:
        print("  备注：%s" % note)
    print("调用记录：%s" % meta_path)
    if args.remember:
        fingerprint = remember_mapping(
            args.input, args.kind, suggestion.mapping, source="cli",
            model=meta.get("model", ""), prompt_version=meta.get("prompt_version", ""),
            notes=suggestion.notes, uncertain=suggestion.uncertain, only_sheet=args.sheet,
        )
        if fingerprint:
            print("已记住（表头指纹 %s）；同格式下次 0 次 AI。" % fingerprint)
    if suggestion.uncertain:
        print("注意：有 %d 处不确定，请人核对 mapping 后再用。" % len(suggestion.uncertain))
    print("下一步（人确认无误后）：ledger-standard / balance-standard --mapping %s" % out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
