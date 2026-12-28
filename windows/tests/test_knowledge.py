# -*- coding: utf-8 -*-
"""Unit tests for ``windows/knowledge.py`` (the Windows local knowledge base).

Run from ``source/ScreenQA``::

    python -m unittest discover -s windows\\tests -v

The tests are pure standard library and self-contained: every knowledge base
lives in a temporary directory and is removed afterwards.  Expected values
follow ``app/src/main/java/com/dsh/screenqa/LocalKnowledge.java`` (including
its documented quirks); see the docstring of ``windows/knowledge.py``.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

# Make ``import knowledge`` work no matter where discovery is started from.
_WINDOWS_DIR = Path(__file__).resolve().parent.parent
if str(_WINDOWS_DIR) not in sys.path:
    sys.path.insert(0, str(_WINDOWS_DIR))

import knowledge  # noqa: E402  (path set up above)


# ---------------------------------------------------------------------------
# Pure helper tests
# ---------------------------------------------------------------------------


class NormalizeAndGramsTests(unittest.TestCase):
    def test_normalize_lowercases_and_strips_whitespace_and_punctuation(self):
        self.assertEqual(
            knowledge.normalize("  Hello, World! 你好，世界！ 50%+3 A\u3000B"),
            "helloworld你好世界503ab",
        )
        self.assertEqual(knowledge.normalize("ABC abc"), "abcabc")
        self.assertEqual(knowledge.normalize(None), "")
        self.assertEqual(knowledge.normalize(""), "")
        self.assertEqual(knowledge.normalize(" \t\n\r\u3000 "), "")

    def test_normalize_removes_all_ascii_punctuation(self):
        raw = r"""a!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~b"""
        self.assertEqual(knowledge.normalize(raw), "ab")

    def test_normalize_removes_each_listed_chinese_punctuation(self):
        self.assertEqual(knowledge.normalize("，。！？；：、“”‘’（）《》【】…—·"), "")
        text = "一，二。三！四？五；六：七、八“九”‘十’（甲）《乙》【丙】…—·"
        self.assertEqual(knowledge.normalize(text), "一二三四五六七八九十甲乙丙")

    def test_normalize_keeps_non_punctuation_symbols(self):
        # Java's \p{Punct} and Python's string.punctuation do not cover these.
        self.assertEqual(knowledge.normalize("A€B£C¥D"), "a€b£c¥d")

    def test_normalize_removes_unicode_whitespace(self):
        # Python's \s is Unicode-aware (documented port choice): U+3000, NBSP
        # and em space are removed just like ASCII spaces.
        self.assertEqual(knowledge.normalize("a\u3000b\u00a0c\u2003d"), "abcd")

    def test_grams_bigrams_and_single_character_fallback(self):
        self.assertEqual(knowledge.grams("a"), {"a"})
        self.assertEqual(knowledge.grams("ab"), {"ab"})
        self.assertEqual(knowledge.grams("abc"), {"ab", "bc"})
        self.assertEqual(knowledge.grams("aaaa"), {"aa"})
        self.assertEqual(knowledge.grams("a,b,c"), {"ab", "bc"})
        self.assertEqual(knowledge.grams("你好，世界！"), {"你好", "好世", "世界"})
        self.assertEqual(knowledge.grams("AB"), {"ab"})

    def test_grams_empty_inputs(self):
        self.assertEqual(knowledge.grams(""), set())
        self.assertEqual(knowledge.grams("   "), set())
        self.assertEqual(knowledge.grams("！！。，"), set())
        self.assertEqual(knowledge.grams(None), set())
        # A single character survives the fallback even next to punctuation.
        self.assertEqual(knowledge.grams("！a！"), {"a"})


class SimilarityTests(unittest.TestCase):
    def test_identical_strings_score_one(self):
        self.assertEqual(knowledge.similarity("光合作用", "光合作用"), 1.0)
        self.assertEqual(knowledge.similarity("ab", "ab"), 1.0)

    def test_punctuation_is_ignored_before_comparing(self):
        self.assertEqual(knowledge.similarity("你好，世界！", "你好世界"), 1.0)

    def test_plain_jaccard_without_containment(self):
        # 8 shared bigrams out of 10 -> 0.8; equal length, no containment.
        self.assertAlmostEqual(knowledge.similarity("abcdefghij", "abcdefghik"), 0.8)
        # 7 shared bigrams out of 11 -> below the match threshold.
        self.assertAlmostEqual(knowledge.similarity("abcdefghij", "abcdefghxy"), 7 / 11)
        self.assertAlmostEqual(knowledge.similarity("abcdefghij", "abcdefghjk"), 7 / 11)
        # 5 of 7 -> 0.714... (just below 0.72); 6 of 8 -> 0.75 (above).
        self.assertAlmostEqual(knowledge.similarity("一二三四五六七", "一二三四五六八"), 5 / 7)
        self.assertLess(knowledge.similarity("一二三四五六七", "一二三四五六八"), 0.72)
        self.assertAlmostEqual(knowledge.similarity("甲乙丙丁戊己庚辛", "甲乙丙丁戊己庚壬"), 0.75)

    def test_containment_floor_is_point_eight(self):
        # Jaccard alone is 3/12 = 0.25, containment lifts it to 0.8.
        self.assertEqual(
            knowledge.similarity("光合作用", "光合作用主要发生在叶绿体中"), 0.8
        )
        self.assertEqual(knowledge.similarity("abc", "xabcx"), 0.8)
        # Containment is checked on the raw strings: "a" is in "ab" even
        # though the gram sets {"a"} and {"ab"} do not intersect.
        self.assertEqual(knowledge.similarity("a", "ab"), 0.8)
        self.assertEqual(knowledge.similarity("a,b", "a"), 0.8)
        # 1.0 is never lowered by the containment floor.
        self.assertEqual(knowledge.similarity("ab", "ab"), 1.0)

    def test_empty_gram_sets_score_zero(self):
        self.assertEqual(knowledge.similarity("！！", "你好"), 0.0)
        self.assertEqual(knowledge.similarity("", "你好"), 0.0)
        self.assertEqual(knowledge.similarity("abc", "!!"), 0.0)
        self.assertEqual(knowledge.similarity("", ""), 0.0)


class AfterColonTests(unittest.TestCase):
    def test_ascii_colon_wins_over_fullwidth(self):
        self.assertEqual(knowledge.after_colon("Q: 题目"), "题目")
        self.assertEqual(knowledge.after_colon("Q: 题目：带冒号"), "题目：带冒号")
        self.assertEqual(knowledge.after_colon("A:   spaced  "), "spaced")

    def test_fullwidth_colon_fallback(self):
        self.assertEqual(knowledge.after_colon("Q：题目"), "题目")
        self.assertEqual(knowledge.after_colon("A：答：案"), "答：案")
        self.assertEqual(knowledge.after_colon("：only"), "only")

    def test_no_colon_returns_value_unchanged(self):
        self.assertEqual(knowledge.after_colon("没有冒号"), "没有冒号")
        self.assertEqual(knowledge.after_colon(":leading"), "leading")
        self.assertEqual(knowledge.after_colon("Q:"), "")
        self.assertEqual(knowledge.after_colon("A:   "), "")
        self.assertEqual(knowledge.after_colon("答："), "")


class SplitQaTests(unittest.TestCase):
    def test_all_one_line_delimiters(self):
        cases = [
            ("下列哪个是质数\t2", ("下列哪个是质数", "2")),
            ("下列哪个是质数|2", ("下列哪个是质数", "2")),
            ("下列哪个是质数｜2", ("下列哪个是质数", "2")),
            ("光合作用主要发生在叶绿体中=>叶绿体", ("光合作用主要发生在叶绿体中", "叶绿体")),
            ("光合作用主要发生在叶绿体中->叶绿体", ("光合作用主要发生在叶绿体中", "叶绿体")),
            ("下列哪个是质数？答案：2", ("下列哪个是质数？", "2")),
            ("下列哪个是质数?答案:2", ("下列哪个是质数?", "2")),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(knowledge.split_qa(line), expected)

    def test_delimiter_must_sit_after_index_five(self):
        # index 5 fails, index 6 works (Java's `index > 5` rule).
        cases = [
            ("12345|答案", None),
            ("123456|答案", ("123456", "答案")),
            ("12345\t2", None),
            ("123456\t2", ("123456", "2")),
            ("12345答案：A", None),
            ("123456答案：A", ("123456", "A")),
            ("12345答案:A", None),
            ("123456答案:A", ("123456", "A")),
            # The raw index is checked, but the trimmed question length too.
            ("   123|答案", None),
            (" 12345 |答案", ("12345", "答案")),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(knowledge.split_qa(line), expected)

    def test_empty_question_or_answer_is_rejected(self):
        for line in [
            "下列哪个是质数|",
            "下列哪个是质数|   ",
            "下列哪个是质数\t",
            "下列哪个是质数答案：",
            "短|答案",
        ]:
            with self.subTest(line=line):
                self.assertIsNone(knowledge.split_qa(line))

    def test_first_occurrence_and_delimiter_precedence(self):
        cases = [
            # Only the first occurrence of a delimiter splits the line.
            ("下列哪个是质数|2|3", ("下列哪个是质数", "2|3")),
            ("下列哪个是质数\t2|3", ("下列哪个是质数", "2|3")),
            # Pipe is checked before the "答案：" fallback.
            ("这是一道很长的题目|答案：2", ("这是一道很长的题目", "答案：2")),
            # "=>" is checked before "->", even when "->" comes earlier.
            ("下列哪个是质数->甲=>乙", ("下列哪个是质数->甲", "乙")),
            # A "->" inside "<->" still splits at its first occurrence.
            ("下列哪个是质数<->2", ("下列哪个是质数<", "2")),
            # "|" is checked before full-width "｜".
            ("下列哪个是质数｜甲|乙", ("下列哪个是质数｜甲", "乙")),
            # "答案：" is checked before "答案:" across the whole line.
            ("这是一道题目答案:A答案：B", ("这是一道题目答案:A", "B")),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(knowledge.split_qa(line), expected)

    def test_prefix_lines_are_not_one_line_pairs(self):
        for line in ["Q: 下列哪个是质数", "A: 2", "问：下列哪个是质数", "答：2"]:
            with self.subTest(line=line):
                self.assertIsNone(knowledge.split_qa(line))

    def test_plain_lines_are_not_pairs(self):
        for line in ["没有分隔符的普通文本", "答案：孤立的答案", "", "   "]:
            with self.subTest(line=line):
                self.assertIsNone(knowledge.split_qa(line))


class ChunkTextTests(unittest.TestCase):
    def test_lengths_and_overlap(self):
        text = "".join(chr(0x4E00 + (i % 200)) for i in range(1200))
        chunks = knowledge.chunk_text(text)
        self.assertEqual([len(c) for c in chunks], [500, 500, 360])
        # Each next chunk starts 420 chars after the previous one.
        self.assertEqual(chunks[0][420:500], chunks[1][:80])
        self.assertEqual(chunks[1][420:500], chunks[2][:80])
        self.assertEqual(chunks[0] + chunks[1][80:500] + chunks[2][80:], text)

    def test_boundaries_500_501_920_921(self):
        cases = [
            (500, [500]),
            (501, [500, 81]),
            (920, [500, 500]),
            (921, [500, 500, 81]),
        ]
        for length, expected in cases:
            with self.subTest(length=length):
                self.assertEqual(
                    [len(c) for c in knowledge.chunk_text("x" * length)], expected
                )

    def test_whitespace_normalization(self):
        self.assertEqual(
            knowledge.chunk_text("a\t\t  b\n\n\n\nc   d\n"), ["a b\n\nc d"]
        )
        # Two newlines are kept, three or more collapse to two.
        self.assertEqual(knowledge.chunk_text("a\n\nb\n\n\nc"), ["a\n\nb\n\nc"])

    def test_java_trim_keeps_unicode_spaces(self):
        # Java String.trim() only strips chars <= U+0020.
        self.assertEqual(knowledge.chunk_text("  \u3000abc\u3000  "), ["\u3000abc\u3000"])
        self.assertEqual(knowledge.chunk_text("  abc  "), ["abc"])

    def test_empty_and_whitespace_only(self):
        self.assertEqual(knowledge.chunk_text(""), [])
        self.assertEqual(knowledge.chunk_text("   \t\n\n  "), [])


# ---------------------------------------------------------------------------
# KnowledgeBase tests
# ---------------------------------------------------------------------------


class KnowledgeBaseTestCase(unittest.TestCase):
    """Base class providing a temporary directory and small file helpers."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="screenqa_kb_test_")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def kb_path(self, name: str = "kb", create: bool = True) -> Path:
        path = self.root / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def write_file(self, path: Path, content) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")
        return path

    def make_kb(self, files, name: str = "kb") -> knowledge.KnowledgeBase:
        path = self.kb_path(name)
        for rel, content in files.items():
            self.write_file(path / rel, content)
        return knowledge.KnowledgeBase(path)

    def bump_mtime(self, path: Path, delta_ns: int = 5_000_000_000) -> None:
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + delta_ns))


