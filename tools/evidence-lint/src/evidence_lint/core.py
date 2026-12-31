"""核心逻辑：把 finding 里的引文回查原文语料。

这里的取舍很「死板」：只抹平空白、全半角、大小写的差异，
不做模糊匹配，不做同义词替换。找不到就是找不到。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Sequence, Tuple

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

ELLIPSIS_RE = re.compile(r"(?:…+|\.{3,}|。{2,})")
QUOTED_RE = re.compile(r"“([^“”]+)”|「([^「」]+)」|『([^『』]+)』|\"([^\"]+)\"")
_EMPTY_CHAR_RE = re.compile(r"[\s\u200b-\u200f\u202a-\u202e\ufeff]+")

_WRAPPER_PAIRS = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    '"': '"',
    "'": "'",
    "《": "》",
}

CORPUS_SUFFIXES = {".txt", ".md", ".csv", ".tsv", ".json"}


def normalize(text: str) -> str:
    """只抹平空白、全半角、大小写的差异；不改字。"""
    text = unicodedata.normalize("NFKC", text)
    text = _EMPTY_CHAR_RE.sub("", text)
    return text.lower()


def split_quote(quote: str) -> List[str]:
    """按省略号把一段引文拆成若干连续片段。"""
    return [part.strip() for part in ELLIPSIS_RE.split(quote) if part.strip()]


def quoted_spans(text: str) -> List[str]:
    """取出文字里被中文/英文引号包住的片段（可能是模型自己加的引号）。"""
    spans: List[str] = []
    for match in QUOTED_RE.finditer(text):
        for group in match.groups():
            if group is not None:
                spans.append(group.strip())
                break
    return [span for span in spans if span]


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


@dataclass
class Corpus:
    """原文语料：一组 (路径, 归一化文本)。"""

    docs: List[Tuple[str, str]] = field(default_factory=list)

    @classmethod
    def from_paths(
        cls,
        paths: Sequence[str],
        suffixes: Iterable[str] | None = None,
    ) -> "Corpus":
        allowed = {s.lower() for s in (suffixes or CORPUS_SUFFIXES)}
        docs: List[Tuple[str, str]] = []
        seen = set()
        for raw in paths:
            path = Path(raw).expanduser()
            if path.is_dir():
                files = sorted(
                    p for p in path.rglob("*")
                    if p.is_file() and p.suffix.lower() in allowed
                )
            elif path.is_file():
                files = [path]
            else:
                raise FileNotFoundError("语料路径不存在：%s" % path)
            for item in files:
                key = str(item.resolve())
                if key in seen:
                    continue
                seen.add(key)
                docs.append((str(item), normalize(_read_text(item))))
        return cls(docs=docs)

    def search(self, needle: str) -> List[str]:
        """返回包含 needle（已归一化）的文件路径。"""
        return [path for path, text in self.docs if needle in text]

    def __len__(self) -> int:
        return len(self.docs)


@dataclass
class QuoteCheck:
    text: str
    ok: bool
    files: List[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "ok": self.ok,
            "files": self.files,
            "reason": self.reason,
        }


@dataclass
class FindingReport:
    index: int
    voucher: str
    title: str
    ok: bool
    quotes: List[QuoteCheck] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "voucher": self.voucher,
            "title": self.title,
            "ok": self.ok,
            "problems": self.problems,
            "quotes": [quote.to_dict() for quote in self.quotes],
        }


def _clip(text: str, limit: int = 80) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _candidate_quotes(finding: dict) -> List[str]:
    """从一条 finding 里拿出要核对的引文。

    优先级：evidence_quotes（显式） > evidence 数组 > evidence 字符串里的引号片段
    > 没有引号的 evidence 整段。
    """
    explicit = finding.get("evidence_quotes")
    if isinstance(explicit, (list, tuple)) and any(str(x).strip() for x in explicit):
        return [str(x).strip() for x in explicit if str(x).strip()]

    evidence = finding.get("evidence")
    if isinstance(evidence, (list, tuple)):
        return [str(x).strip() for x in evidence if str(x).strip()]
    if isinstance(evidence, str):
        evidence = evidence.strip()
        if not evidence:
            return []
        spans = quoted_spans(evidence)
        return spans if spans else [evidence]
    if evidence is None:
        return []
    raise TypeError("evidence 必须是字符串或字符串数组")


def _match(corpus: Corpus, normalized: str) -> List[str]:
    hits = corpus.search(normalized)
    if hits:
        return hits
    if len(normalized) >= 2 and normalized[0] in _WRAPPER_PAIRS:
        if normalized[-1] == _WRAPPER_PAIRS[normalized[0]]:
            return corpus.search(normalized[1:-1])
    return []


def check_finding(
    index: int,
    finding: dict,
    corpus: Corpus,
    min_len: int = 6,
) -> FindingReport:
    """核对一条 finding。index 从 0 开始，展示时再加 1。"""
    if not isinstance(finding, dict):
        report = FindingReport(index=index, voucher="", title="", ok=False)
        report.problems.append("这条 finding 不是 JSON 对象")
        return report

    report = FindingReport(
        index=index,
        voucher=str(finding.get("voucher") or ""),
        title=str(finding.get("title") or ""),
        ok=True,
    )

    try:
        candidates = _candidate_quotes(finding)
    except TypeError as exc:
        report.ok = False
        report.problems.append(str(exc))
        return report

    if not candidates:
        report.ok = False
        report.problems.append("没有可核对的 evidence（缺少 evidence，或 evidence 为空）")
        return report

    for candidate in candidates:
        for segment in split_quote(candidate):
            normalized = normalize(segment)
            if not normalized:
                continue
            quote = QuoteCheck(text=segment, ok=False)
            if len(normalized) < min_len:
                quote.reason = "too_short"
                report.problems.append(
                    "引文过短（%d 字 < %d）：%s"
                    % (len(normalized), min_len, _clip(segment))
                )
            else:
                quote.files = _match(corpus, normalized)
                if quote.files:
                    quote.ok = True
                else:
                    quote.reason = "not_found"
                    report.problems.append("原文中找不到：%s" % _clip(segment))
            report.quotes.append(quote)
            if not quote.ok:
                report.ok = False

    if not report.quotes:
        report.ok = False
        report.problems.append("evidence 里没有可核对的引文片段")

    return report


def lint_findings(
    findings: Sequence[dict],
    corpus: Corpus,
    min_len: int = 6,
) -> List[FindingReport]:
    return [check_finding(i, f, corpus, min_len) for i, f in enumerate(findings)]
