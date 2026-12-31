"""evidence-lint：回查 AI 审计 finding 里的引文是否真在原文里。"""

from .core import (
    Corpus,
    FindingReport,
    QuoteCheck,
    check_finding,
    lint_findings,
    normalize,
    quoted_spans,
    split_quote,
)

__version__ = "0.1.0"

__all__ = [
    "Corpus",
    "FindingReport",
    "QuoteCheck",
    "check_finding",
    "lint_findings",
    "normalize",
    "quoted_spans",
    "split_quote",
]