class ParsingTests(KnowledgeBaseTestCase):
    def test_parses_every_one_line_delimiter(self):
        kb = self.make_kb(
            {
                "qa.txt": "\n".join(
                    [
                        "下列哪个是质数？|2",
                        "下列哪个是偶数？｜4",
                        "下列哪个是奇数？=>3",
                        "下列哪个是合数？->9",
                        "太阳从哪边升起？\t东",
                        "地球的卫星是什么？答案：月球",
                        "水的化学式是什么?答案:H2O",
                    ]
                )
                + "\n"
            }
        )
        self.assertEqual(
            kb.qas(),
            [
                ("下列哪个是质数？", "2"),
                ("下列哪个是偶数？", "4"),
                ("下列哪个是奇数？", "3"),
                ("下列哪个是合数？", "9"),
                ("太阳从哪边升起？", "东"),
                ("地球的卫星是什么？", "月球"),
                ("水的化学式是什么?", "H2O"),
            ],
        )
        self.assertEqual(kb.status, "7 题 / 1 段")

    def test_parses_two_line_prefix_variants(self):
        kb = self.make_kb(
            {
                "qa.txt": "\n".join(
                    [
                        "Q: 下列哪个是质数？",
                        "A: 2",
                        "",
                        "Q：下列哪个是偶数？",
                        "A：4",
                        "问: 下列哪个是奇数？",
                        "答: 3",
                        "问：下列哪个是合数？",
                        "答：9",
                    ]
                )
                + "\n"
            }
        )
        self.assertEqual(
            kb.qas(),
            [
                ("下列哪个是质数？", "2"),
                ("下列哪个是偶数？", "4"),
                ("下列哪个是奇数？", "3"),
                ("下列哪个是合数？", "9"),
            ],
        )

    def test_two_line_edge_cases(self):
        content = "\n".join(
            [
                # Short question: rejected.
                "Q: 短题目",
                "A: 不应被收录",
                # Exactly 5 chars: the two-line form accepts it.
                "Q: 五个字题目",
                "A: 答",
                # Empty answer: rejected, and the pending question is cleared.
                "Q: 这是一道没有答案的题目",
                "A:    ",
                # A new Q overwrites the pending one.
                "Q: 第一道问题呢",
                "Q: 第二道问题呢",
                "A: 答案二",
                # Orphan A line: ignored.
                "A: 孤立的答案",
                # A one-line pair clears the pending question and wins.
                "Q: 被一行式题目打断呢",
                "下列哪个是质数？|2",
                "A: 不应出现",
                # "Q " without a colon is just ordinary text.
                "Q 没有冒号的问题",
                "A: 也不应出现",
                # Colons inside the text: ASCII colon is found first for Q,
                # full-width colon for the answer prefix.
                "Q: 题目：带冒号",
                "答：A：B",
            ]
        ) + "\n"
        kb = self.make_kb({"qa.txt": content})
        self.assertEqual(
            kb.qas(),
            [
                ("五个字题目", "答"),
                ("第二道问题呢", "答案二"),
                ("下列哪个是质数？", "2"),
                ("题目：带冒号", "A：B"),
            ],
        )

    def test_pending_question_survives_unrelated_lines_and_blank_lines(self):
        content = (
            "Q: 这类题目如何作答\n"
            "中间穿插的普通说明文字\n"
            "\n"
            "A: 答案在这里\n"
        )
        kb = self.make_kb({"qa.txt": content})
        self.assertEqual(kb.qas(), [("这类题目如何作答", "答案在这里")])

    def test_invalid_lines_are_ignored_but_still_indexed_as_text(self):
        content = "\n".join(
            [
                "短|答案",
                "12345|答案",
                "   123|答案",
                "下列哪个是质数|",
                "下列哪个是质数|   ",
                "没有分隔符的普通文本",
                "答案：孤立的答案",
                "Q没有冒号",
                "A: 没有题目",
            ]
        ) + "\n"
        kb = self.make_kb({"qa.txt": content})
        self.assertEqual(kb.qas(), [])
        chunks = kb.chunks()
        self.assertEqual(len(chunks), 1)
        self.assertIn("没有分隔符的普通文本", chunks[0])
        self.assertTrue(kb.has_content())
        self.assertEqual(kb.status, "0 题 / 1 段")
        self.assertIsNone(kb.match("下列哪个是质数"))

    def test_only_txt_md_text_top_level_and_case_insensitive(self):
        files = {
            "a.txt": "甲文件题目内容|答案甲\n",
            "b.md": "乙文件题目内容|答案乙\n",
            "c.text": "丙文件题目内容|答案丙\n",
            "d.TXT": "丁文件题目内容|答案丁\n",
            "e.json": "戊文件题目内容|答案戊\n",
            "f": "己文件题目内容|答案己\n",
            "sub/g.txt": "庚文件题目内容|答案庚\n",
            "sub.txt/h.txt": "辛文件题目内容|答案辛\n",
        }
        kb = self.make_kb(files)
        accepted = ["a.txt", "b.md", "c.text", "d.TXT"]
        self.assertEqual(
            kb.qas(),
            [
                ("甲文件题目内容", "答案甲"),
                ("乙文件题目内容", "答案乙"),
                ("丙文件题目内容", "答案丙"),
                ("丁文件题目内容", "答案丁"),
            ],
        )
        self.assertEqual(
            kb.file_list(),
            [{"name": name, "size": len(files[name].encode("utf-8"))} for name in accepted],
        )
        # Every accepted file's QA is matchable; nested / other files are not.
        self.assertEqual(kb.match("乙文件题目内容"), ("乙文件题目内容", "答案乙"))
        self.assertEqual(kb.match("丁文件题目内容"), ("丁文件题目内容", "答案丁"))
        self.assertIsNone(kb.match("庚文件题目内容"))
        self.assertIsNone(kb.match("戊文件题目内容"))
        joined = "".join(kb.chunks())
        self.assertIn("甲文件题目内容", joined)
        self.assertNotIn("庚", joined)
        self.assertNotIn("戊", joined)

    def test_file_list_is_sorted_and_non_recursive(self):
        files = {
            "z.txt": "Z 文件题目内容|答案Z\n",
            "a.md": "A 文件题目内容|答案A\n",
            "m.txt": "M 文件题目内容|答案M\n",
            "nested/deep.txt": "深 文件题目内容|答案深\n",
        }
        kb = self.make_kb(files, name="sorted")
        self.assertEqual(
            [entry["name"] for entry in kb.file_list()],
            ["a.md", "m.txt", "z.txt"],
        )

    def test_malformed_utf8_is_replaced_not_fatal(self):
        good = "下列哪个是质数|答案\n".encode("utf-8")
        bad = b"\xff\xfe" + good
        binary = b"abc\x00def\n"
        kb = self.make_kb({"good.txt": bad, "binary.txt": binary})
        qas = kb.qas()
        self.assertEqual(len(qas), 1)
        self.assertEqual(qas[0][1], "答案")
        self.assertTrue(qas[0][0].startswith("\ufffd\ufffd"))
        self.assertTrue(qas[0][0].endswith("下列哪个是质数"))
        # The replacement characters are not punctuation, so the question is
        # still matchable through the containment floor (0.8 >= 0.72).
        self.assertEqual(kb.match("下列哪个是质数"), qas[0])
        self.assertEqual(len(kb.chunks()), 2)
        self.assertNotIn("abc", kb.retrieve("下列哪个是质数"))


