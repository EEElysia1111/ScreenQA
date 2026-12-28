"""Exercise urllib against a loopback-only stub, with synthetic payloads."""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.seen.append(("GET", self.path))
        self.send_error(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.command, self.path, self.headers, json.loads(body)))
        code, data = self.server.responses.pop(0)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if code == 302:
            self.send_header("Location", "/untrusted")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LocalTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 3)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        p = patch.object(app, "log")
        self.log = p.start()
        self.addCleanup(p.stop)
        proxy = patch("urllib.request.getproxies", return_value={})
        proxy.start()
        self.addCleanup(proxy.stop)
        self.server.seen = []
        self.server.responses = []
        self.cfg = {"base_url": "http://127.0.0.1:%s/v1" % self.server.server_port,
                    "api_key": "not-a-credential"}

    def test_real_post_serialization_and_retry(self):
        answer = {"choices": [{"message": {"content": "测试完成"}, "finish_reason": "stop"}]}
        self.server.responses = [(422, b"PRIVATE"), (200, json.dumps(answer).encode())]
        content, _ = app.ask_vision(self.cfg, "synthetic", (64, 48), timeout=5)
        self.assertEqual(content, "测试完成")
        first, second = self.server.seen
        self.assertEqual(first[:2], ("POST", "/v1/chat/completions"))
        self.assertEqual(first[2].get("Authorization"), "Bearer not-a-credential")
        self.assertEqual(first[2].get_content_type(), "application/json")
        self.assertIn("tools", first[3])
        self.assertNotIn("tools", second[3])
        self.assertEqual(second[3]["messages"], first[3]["messages"])
        self.assertNotIn("PRIVATE", str(self.log.call_args_list))

    def test_redirect_is_refused_without_replaying_credentials(self):
        self.server.responses = [(302, b"PRIVATE")]
        with self.assertRaises(app.ApiError) as error:
            app.call_chat(self.cfg, [], timeout=5)
        self.assertEqual(error.exception.status, 302)
        self.assertIn("重定向", app.friendly_error(error.exception))
        self.assertEqual(len(self.server.seen), 1)

    def test_oversize_and_invalid_utf8_do_not_expose_response(self):
        for data in (b"x" * 101, b"\xffPRIVATE"):
            self.server.responses = [(200, data)]
            with patch.object(app, "MAX_RESPONSE_BYTES", 100), self.assertRaises(app.UserError) as error:
                app.call_chat(self.cfg, [], timeout=5)
            self.assertNotIn("PRIVATE", str(error.exception))


if __name__ == "__main__":
    unittest.main()
