"""Windows 桌面版离线测试。使用合成图片和模拟窗口，不读取桌面或本机配置。"""

import ctypes
import queue
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.log = self.start_patch(app, "log")
        self.post = self.start_patch(app, "_post_json", side_effect=AssertionError("unexpected API call"))
        self.grab = self.start_patch(app.ImageGrab, "grab")
        self.start_patch(app.time, "sleep")

    def start_patch(self, obj, attr, **kwargs):
        p = patch.object(obj, attr, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def make_app(self):
        # 不启动真实 Tk 消息循环，直接检查 worker 与主线程之间的事件。
        a = app.ScreenQAApp.__new__(app.ScreenQAApp)
        a.queue = queue.Queue()
        a.cfg = app.normalize_config({"api_key": "dummy", "kb_enabled": False})
        a._alive = a._paused = a._hotkey_pending = a._local_test = a._picking = False
        a._active_hotkey = a.cfg["hotkey"]
        a._gen = 1
        a.state = "idle"
        a.card_visible = False
        a._overlay_rect = None
        for name in ("pill", "card", "root", "pause_btn", "test_btn", "hotkey_status",
                     "activity_label", "status_label", "pill_label", "_listener"):
            setattr(a, name, Mock())
        return a


class CaptureTest(DesktopTest):
    def setUp(self):
        super().setUp()
        self.start_patch(app, "virtual_screen_rect", return_value=(-800, 0, 1200, 800))
        self.start_patch(app, "list_monitors", return_value=[(-800, 0, 0, 600), (0, 0, 1200, 800)])
        self.monitor = self.start_patch(app, "pick_monitor_rect", return_value=(0, 0, 64, 48))

    def test_missing_damaged_or_offscreen_region_never_falls_back(self):
        for region in (None, [], [1, 2, 3, 4], [1190, 20, 100, 100], [-500, 610, 120, 40],
                       [-1700, 0, 40, 40], ["x", 4, 60, 60]):
            with self.subTest(region=region):
                cfg = app.normalize_config({"capture_mode": "region", "capture_region": region})
                self.assertEqual(cfg["capture_mode"], "region")
                with self.assertRaises(app.CaptureError):
                    app.capture_screen(cfg)
        self.grab.assert_not_called()
        self.monitor.assert_not_called()

    def test_negative_coordinates_and_cross_monitor_region(self):
        for x in (-650, -50):
            cfg = {"capture_mode": "region", "capture_region": [x, 10, 150, 110]}
            self.assertEqual(app.capture_target_rect(cfg), ((x, 10, x + 150, 120), True))

    def test_blank_or_wrong_size_capture_blocks_upload(self):
        for color, size in [("black", (64, 48)), ("white", (64, 48)), ("blue", (64, 48)),
                            ("red", (48, 48))]:
            with self.subTest(color=color):
                a = self.make_app()
                img = app.Image.new("RGB", size, color)
                if color == "black":
                    img.putpixel((0, 0), (1, 2, 0))
                self.grab.return_value = img
                a._worker(1, a.cfg, False)
                event = a.queue.get_nowait()
                self.assertEqual((event[0], event[3]), ("capture_status", "error"))
                self.assertIn("未上传", event[2])
        self.post.assert_not_called()

    def test_permission_error_stays_local(self):
        self.grab.side_effect = PermissionError("private details")
        a = self.make_app()
        a._worker(1, a.cfg, False)
        a._poll_queue()
        text = a.activity_label.configure.call_args.kwargs["text"]
        self.assertIn("系统拒绝截屏", text)
        self.assertNotIn("private details", str(self.log.call_args_list))
        self.post.assert_not_called()
        a.pill.deiconify.assert_not_called()

    def test_no_opaque_picker_on_capture_failure(self):
        a = self.make_app()
        a._picking, a._picker = True, None
        self.grab.side_effect = OSError()
        with patch.object(app.tk, "Toplevel") as window:
            a._open_region_picker()
        window.assert_not_called()
        self.assertFalse(a._picking)
        a.root.deiconify.assert_called_once()

    def test_local_test_does_not_encode_or_upload(self):
        a = self.make_app()
        img = app.Image.new("RGB", (64, 48), "white")
        img.putpixel((1, 1), (0, 0, 0))
        self.grab.return_value = img
        with patch.object(app, "encode_image_for_api") as encode:
            a._worker(1, a.cfg, True)
        encode.assert_not_called()
        self.post.assert_not_called()
        event = a.queue.get_nowait()
        self.assertEqual(event[3], "ok")
        self.assertIn("64 × 48", event[2])

    def test_normal_capture_still_works_without_logging_answer(self):
        a = self.make_app()
        img = app.Image.new("RGB", (64, 48), "white")
        img.putpixel((1, 1), (0, 0, 0))
        self.grab.return_value = img
        a.state = "busy"
        with patch.object(app, "ask_vision", return_value=("PRIVATE ANSWER", {})), \
                patch.object(a, "_show_pill"):
            a._worker(1, a.cfg, False)
            a._poll_queue()
        self.assertEqual(a.full_text, "PRIVATE ANSWER")
        self.assertNotIn("PRIVATE ANSWER", str(self.log.call_args_list))

    def test_kb_match_log_omits_content(self):
        kb = Mock()
        kb.match.return_value = ("PRIVATE QUESTION", "PRIVATE ANSWER")
        with patch.object(app, "extract_question_text", return_value="PRIVATE QUESTION"):
            result, meta = app.answer_for_capture({}, "unused", (64, 48), kb)
        self.assertIn("PRIVATE ANSWER", result)
        self.assertEqual(meta["source"], "qa")
        self.assertNotIn("PRIVATE", str(self.log.call_args_list))


class ControlTest(DesktopTest):
    def test_conflict_keeps_old_registration_and_same_spec_can_retry(self):
        api = self.start_patch(app, "user32")
        api.RegisterHotKey.side_effect = [True, False, True]
        ok, error = Mock(), Mock()
        listener = app.HotkeyListener("ctrl+alt+q", Mock(), ok, error)
        listener.hwnd = 123
        listener._reload_now()
        listener.reload("ctrl+alt+j")
        with patch.object(ctypes, "get_last_error", return_value=1409):
            listener._reload_now()
        self.assertIn("占用", error.call_args.args[0])
        api.UnregisterHotKey.assert_not_called()
        self.assertEqual(listener.hotkey, "ctrl+alt+q")
        listener.reload("ctrl+alt+j")
        listener._reload_now()
        api.UnregisterHotKey.assert_called_once_with(123, app.HOTKEY_ID)
        self.assertEqual(listener.hotkey, "ctrl+alt+j")

    def test_paused_listener_releases_and_ignores_late_messages(self):
        api = self.start_patch(app, "user32")
        fired = Mock()
        listener = app.HotkeyListener("ctrl+alt+q", fired, Mock(), Mock())
        listener.hwnd = 123
        listener._reload_now()
        listener.reload("")
        listener._reload_now()
        api.UnregisterHotKey.assert_called_once_with(123, app.HOTKEY_ID)
        listener._wndproc(123, app.WM_HOTKEY, app.HOTKEY_ID, 0)
        fired.assert_not_called()

    def test_pause_discards_late_progress_and_result(self):
        a = self.make_app()
        a.state = "busy"
        a.toggle_pause()
        a._listener.reload.assert_called_once_with("")
        a.queue.put(("hotkey_ready", ""))
        a.queue.put(("thinking", 1, (0, 0, 500, 500), "old"))
        a.queue.put(("answer", 1, "old"))
        a.queue.put(("error", 1, "old"))
        a.queue.put(("hotkey", False))
        a._poll_queue()
        self.assertTrue(a._paused)
        self.assertIsNone(a._overlay_rect)
        self.assertEqual(a.state, "idle")
        self.assertFalse(a.full_text)
        a.pill.deiconify.assert_not_called()
        self.grab.assert_not_called()

    def test_queued_local_test_does_not_turn_into_upload(self):
        a = self.make_app()
        a.toggle_local_test()
        a._enqueue_hotkey()
        a.toggle_local_test()
        with patch.object(app.threading, "Thread") as thread:
            a._poll_queue()
        self.assertIs(thread.call_args.kwargs["args"][-1], True)

    def test_cancel_before_capture(self):
        a = self.make_app()
        a._worker(0, a.cfg, False)
        self.grab.assert_not_called()
        self.post.assert_not_called()

    def test_cancel_prevents_retry(self):
        self.post.side_effect = app.ApiError(400, "unsupported tools")
        with self.assertRaisesRegex(app.UserError, "已停止"):
            app.call_chat({"api_key": "dummy"}, [], tools=["test"], cancelled=Mock(side_effect=[False, True]))
        self.post.assert_called_once()

    def test_progress_updates_do_not_raise_window_repeatedly(self):
        a = self.make_app()
        a._overlay_rect = (0, 0, 640, 480)
        a.pill.winfo_reqwidth.return_value = 100
        a.pill.state.side_effect = ["withdrawn", "normal", "normal"]
        for text in ("识别中", "处理中", "完成"):
            a._show_pill(text)
        a.pill.deiconify.assert_called_once()
        a.pill.attributes.assert_called_once_with("-topmost", True)
        a.pill.lift.assert_not_called()

    def test_card_progress_cannot_reopen_pill(self):
        a = self.make_app()
        a.state, a.card_visible = "busy", True
        a.queue.put(("thinking", 1, (0, 0, 640, 480), "working"))
        with patch.object(a, "_fill_card") as fill:
            a._poll_queue()
        fill.assert_called_once()
        self.assertEqual(a.full_text, "working")
        a.pill.deiconify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