class MatchTests(KnowledgeBaseTestCase):
    def test_numeric_operators_and_parentheses_cannot_share_a_direct_answer(self):
        bank = self.make_kb({"math.txt": (
            "计算表达式 12+3 的值是多少？|15\n"
            "计算表达式 12-3 的值是多少？|9\n"
            "请计算下面的算式 (12+3)*4 的结果|60\n"
            "请计算下面的算式 12+3*4 的结果|24\n"
            "请计算下面的算式 1.2+3 的结果|4.2\n"
        )})
        self.assertEqual(bank.match("计算表达式 12 - 3 的值是多少？")[1], "9")
        self.assertEqual(bank.match("计算表达式 12＋3 的值是多少？")[1], "15")
        self.assertEqual(bank.match("请计算下面的算式 12+3×4 的结果")[1], "24")
        self.assertEqual(bank.match("请计算下面的算式 (12 + 3) × 4 的结果")[1], "60")
        self.assertEqual(bank.match("请计算下面的算式 1.2+3 的结果")[1], "4.2")
        for expr in ("12/3", "123", "12=3", "12%3", "12+30", "1.2+3"):
            with self.subTest(expr=expr):
                self.assertIsNone(bank.match(f"计算表达式 {expr} 的值是多少？"))

    def test_long_query_reuses_grams_and_keeps_the_first_best_answer(self):
        query = "关于自然界中的植物光合作用" * 100
        data = "".join(f"完全无关的问题编号{n}|other\n" for n in range(300))
        data += f"{query}|first\n{query}|second\n"
        bank = self.make_kb({"large.txt": data})
        bank.reload()
        original = knowledge._grams_from_normalized
        with mock.patch.object(knowledge, "_grams_from_normalized", wraps=original) as grams:
            self.assertEqual(bank.match(query), (query, "first"))
            self.assertLessEqual(sum(c.args[0] == query for c in grams.call_args_list), 2)

    def setUp(self) -> None:
        super().setUp()
        self.kb = self.make_kb(
            {
                "qa.txt": "\n".join(
                    [
                        "下列哪个是质数？|2",
                        "光合作用主要发生在叶绿体中=>叶绿体",
                        "牛顿第一定律的内容是什么|惯性定律",
                        "What is the capital of France?|Paris",
                    ]
                )
                + "\n"
            },
            name="match",
        )

    def test_exact_and_normalized_variants_hit(self):
        expected = ("下列哪个是质数？", "2")
        for query in [
            "下列哪个是质数？",
            "下列哪个是质数",
            "下列哪个是质数?",
            "  下列哪个是质数？！  ",
            # Containment floor: the normalized QA question is inside the query.
            "下列哪个是质数呢",
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.kb.match(query), expected)

    def test_containment_in_both_directions(self):
        photosynthesis = ("光合作用主要发生在叶绿体中", "叶绿体")
        for query in [
            "光合作用主要发生在叶绿体中",
            "光合作用主要发生在叶绿体中呢",
            "光合作用主要发生在叶绿体中吗",
            "光合作用主要发生在叶绿体",
            "光合作用主要发生在",
            "光合作用主要发生",
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.kb.match(query), photosynthesis)

    def test_english_questions_are_case_and_punctuation_insensitive(self):
        expected = ("What is the capital of France?", "Paris")
        for query in [
            "What is the capital of France?",
            "what is the capital of france",
            "  WHAT IS THE CAPITAL OF FRANCE!!! ",
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.kb.match(query), expected)

    def test_similar_but_below_threshold_does_not_match(self):
        for query in [
            "牛顿第一定律是什么呢",  # Jaccard 7/12
            "牛顿第二定律的公式是什么",  # Jaccard 6/16
            "光合作用主要发生在哪里",  # Jaccard 8/14
            "What is the capital of Germany?",  # Jaccard 18/29
        ]:
            with self.subTest(query=query):
                self.assertIsNone(self.kb.match(query))

    def test_short_or_unrelated_questions_do_not_match(self):
        for query in [
            "质数",  # normalized length 2 < 5
            "下列哪个",  # normalized length 4 < 5, even though contained
            "质数的说法",  # 5 chars, Jaccard 1/9
            "完全无关的问题",
            "量子纠缠",
            "",
            "   ",
            "？！。，",
            None,
        ]:
            with self.subTest(query=query):
                self.assertIsNone(self.kb.match(query))

    def test_five_character_query_can_match_via_containment(self):
        # Target length is 5 (allowed), and it is contained in the QA question.
        self.assertEqual(self.kb.match("下列哪个是"), ("下列哪个是质数？", "2"))
        self.assertEqual(self.kb.match("牛顿第一定律"), ("牛顿第一定律的内容是什么", "惯性定律"))


