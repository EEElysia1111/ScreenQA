"""Offline protocol and routing tests. No live desktop, user data or HTTP."""
import base64
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app
from knowledge import KnowledgeBase


def reply(content="答案：42", finish="stop", usage=None):
    body = {"choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": usage or {"completion_tokens": 5}}
    return 200, json.dumps(body)


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.log = self.replace(app, "log")
        self.grab = self.replace(app.ImageGrab, "grab", side_effect=AssertionError("desktop accessed"))
        self.post = self.replace(app, "_post_json", return_value=reply())
        self.cfg = app.normalize_config({"api_key": "in-memory-test-value"})

    def replace(self, obj, attr, **kwargs):
        p = patch.object(obj, attr, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def payload(self, index=0):
        return self.post.call_args_list[index].args[2]

    def tearDown(self):
        self.grab.assert_not_called()


class ChatProtocolTests(OfflineCase):
    def test_blank_key_is_rejected_before_request(self):
        with self.assertRaisesRegex(app.UserError, "API Key"):
            app.call_chat({"api_key": "  "}, [])
        self.post.assert_not_called()

    def test_versioned_path_and_headers_are_not_mangled(self):
        self.cfg.update(base_url="https://example.invalid/v1///", model="custom-REASONER")
        body = [{"role": "user", "content": "test"}]
        content, finish, usage = app.call_chat(self.cfg, body, max_tokens=32, timeout=1.5)
        self.assertEqual((content, finish, usage), ("答案：42", "stop", {"completion_tokens": 5}))
        self.assertEqual(self.post.call_args.args[:2],
                         ("https://example.invalid/v1/chat/completions", "in-memory-test-value"))
        self.assertEqual(self.post.call_args.kwargs["timeout"], 1.5)
        self.assertEqual(self.payload(), {"model": "custom-REASONER", "messages": body,
                                          "max_tokens": 32, "stream": False})

    def test_full_endpoint_is_not_appended_twice(self):
        self.cfg["base_url"] = "https://example.invalid/v1/chat/completions/"
        app.call_chat(self.cfg, [])
        self.assertEqual(self.post.call_args.args[0], self.cfg["base_url"].rstrip("/"))

    def test_malformed_or_unsafe_api_urls_stop_before_sending(self):
        for base in ("not-a-url", "http://example.invalid", "file:///tmp/file", "ftp://x",
                     "https://name:pass@host", "https://x.invalid?q=1", "https://x.invalid#here",
                     "https://[broken", "https://x.invalid:90009", "https://exa mple.invalid"):
            with self.subTest(base=base):
                with self.assertRaises(app.UserError):
                    app.call_chat({**self.cfg, "base_url": base}, [])
        self.post.assert_not_called()

    def test_local_loopback_development_endpoint(self):
        for base in ("http://localhost:8080", "http://127.0.0.1:8080/v1", "http://[::1]:9999"):
            app.call_chat(dict(self.cfg, base_url=base), [])
            self.assertEqual(self.post.call_args.args[0], base + "/chat/completions")

    def test_tools_retry_exactly_once_and_do_not_mutate_first_request(self):
        for status in (400, 422):
            self.post.reset_mock()
            self.post.side_effect = [app.ApiError(status, "unsupported"), reply(" ok ")]
            self.assertEqual(app.call_chat(self.cfg, [], tools=[{"type": "test"}])[0], "ok")
            self.assertEqual(self.post.call_count, 2)
            self.assertIn("tools", self.payload(0))
            self.assertNotIn("tools", self.payload(1))
            self.assertEqual(self.payload(0)["temperature"], 0.0)

    def test_no_retry_on_auth_limit_or_server_failure(self):
        for status in (401, 402, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.post.reset_mock()
                self.post.side_effect = app.ApiError(status, "PRIVATE")
                with self.assertRaises(app.ApiError) as error:
                    app.call_chat(self.cfg, [], tools=["test"])
                self.assertIn(str(status), app.friendly_error(error.exception))
                self.post.assert_called_once()

    def test_missing_choice_bad_structure_and_invalid_content_are_errors(self):
        for body in (None, [], {}, {"choices": []}, {"choices": [None]},
                     {"choices": [{"message": None}]}, {"choices": ["bad"]},
                     {"choices": [{"message": {"content": [123]}}]},
                     {"choices": [{"message": {"content": "   "}}]},
                     {"choices": [{"message": {"content": None}}]}):
            with self.subTest(body=body):
                self.post.return_value = 200, json.dumps(body)
                with self.assertRaises(app.UserError):
                    app.call_chat(self.cfg, [])

    def test_untrusted_response_data_is_not_echoed_in_errors_or_logs(self):
        for body in ("PRIVATE", '{"error":{"message":"PRIVATE"}}', '{"error":"PRIVATE"}'):
            with self.subTest(body=body):
                self.post.return_value = 200, body
                with self.assertRaises(app.UserError) as error:
                    app.call_chat(self.cfg, [])
                self.assertNotIn("PRIVATE", app.friendly_error(error.exception))
        self.post.return_value = reply("PRIVATE", finish="PRIVATE",
                                       usage={"text": "PRIVATE", "prompt_tokens": "PRIVATE"})
        app.call_chat(self.cfg, [])
        self.assertNotIn("PRIVATE", str(self.log.call_args_list))
        for exc in (app.ApiError(403, "PRIVATE"), urllib.error.URLError("PRIVATE"),
                    RuntimeError("PRIVATE"), TimeoutError("PRIVATE")):
            self.assertNotIn("PRIVATE", app.friendly_error(exc))

    def test_vision_content_and_reference_disable_search(self):
        answer, usage = app.ask_vision(self.cfg, "encoded", (300, 200), reference="PRIVATE",
                                       allow_search=True)
        self.assertEqual(answer, "答案：42")
        self.assertEqual(usage["completion_tokens"], 5)
        body = self.payload()
        self.assertNotIn("tools", body)
        content = body["messages"][1]["content"]
        self.assertIn("300x200", content[0]["text"])
        self.assertIn("PRIVATE", content[0]["text"])
        self.assertEqual(content[1]["image_url"], {"url": "data:image/jpeg;base64,encoded",
                                                    "detail": "high"})
        self.assertNotIn("PRIVATE", str(self.log.call_args_list))

    def test_empty_length_retries_once_with_thinking_disabled(self):
        self.post.side_effect = [reply("", "length"), reply("done")]
        self.assertEqual(app.ask_vision(self.cfg, "a", (2, 2))[0], "done")
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.payload(1)["thinking"], {"type": "disabled"})
        self.assertEqual(self.payload(1)["tools"], [{"type": "deepseek_web_search"}])

    def test_repeated_empty_length_is_an_error(self):
        self.post.return_value = reply(None, "length")
        with self.assertRaisesRegex(app.UserError, "截断"):
            app.ask_vision(self.cfg, "a", (2, 2))
        self.assertEqual(self.post.call_count, 2)

    def test_cancellation_before_second_request(self):
        self.post.return_value = reply("", "length")
        cancelled = Mock(side_effect=[False, True])
        with self.assertRaisesRegex(app.UserError, "已停止"):
            app.ask_vision(self.cfg, "image", (5, 5), cancelled=cancelled)
        self.post.assert_called_once()

    def test_extract_strips_fence_and_recognizes_empty_sentinel(self):
        for text, expected in (("~~~", "~~~"), ("无题目。", ""), ("没有题目", ""),
                               (" " + chr(96) * 3 + "txt\n数学题\n" + chr(96) * 3, "数学题")):
            self.post.return_value = reply(text)
            self.assertEqual(app.extract_question_text(self.cfg, "image", (2, 2)), expected)
            self.assertNotIn("tools", self.payload(-1))


class RoutingTests(OfflineCase):
    def setUp(self):
        super().setUp()
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path = Path(t.name)
        self.kb = KnowledgeBase(self.path)

    def answer(self, **kwargs):
        return app.answer_for_capture(self.cfg, "image", (80, 40), self.kb, **kwargs)

    def test_no_content_or_disabled_uses_one_visual_call(self):
        self.assertEqual(self.answer()[1]["source"], "model")
        self.assertIn("tools", self.payload())
        (self.path / "book.txt").write_text("文档", encoding="utf-8")
        self.cfg.update(kb_enabled=False, web_search=False)
        self.assertEqual(self.answer()[1]["kb"], False)
        self.assertNotIn("tools", self.payload(1))
        self.assertEqual(self.post.call_count, 2)

    def test_five_character_two_line_bank_hit_avoids_second_request(self):
        (self.path / "bank.txt").write_text("Q: 光年是什么\nA: 长度单位", encoding="utf-8")
        self.post.return_value = reply("光年是什么")
        answer, meta = self.answer()
        self.assertEqual(meta["source"], "qa")
        self.assertEqual(answer, "答案：长度单位\n\n（来自本地题库）")
        self.post.assert_called_once()

    def test_reference_flow_omits_unrelated_files_and_tools(self):
        (self.path / "a.txt").write_text("光合作用是绿色植物利用光能制造有机物。", encoding="utf-8")
        (self.path / "b.txt").write_text("PRIVATE 未命中的其他学科笔记。", encoding="utf-8")
        self.post.side_effect = [reply("光合作用是什么？"), reply()]
        stages = []
        answer, meta = self.answer(on_stage=stages.append)
        self.assertEqual((answer, meta["source"]), ("答案：42", "ref"))
        self.assertEqual(stages, ["读取题目…", "DeepSeek 解题中…"])
        self.assertEqual(self.post.call_count, 2)
        self.assertNotIn("tools", self.payload(1))
        self.assertIn("光合作用", str(self.payload(1)))
        self.assertNotIn("PRIVATE", str(self.payload(1)))

    def test_reference_miss_allows_configured_search(self):
        (self.path / "a.txt").write_text("地球绕着太阳旋转。", encoding="utf-8")
        for transcription in ("无题目", "怎样说明惯性定律？"):
            self.post.reset_mock()
            self.post.side_effect = [reply(transcription), reply()]
            self.assertEqual(self.answer()[1]["source"], "model")
            self.assertNotIn("tools", self.payload(0))
            self.assertIn("tools", self.payload(1))

    def test_authentication_failure_during_transcription_is_not_retried(self):
        (self.path / "a.txt").write_text("本地文档。", encoding="utf-8")
        self.post.side_effect = app.ApiError(401, "PRIVATE")
        with self.assertRaises(app.ApiError):
            self.answer()
        self.post.assert_called_once()

    def test_unsupported_transcription_never_attaches_unrelated_documents(self):
        (self.path / "a.txt").write_text("unrelated-reference", encoding="utf-8")
        self.post.side_effect = [app.ApiError(422), reply()]
        stages = Mock(side_effect=RuntimeError("ui gone"))
        answer, meta = self.answer(on_stage=stages)
        self.assertEqual((answer, meta["source"]), ("答案：42", "model"))
        self.assertEqual(self.post.call_count, 2)
        self.assertNotIn("unrelated-reference", str(self.payload(1)))

    def test_unreadable_kb_does_not_include_exception_text_in_request_or_logs(self):
        with patch.object(self.kb, "has_content", side_effect=OSError("private path")):
            self.assertFalse(self.answer()[1]["kb"])
        self.post.assert_called_once()
        (self.path / "a.txt").write_text("private note", encoding="utf-8")
        self.post.side_effect = [reply("这是一个合成问题"), reply()]
        with patch.object(self.kb, "match", side_effect=OSError("private path")), \
                patch.object(self.kb, "retrieve", side_effect=OSError("private path")):
            self.assertEqual(self.answer()[1]["source"], "model")
        self.assertEqual(self.post.call_count, 3)
        self.assertNotIn("private", str(self.payload(-1)))
        self.assertNotIn("private", str(self.log.call_args_list))

    def test_cancelled_extraction_does_not_start_vision(self):
        (self.path / "a.txt").write_text("本地文档。", encoding="utf-8")
        with self.assertRaisesRegex(app.UserError, "已停止"):
            self.answer(cancelled=lambda: True)
        self.post.assert_not_called()

    def test_nonspecific_bank_entry_cannot_win_by_containment(self):
        (self.path / "a.txt").write_text("数！！！！！|wrong", encoding="utf-8")
        self.assertIsNone(self.kb.match("这是另一道数学题"))

    def test_utf8_bom_and_mixed_colon_prefix(self):
        (self.path / "a.txt").write_text("问：请解释时间12:30的表示方式\n答：时刻12:30\n",
                                         encoding="utf-8-sig")
        self.assertEqual(self.kb.qas(), [("请解释时间12:30的表示方式", "时刻12:30")])

    def test_summary_preserves_operators_and_code_identifiers(self):
        self.assertEqual(app.compact_text("思路如下\n**答案：** a_b > 2 * x，C#"),
                         "答案： a_b > 2 * x，C#")
        self.assertEqual(app.compact_text("> ### **答案：A**"), "答案：A")
        self.assertEqual(app.compact_text("第一题 答案: B"), "答案: B")
        self.assertEqual(app.compact_text("一" * 50), "一" * 40 + "…")
        self.assertEqual(app.compact_text("  "), "已出结果 · 点开")

    def test_image_payload_resizes_composites_and_decodes(self):
        image = app.Image.new("RGBA", (120, 81), (255, 110, 0, 200))
        encoded, size, count = app.encode_image_for_api(image, 60)
        raw = base64.b64decode(encoded)
        self.assertEqual(size, (60, 40))
        self.assertEqual(count, len(raw))
        with app.Image.open(io.BytesIO(raw)) as jpeg:
            self.assertEqual((jpeg.mode, jpeg.size, jpeg.format), ("RGB", size, "JPEG"))
            jpeg.load()


if __name__ == "__main__":
    unittest.main()
