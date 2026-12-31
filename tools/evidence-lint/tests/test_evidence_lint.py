import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from evidence_lint.cli import main
from evidence_lint.core import (
    Corpus,
    check_finding,
    normalize,
    quoted_spans,
    split_quote,
)

CORPUS_TEXT = (
    "记账凭证\n"
    "单位：示例科技有限公司  凭证编号：记-012  制证日期：2026-03-05\n"
    "摘要：采购办公用品\n"
    "借：管理费用—办公费 1,130.00\n"
    "贷：银行存款 1,130.00\n"
    "发票明细：A4 打印纸 5 箱、中性笔 2 盒\n"
    "附件 2 件 3 张\n"
)


def _finding(evidence=None, **extra):
    finding = {
        "voucher": "记-012",
        "severity": "中",
        "category": "示例",
        "title": "示例发现",
    }
    if evidence is not None:
        finding["evidence"] = evidence
    finding.update(extra)
    return finding


class NormalizeTest(unittest.TestCase):
    def test_whitespace_removed(self):
        self.assertEqual(normalize("A4  打印纸\n5 箱"), "a4打印纸5箱")

    def test_fullwidth_normalized(self):
        self.assertEqual(normalize("Ａ４　打印纸"), "a4打印纸")

    def test_case_insensitive(self):
        self.assertEqual(normalize("ABC"), normalize("abc"))


class SplitQuoteTest(unittest.TestCase):
    def test_chinese_ellipsis(self):
        self.assertEqual(split_quote("甲……乙"), ["甲", "乙"])

    def test_three_dots(self):
        self.assertEqual(split_quote("甲...乙"), ["甲", "乙"])

    def test_no_ellipsis(self):
        self.assertEqual(split_quote("原文一句话"), ["原文一句话"])

    def test_empty_segments_dropped(self):
        self.assertEqual(split_quote("……甲…"), ["甲"])


class QuotedSpansTest(unittest.TestCase):
    def test_curly_quotes(self):
        self.assertEqual(quoted_spans("发票明细：“A4 打印纸 5 箱”。"), ["A4 打印纸 5 箱"])

    def test_corner_quotes(self):
        self.assertEqual(quoted_spans("写的是「中性笔」"), ["中性笔"])

    def test_no_quotes(self):
        self.assertEqual(quoted_spans("没有引号的一句话"), [])


class EvidenceLintTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.corpus_dir = cls.root / "corpus"
        cls.corpus_dir.mkdir()
        (cls.corpus_dir / "voucher-012.txt").write_text(CORPUS_TEXT, encoding="utf-8")
        cls.corpus = Corpus.from_paths([str(cls.corpus_dir)])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_quote_in_corpus_passes(self):
        report = check_finding(0, _finding("发票明细：“A4 打印纸 5 箱、中性笔 2 盒”。"), self.corpus)
        self.assertTrue(report.ok, report.problems)

    def test_invented_quote_fails(self):
        report = check_finding(0, _finding("发票明细：“A4 打印纸 5 箱、激光笔 2 盒”。"), self.corpus)
        self.assertFalse(report.ok)
        self.assertIn("原文中找不到", "；".join(report.problems))

    def test_whitespace_difference_tolerated(self):
        report = check_finding(0, _finding(["A4 打印纸\n5 箱、中性笔   2 盒"]), self.corpus)
        self.assertTrue(report.ok, report.problems)

    def test_ellipsis_all_segments_must_match(self):
        good = check_finding(0, _finding(["A4 打印纸 5 箱……附件 2 件 3 张"]), self.corpus)
        self.assertTrue(good.ok, good.problems)
        bad = check_finding(0, _finding(["A4 打印纸 5 箱……附件 3 件 9 张"]), self.corpus)
        self.assertFalse(bad.ok)

    def test_api_extracts_quoted_spans_from_prose(self):
        report = check_finding(0, _finding("发票写着：“A4 打印纸 5 箱、中性笔 2 盒”。"), self.corpus)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(len(report.quotes), 1)

    def test_list_evidence(self):
        report = check_finding(
            0,
            _finding(["附件 2 件 3 张", "发票明细：A4 打印纸 5 箱、中性笔 2 盒"]),
            self.corpus,
        )
        self.assertTrue(report.ok, report.problems)

    def test_evidence_quotes_takes_precedence(self):
        finding = _finding("无引号的说明文字", evidence_quotes=["附件 2 件 3 张"])
        report = check_finding(0, finding, self.corpus)
        self.assertTrue(report.ok, report.problems)

    def test_missing_evidence(self):
        report = check_finding(0, _finding(), self.corpus)
        self.assertFalse(report.ok)
        self.assertIn("没有可核对", "；".join(report.problems))

    def test_short_quote_rejected(self):
        report = check_finding(0, _finding(["办公用品"]), self.corpus)
        self.assertFalse(report.ok)
        self.assertIn("引文过短", "；".join(report.problems))

    def test_quotes_must_be_contiguous(self):
        report = check_finding(0, _finding(["A4 打印纸 5 箱中性笔 2 盒"]), self.corpus)
        self.assertFalse(report.ok)

    def test_corpus_keeps_path(self):
        report = check_finding(0, _finding(["附件 2 件 3 张"]), self.corpus)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(len(report.quotes[0].files), 1)
        self.assertTrue(report.quotes[0].files[0].endswith("voucher-012.txt"))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.corpus = root / "corpus"
        self.corpus.mkdir()
        (self.corpus / "a.txt").write_text(CORPUS_TEXT, encoding="utf-8")
        self.findings = root / "findings.json"
        self.findings.write_text(
            json.dumps(
                {
                    "findings": [
                        _finding("“A4 打印纸 5 箱、中性笔 2 盒”"),
                        _finding("“A4 打印纸 5 箱、激光笔 2 盒”"),
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(list(args))
        return code, buf.getvalue()

    def test_exit_code_one_on_failure(self):
        code, out = self._run(str(self.findings), "--corpus", str(self.corpus))
        self.assertEqual(code, 1)
        self.assertIn("1 passed, 1 failed", out)

    def test_json_output(self):
        code, out = self._run(str(self.findings), "--corpus", str(self.corpus), "--json")
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["findings"], 2)
        self.assertEqual(payload["passed"], 1)
        self.assertEqual(payload["failed"], 1)
        self.assertFalse(payload["ok"])

    def test_exit_code_zero_when_all_pass(self):
        only = self.findings.with_name("ok.json")
        only.write_text(
            json.dumps({"findings": [_finding("“A4 打印纸 5 箱”")]}, ensure_ascii=False),
            encoding="utf-8",
        )
        code, _ = self._run(str(only), "--corpus", str(self.corpus))
        self.assertEqual(code, 0)

    def test_missing_corpus_is_input_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = main([str(self.findings), "--corpus", str(Path(self.tmp.name) / "nope")])
        self.assertEqual(code, 2)

    def test_bare_list_findings_accepted(self):
        bare = self.findings.with_name("bare.json")
        bare.write_text(
            json.dumps([_finding("“A4 打印纸 5 箱”")], ensure_ascii=False),
            encoding="utf-8",
        )
        code, _ = self._run(str(bare), "--corpus", str(self.corpus))
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