class MatchThresholdTests(KnowledgeBaseTestCase):
    def test_just_below_threshold_scores_5_of_7_and_misses(self):
        kb = self.make_kb({"a.txt": "甲乙丙丁戊己庚|答案一\n"}, name="below")
        # query 甲乙丙丁戊己辛: 5 shared of 6+6 bigrams -> 5/7 = 0.714 < 0.72.
        self.assertIsNone(kb.match("甲乙丙丁戊己辛"))

    def test_at_or_above_threshold_scores_6_of_8_and_hits(self):
        kb = self.make_kb({"a.txt": "甲乙丙丁戊己庚辛|答案二\n"}, name="above")
        # query 甲乙丙丁戊己庚壬: 6 shared of 7+7 bigrams -> 6/8 = 0.75 >= 0.72.
        self.assertEqual(kb.match("甲乙丙丁戊己庚壬"), ("甲乙丙丁戊己庚辛", "答案二"))

    def test_jaccard_0_8_hits(self):
        kb = self.make_kb({"a.txt": "abcdefghij|X\n"}, name="j08")
        self.assertEqual(kb.match("abcdefghik"), ("abcdefghij", "X"))
        self.assertEqual(kb.match("ABCDEFGHIK"), ("abcdefghij", "X"))
        self.assertEqual(kb.match("abcdefgh"), ("abcdefghij", "X"))
        self.assertEqual(kb.match("abcdefghijk"), ("abcdefghij", "X"))
        self.assertIsNone(kb.match("abcdefghxy"))

    def test_tie_keeps_first_entry_and_file_order(self):
        kb = self.make_kb(
            {
                "a.txt": "甲乙丙丁戊己庚辛|答案甲\n",
                "b.txt": "甲乙丙丁戊己庚壬|答案乙\n",
            },
            name="tie_files",
        )
        # Both score 6/8 = 0.75; sorted file order keeps a.txt first.
        self.assertEqual(kb.match("甲乙丙丁戊己庚癸"), ("甲乙丙丁戊己庚辛", "答案甲"))

    def test_better_later_entry_wins(self):
        kb = self.make_kb(
            {
                "a.txt": "甲乙丙丁戊己庚辛|答案甲\n",
                "b.txt": "甲乙丙丁戊己庚癸|答案乙\n",
            },
            name="better_later",
        )
        # a.txt scores 0.75, b.txt scores 1.0 -> the second entry wins.
        self.assertEqual(kb.match("甲乙丙丁戊己庚癸"), ("甲乙丙丁戊己庚癸", "答案乙"))

    def test_duplicate_questions_keep_first_answer(self):
        kb = self.make_kb(
            {"dup.txt": "同样的题目内容呢|答案一\n同样的题目内容呢|答案二\n"},
            name="dup",
        )
        self.assertEqual(kb.match("同样的题目内容呢"), ("同样的题目内容呢", "答案一"))


class RetrieveTests(KnowledgeBaseTestCase):
    def test_hit_and_irrelevant_queries(self):
        content = (
            "光合作用是绿色植物利用光能，把二氧化碳和水转化成有机物并释放氧气的过程。\n"
            "细胞呼吸是细胞分解有机物释放能量的过程。\n"
        )
        kb = self.make_kb({"bio.txt": content}, name="bio")
        expected = (
            "光合作用是绿色植物利用光能，把二氧化碳和水转化成有机物并释放氧气的过程。\n"
            "细胞呼吸是细胞分解有机物释放能量的过程。"
        )
        self.assertEqual(kb.chunks(), [expected])
        # 4 of the 6 query bigrams are covered (0.667 >= 0.40).
        self.assertEqual(kb.retrieve("光合作用是什么？"), expected)
        for query in [
            "牛顿第二定律的公式是什么",
            "秦始皇统一六国",
            "quantum entanglement",
            "今天天气怎么样",
            "",
            "？！。，",
            None,
        ]:
            with self.subTest(query=query):
                self.assertEqual(kb.retrieve(query), "")

    def test_only_the_relevant_chunk_is_returned(self):
        p1 = "光合作用是绿色植物制造有机物的过程。"
        p2 = "细胞呼吸是细胞分解有机物释放能量的过程。"
        chars = ["甲"] * 1300
        chars[10:10 + len(p1)] = list(p1)
        chars[600:600 + len(p2)] = list(p2)
        kb = self.make_kb({"doc.txt": "".join(chars)}, name="multi")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 500, 460])
        self.assertEqual(kb.retrieve("光合作用"), chunks[0])
        self.assertEqual(kb.retrieve("细胞呼吸"), chunks[1])

    def test_cover_threshold_boundaries(self):
        # 2 of 5 query bigrams = 0.40 exactly -> kept.
        kb = self.make_kb({"doc.txt": "甲乙X丙丁"}, name="cover_40")
        self.assertEqual(kb.retrieve("甲乙丙丁戊己"), "甲乙X丙丁")

        # 1 of 5 = 0.20 -> dropped.
        kb = self.make_kb({"doc.txt": "甲乙X"}, name="cover_20")
        self.assertEqual(kb.retrieve("甲乙丙丁戊己"), "")

        # 3 of 7 = 0.4286 -> kept.
        kb = self.make_kb({"doc.txt": "一二甲三四乙五六丙"}, name="cover_428")
        self.assertEqual(kb.retrieve("一二三四五六七八"), "一二甲三四乙五六丙")

        # 2 of 7 = 0.2857 -> dropped.
        kb = self.make_kb({"doc.txt": "一二甲三四乙"}, name="cover_285")
        self.assertEqual(kb.retrieve("一二三四五六七八"), "")

    def test_exact_containment_bonus_for_six_char_queries(self):
        # chunk0: scattered query bigrams, 15 grams -> score 5/sqrt(16) = 1.25.
        # chunk1: exact normalized query, 321 grams -> 5/sqrt(322) + 10.
        # Without the +10 bonus chunk0 would win; with it chunk1 wins.
        query = "牛顿第一定律"
        scattered = "牛顿甲顿第乙第一丙一定丁定律"
        distinct = "".join(chr(0x5000 + i) for i in range(314))
        text = scattered + "填" * 586 + query + distinct
        self.assertEqual(len(text), 920)
        self.assertEqual(text.index(query), 600)
        kb = self.make_kb({"doc.txt": text}, name="exact6")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 500])
        self.assertNotIn(knowledge.normalize(query), knowledge.normalize(chunks[0]))
        self.assertIn(knowledge.normalize(query), knowledge.normalize(chunks[1]))
        result = kb.retrieve(query)
        self.assertEqual(result, chunks[1] + "\n---\n" + chunks[0])
        self.assertEqual(kb.retrieve(query, max_chunks=1), chunks[1])

    def test_exact_containment_requires_at_least_six_normalized_chars(self):
        # Same setup, but the query is 5 chars and sits contiguously at the
        # start of chunk0 (which has 499 grams).  If a 5-char query got the
        # exact +10 bonus, chunk0 would win; Java only grants it for len >= 6,
        # so chunk1 (93 grams -> 4/sqrt(94) ~ 0.41 > 4/sqrt(500) ~ 0.18) wins.
        query = "甲乙丙丁戊"
        distinct = "".join(chr(0x5000 + i) for i in range(495))
        scattered = "甲乙X乙丙Y丙丁Z丁戊"
        text = query + distinct + "填" * 100 + scattered + "填" * 308
        self.assertEqual(len(text), 919)
        kb = self.make_kb({"doc.txt": text}, name="exact5")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 499])
        self.assertEqual(len(knowledge.normalize(query)), 5)
        self.assertIn(knowledge.normalize(query), knowledge.normalize(chunks[0]))
        result = kb.retrieve(query)
        self.assertEqual(result, chunks[1] + "\n---\n" + chunks[0])

    def test_equal_scores_keep_chunk_order(self):
        # chunk0 = 关键词 + 甲*417 + 丙*80 -> 6 unique bigrams.
        # chunk1 = 丙*80 + 关键词 + 乙*417 -> 6 unique bigrams.
        # Both cover the query fully and score 2/sqrt(7); chunk0 stays first.
        text = "关键词" + "甲" * 417 + "丙" * 80 + "关键词" + "乙" * 417
        self.assertEqual(len(text), 920)
        kb = self.make_kb({"doc.txt": text}, name="tie_chunks")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 500])
        self.assertEqual(kb.retrieve("关键词"), chunks[0] + "\n---\n" + chunks[1])
        self.assertEqual(kb.retrieve("关键词", max_chunks=1), chunks[0])
        # The trailing chunk contains no query bigram and is dropped.
        self.assertEqual(len(kb.chunks()), 2)

    def test_max_chunks_and_max_chars_follow_java(self):
        chars = ["甲"] * 1400
        for pos in (10, 650, 1100):
            chars[pos:pos + 3] = list("关键词")
        kb = self.make_kb({"doc.txt": "".join(chars)}, name="mc")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 500, 500, 140])
        c0, c1, c2 = chunks[0], chunks[1], chunks[2]
        self.assertNotIn("关键词", chunks[3])

        # Defaults: max_chunks=4, max_chars=2500 -> the three matching chunks.
        self.assertEqual(kb.retrieve("关键词"), c0 + "\n---\n" + c1 + "\n---\n" + c2)

        self.assertEqual(kb.retrieve("关键词", max_chunks=1), c0)
        self.assertEqual(kb.retrieve("关键词", max_chunks=2), c0 + "\n---\n" + c1)
        self.assertEqual(kb.retrieve("关键词", max_chunks=0), "")
        self.assertEqual(kb.retrieve("关键词", max_chunks=-1), "")

        # max_chars is checked *after* appending (Java parity): the chunk that
        # reaches/exceeds the limit is still included in full.
        two = c0 + "\n---\n" + c1
        three = c0 + "\n---\n" + c1 + "\n---\n" + c2
        cases = [
            (1, c0),
            (500, c0),
            (501, two),
            (1000, two),
            (1001, three),
            (2500, three),
        ]
        for max_chars, expected in cases:
            with self.subTest(max_chars=max_chars):
                self.assertEqual(kb.retrieve("关键词", max_chars=max_chars), expected)

    def test_default_max_chunks_is_four(self):
        chars = ["甲"] * 2000
        for pos in (10, 650, 1100, 1550, 1900):
            chars[pos:pos + 3] = list("关键词")
        kb = self.make_kb({"doc.txt": "".join(chars)}, name="defaults")
        chunks = kb.chunks()
        self.assertEqual([len(c) for c in chunks], [500, 500, 500, 500, 320])
        for chunk in chunks:
            self.assertIn("关键词", chunk)
        expected_four = "\n---\n".join(chunks[:4])
        self.assertEqual(kb.retrieve("关键词"), expected_four)
        self.assertEqual(kb.retrieve("关键词", max_chunks=5), "\n---\n".join(chunks))

    def test_empty_knowledge_base_returns_empty_string(self):
        kb = self.make_kb({}, name="empty")
        self.assertEqual(kb.retrieve("任意问题"), "")
        self.assertIsNone(kb.match("任意问题"))


class SnapshotAndStatusTests(KnowledgeBaseTestCase):
    def test_qas_and_chunks_return_copies(self):
        kb = self.make_kb(
            {"qa.txt": "下列哪个是质数？|2\n光合作用是绿色植物制造有机物的过程。\n"},
            name="copies",
        )
        qas = kb.qas()
        qas.append(("伪造的题目内容", "伪造的答案"))
        self.assertEqual(kb.qas(), [("下列哪个是质数？", "2")])
        chunks = kb.chunks()
        chunks.clear()
        self.assertEqual(len(kb.chunks()), 1)

    def test_has_content_with_notes_only_and_whitespace_only(self):
        notes = self.make_kb(
            {"notes.txt": "光合作用是绿色植物制造有机物的过程。\n"}, name="notes"
        )
        self.assertEqual(notes.qas(), [])
        self.assertTrue(notes.has_content())
        self.assertEqual(notes.status, "0 题 / 1 段")
        self.assertEqual(notes.retrieve("光合作用"), "光合作用是绿色植物制造有机物的过程。")

        blank = self.make_kb({"blank.txt": "   \n\n\t\n"}, name="blank")
        self.assertEqual(blank.chunks(), [])
        self.assertEqual(blank.qas(), [])
        self.assertFalse(blank.has_content())
        self.assertEqual(blank.status, "0 题 / 0 段")
        self.assertEqual(blank.retrieve("光合作用"), "")

    def test_dir_attribute_and_str_path_accepted(self):
        path = self.kb_path("path_attr")
        self.write_file(path / "qa.txt", "下列哪个是质数？|2\n")
        kb = knowledge.KnowledgeBase(str(path))
        self.assertIsInstance(kb.dir, Path)
        self.assertEqual(kb.dir, path)
        self.assertEqual(kb.match("下列哪个是质数？"), ("下列哪个是质数？", "2"))


class ReloadTests(KnowledgeBaseTestCase):
    def test_file_added_mid_load_is_found_by_the_next_query(self):
        bank = self.make_kb({"first.txt": "第一份文本的内容"})
        chunk = knowledge.chunk_text

        def append_second(text):
            self.write_file(bank.dir / "late.txt", "后来增加的一道题|found")
            return chunk(text)

        with mock.patch.object(knowledge, "chunk_text", side_effect=append_second):
            bank.reload()
        self.assertEqual(bank.match("后来增加的一道题"), ("后来增加的一道题", "found"))

    def test_same_size_edit_is_detected_only_when_mtime_changes(self):
        path = self.kb_path("mtime")
        a = self.write_file(path / "a.txt", "题目一测试内容|答案甲\n")
        kb = knowledge.KnowledgeBase(path)
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案甲"))

        # Rewrite with the same byte size and restore the original mtime: the
        # signature is unchanged, so the cached answer is still returned.
        stat = a.stat()
        self.write_file(a, "题目一测试内容|答案乙\n")
        os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(a.stat().st_size, stat.st_size)
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案甲"))

        # reload() forces a re-read even though the signature matches.
        kb.reload()
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案乙"))

        # A later edit with a different mtime is picked up automatically.
        self.write_file(a, "题目一测试内容|答案丙\n")
        self.bump_mtime(a)
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案丙"))

    def test_auto_reload_on_add_append_delete_rename_and_replace(self):
        path = self.kb_path("changes")
        a = self.write_file(path / "a.txt", "题目一测试内容|答案甲\n")
        kb = knowledge.KnowledgeBase(path)

        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案甲"))
        self.assertIsNone(kb.match("题目二测试内容"))
        self.assertEqual(kb.status, "1 题 / 1 段")

        # Adding a file is picked up on the next query.
        b = self.write_file(path / "b.txt", "题目二测试内容|答案乙\n")
        self.assertEqual(kb.match("题目二测试内容"), ("题目二测试内容", "答案乙"))
        # Separate files no longer share a reference chunk.
        self.assertEqual(kb.status, "2 题 / 2 段")

        # Appending a line to an existing file is picked up as well.
        self.write_file(a, "题目一测试内容|答案甲\n题目三测试内容|答案丙\n")
        self.assertEqual(kb.match("题目三测试内容"), ("题目三测试内容", "答案丙"))
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案甲"))
        self.assertEqual(kb.status, "3 题 / 2 段")

        # Deleting a file removes its entries.
        b.unlink()
        self.assertIsNone(kb.match("题目二测试内容"))
        self.assertEqual(
            [question for question, _ in kb.qas()],
            ["题目一测试内容", "题目三测试内容"],
        )

        # Renaming a file keeps its entries and updates file_list().
        c = path / "c.txt"
        a.rename(c)
        self.assertEqual(kb.match("题目一测试内容"), ("题目一测试内容", "答案甲"))
        self.assertEqual([entry["name"] for entry in kb.file_list()], ["c.txt"])

        # Replacing a file's content drops the old entries (new size -> new
        # signature even when the mtime resolution is coarse).
        self.write_file(c, "题目四五六七八九十|答案丁\n")
        self.assertIsNone(kb.match("题目一测试内容"))
        self.assertEqual(kb.match("题目四五六七八九十"), ("题目四五六七八九十", "答案丁"))
        self.assertEqual(kb.status, "1 题 / 1 段")

    def test_retrieve_auto_reloads_when_notes_change(self):
        path = self.kb_path("notes_reload")
        notes = self.write_file(path / "notes.txt", "光合作用是绿色植物制造有机物的过程。\n")
        kb = knowledge.KnowledgeBase(path)

        self.assertEqual(kb.retrieve("光合作用"), "光合作用是绿色植物制造有机物的过程。")
        self.assertEqual(kb.status, "0 题 / 1 段")

        # Replace the notes with a different-size file about another topic.
        self.write_file(notes, "细胞呼吸是细胞分解有机物释放能量的过程。\n")
        self.assertEqual(kb.retrieve("光合作用"), "")
        self.assertEqual(kb.retrieve("细胞呼吸"), "细胞呼吸是细胞分解有机物释放能量的过程。")

        # Deleting the notes leaves an empty (but loaded) base.
        notes.unlink()
        self.assertEqual(kb.retrieve("细胞呼吸"), "")
        self.assertFalse(kb.has_content())
        self.assertEqual(kb.status, "0 题 / 0 段")

        # And adding a file again is detected automatically.
        self.write_file(path / "new.txt", "光合作用是绿色植物制造有机物的过程。\n")
        self.assertEqual(kb.retrieve("光合作用"), "光合作用是绿色植物制造有机物的过程。")
        self.assertEqual(kb.status, "0 题 / 1 段")

    def test_existing_empty_directory_quirk(self):
        # Java starts with signature "" and an empty existing directory also
        # has signature "", so nothing is loaded until a file appears or
        # reload() is called: status reads "未加载" and has_content() is False.
        path = self.kb_path("empty_existing")
        kb = knowledge.KnowledgeBase(path)
        self.assertEqual(kb.file_list(), [])
        self.assertFalse(kb.has_content())
        self.assertEqual(kb.status, "未加载")
        self.assertIsNone(kb.match("下列哪个是质数？"))
        self.assertEqual(kb.retrieve("下列哪个是质数？"), "")
        self.assertEqual(list(path.iterdir()), [])
        self.assertEqual(kb.status, "未加载")

        kb.reload()
        self.assertEqual(kb.status, "0 题 / 0 段")
        self.assertFalse(kb.has_content())
        self.assertIsNone(kb.match("下列哪个是质数？"))
        self.assertEqual(kb.retrieve("下列哪个是质数？"), "")

        # Once a file is added, the next query triggers a load.
        self.write_file(path / "a.txt", "下列哪个是质数？|2\n")
        self.assertEqual(kb.status, "1 题 / 1 段")
        self.assertTrue(kb.has_content())
        self.assertEqual(kb.match("下列哪个是质数？"), ("下列哪个是质数？", "2"))

    def test_missing_directory_is_created_by_load_not_by_file_list(self):
        missing = self.root / "does_not_exist" / "kb"
        kb = knowledge.KnowledgeBase(missing)
        self.assertFalse(missing.exists())
        # file_list() is a pure inspection helper: no mkdir, no load.
        self.assertEqual(kb.file_list(), [])
        self.assertFalse(missing.exists())

        # Any loading API creates the directory (mkdir -p) and reports 0/0.
        self.assertIsNone(kb.match("下列哪个是质数？"))
        self.assertTrue(missing.is_dir())
        self.assertEqual(kb.status, "0 题 / 0 段")
        self.assertFalse(kb.has_content())
        self.assertEqual(kb.file_list(), [])
        self.assertEqual(kb.retrieve("下列哪个是质数？"), "")


class LimitTests(KnowledgeBaseTestCase):
    def test_default_limits_values(self):
        self.assertEqual(knowledge.MAX_FILE_BYTES, 2_000_000)
        self.assertEqual(knowledge.MAX_TOTAL_CHARS, 5_000_000)
        self.assertEqual(knowledge.TEXT_EXTENSIONS, (".txt", ".md", ".text"))

    def test_real_file_size_cap_two_megabytes(self):
        # A file of exactly 2,000,000 bytes is read; 2,000,001 bytes is skipped.
        qa_line = "水的沸点是多少度|100"
        qa_bytes = qa_line.encode("utf-8")
        padding = b" " * (2_000_000 - len(qa_bytes) - 1)
        exact = qa_bytes + padding + b"\n"
        self.assertEqual(len(exact), 2_000_000)

        huge_line = "太阳系最大行星是木星|木星"
        huge_bytes = huge_line.encode("utf-8")
        huge = huge_bytes + b"\n" + b"z" * (2_000_001 - len(huge_bytes) - 1)
        self.assertEqual(len(huge), 2_000_001)

        kb = self.make_kb({"exact.txt": exact, "huge.txt": huge}, name="real_cap")
        self.assertEqual(kb.qas(), [("水的沸点是多少度", "100")])
        self.assertEqual(kb.match("水的沸点是多少度"), ("水的沸点是多少度", "100"))
        self.assertIsNone(kb.match("太阳系最大行星是木星"))
        self.assertEqual(kb.retrieve("太阳系最大行星是木星"), "")
        self.assertEqual(
            kb.file_list(),
            [{"name": "exact.txt", "size": 2_000_000}, {"name": "huge.txt", "size": 2_000_001}],
        )
        joined = "".join(kb.chunks())
        self.assertIn("水的沸点是多少度", joined)
        self.assertNotIn("太阳系", joined)
        self.assertNotIn("z", joined)

    def test_file_size_cap_override_and_boundary(self):
        base = "边界文件题目内容|答案边".encode("utf-8")
        self.assertEqual(len(base), 34)
        exact = base + b" " * 65 + b"\n"  # 100 bytes -> accepted
        over = base + b" " * 66 + b"\n"  # 101 bytes -> skipped
        self.assertEqual(len(exact), 100)
        self.assertEqual(len(over), 101)

        with mock.patch.object(knowledge, "MAX_FILE_BYTES", 100):
            kb = self.make_kb(
                {
                    "exact100.txt": exact,
                    "over101.txt": over,
                    "small.txt": "题目小文件内容|答案小\n",
                },
                name="filecap_mixed",
            )
            self.assertEqual(
                kb.qas(),
                [("边界文件题目内容", "答案边"), ("题目小文件内容", "答案小")],
            )
            self.assertEqual(kb.match("边界文件题目内容"), ("边界文件题目内容", "答案边"))
            self.assertEqual(kb.match("题目小文件内容"), ("题目小文件内容", "答案小"))

            # The small file shares only "文件" and "内容" with the skipped
            # question: match score 2/11 and retrieval coverage 2/7 = 0.286
            # are both below their thresholds, so the skipped file is
            # invisible to match() and retrieve() as well.
            kb2 = self.make_kb(
                {"over101.txt": over, "small.txt": "小文件测试内容|答案小\n"},
                name="filecap_over",
            )
            self.assertEqual(kb2.qas(), [("小文件测试内容", "答案小")])
            self.assertIsNone(kb2.match("边界文件题目内容"))
            self.assertEqual(kb2.retrieve("边界文件题目内容"), "")
            self.assertEqual(
                kb2.file_list(),
                [{"name": "over101.txt", "size": 101}, {"name": "small.txt", "size": 32}],
            )

    def test_total_chars_cap_override(self):
        a_content = "".join(f"题目{i}三四五六|答{i}\n" for i in range(1, 5))
        b_content = "题目九三四五六|答九\n"
        # Each line is 10 chars; Java adds len(line) + 1, so 11 per line and
        # the "total > cap" check happens at the start of each line.

        with mock.patch.object(knowledge, "MAX_TOTAL_CHARS", 21):
            kb = self.make_kb({"a.txt": a_content, "b.txt": b_content}, name="cap21")
            # line1 total 0 -> 11; line2 11 -> 22; line3 sees 22 > 21 -> stop.
            self.assertEqual(
                kb.qas(),
                [("题目1三四五六", "答1"), ("题目2三四五六", "答2")],
            )
            self.assertEqual(
                kb.chunks(), ["题目1三四五六|答1\n题目2三四五六|答2"]
            )
            joined = "".join(kb.chunks())
            self.assertNotIn("题目九", joined)
            self.assertNotIn("答九", joined)
            self.assertIsNone(kb.match("题目九三四五六"))
            self.assertIsNone(kb.match("题目3三四五六"))

        with mock.patch.object(knowledge, "MAX_TOTAL_CHARS", 22):
            kb = self.make_kb({"a.txt": a_content, "b.txt": b_content}, name="cap22")
            # 22 > 22 is false, so line3 is still read (total 33); line4 and
            # the whole of b.txt are then skipped.
            self.assertEqual(
                kb.qas(),
                [
                    ("题目1三四五六", "答1"),
                    ("题目2三四五六", "答2"),
                    ("题目3三四五六", "答3"),
                ],
            )
            self.assertEqual(
                kb.chunks(),
                ["题目1三四五六|答1\n题目2三四五六|答2\n题目3三四五六|答3"],
            )
            joined = "".join(kb.chunks())
            self.assertNotIn("题目九", joined)
            self.assertNotIn("答九", joined)
            self.assertIsNone(kb.match("题目九三四五六"))
            self.assertEqual(kb.match("题目3三四五六"), ("题目3三四五六", "答3"))


class FlowAndConcurrencyTests(KnowledgeBaseTestCase):
    def test_match_then_retrieve_flow(self):
        # Mirrors Android's QuestionProcessor: try match() first; on a miss,
        # use retrieve() as reference text for the model.
        kb = self.make_kb(
            {
                "qa.txt": "下列哪个是质数？|2\n",
                "notes.txt": (
                    "光合作用是绿色植物利用光能，把二氧化碳和水转化成有机物并释放氧气的过程。\n"
                ),
            },
            name="flow",
        )

        hit = kb.match("下列哪个是质数？")
        self.assertEqual(hit, ("下列哪个是质数？", "2"))
        self.assertEqual(hit[1], "2")

        self.assertIsNone(kb.match("光合作用是什么？"))
        ref = kb.retrieve("光合作用是什么？")
        self.assertNotEqual(ref, "")
        self.assertIn("光合作用", ref)
        self.assertIn("释放氧气", ref)

        self.assertIsNone(kb.match("牛顿第二定律的公式是什么"))
        self.assertEqual(kb.retrieve("牛顿第二定律的公式是什么"), "")

        # A near-miss on the question bank still produces a useful reference
        # chunk (0.5 < 0.72, but coverage is high enough for retrieval).
        self.assertIsNone(kb.match("下列哪个是合数？"))
        self.assertNotEqual(kb.retrieve("下列哪个是合数？"), "")

    def test_concurrent_queries_and_reloads(self):
        kb = self.make_kb(
            {
                "qa.txt": "下列哪个是质数？|2\n",
                "notes.txt": "光合作用是绿色植物利用光能制造有机物的过程。\n",
            },
            name="threads",
        )
        errors = []

        def worker(seed: int) -> None:
            try:
                for i in range(25):
                    if kb.match("下列哪个是质数？") != ("下列哪个是质数？", "2"):
                        raise AssertionError("match returned an unexpected result")
                    if "光合作用" not in kb.retrieve("光合作用是什么？"):
                        raise AssertionError("retrieve returned an unexpected result")
                    _ = kb.status
                    _ = kb.file_list()
                    _ = kb.has_content()
                    if i % 8 == 0:
                        kb.reload()
            except Exception as exc:  # pragma: no cover - only on failure
                errors.append((seed, exc))

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(worker, range(4)))
        self.assertEqual(errors, [])
        self.assertEqual(kb.status, "1 题 / 2 段")


if __name__ == "__main__":
    unittest.main(verbosity=2)
