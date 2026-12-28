"""Tk and worker integration with withdrawn windows and no live input devices."""
import json
import os
import queue
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app


class DesktopIntegrationTest(unittest.TestCase):
    def use(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        for k in ("DATA_DIR", "KB_DIR", "LOG_PATH", "CONFIG_PATH", "_command_hotkey"):
            self.addCleanup(setattr, app, k, getattr(app, k))
        self.use(patch.dict(os.environ, DEEPSEEK_API_KEY="", SCREENQA_MODEL="", SCREENQA_HOTKEY="",
                            SCREENQA_STARTUP_DIR=str(self.temp / "startup")))
        self.use(patch.object(app, "LEGACY_DIR", self.temp / "legacy"))
        app.init_paths(self.temp / "data")
        self.autostart = self.use(patch.object(app, "is_autostart_enabled", return_value=False))
        self.set_startup = self.use(patch.object(app, "set_autostart", return_value=(True, "ok")))
        self.grab = self.use(patch.object(app.ImageGrab, "grab", side_effect=AssertionError("no desktop")))
        self.post = self.use(patch.object(app, "_post_json", side_effect=AssertionError("no HTTP")))
        self.use(patch.object(app, "list_monitors", return_value=[(0, 0, 640, 480)]))
        self.use(patch.object(app, "virtual_screen_rect", return_value=(0, 0, 640, 480)))
        self.use(patch.object(app, "cursor_pos", return_value=(10, 10)))
        self.use(patch.object(app, "_command_hotkey", ""))
        self.listener = self.use(patch.object(app, "HotkeyListener")).return_value
        self.ui = app.ScreenQAApp(app.load_config(), show_window=False)
        self.addCleanup(self.ui.quit)
        self.ui.queue.put(("hotkey_ready", self.ui.cfg["hotkey"]))
        self.ui._poll_queue()
        self.ui.root.update_idletasks()
        self.assertEqual(self.ui.root.state(), "withdrawn")

    def tearDown(self):
        self.listener.start.assert_not_called()

    def status(self):
        return self.ui.status_label.cget("text")

    def saved(self):
        return json.loads(app.CONFIG_PATH.read_text("utf-8"))

    def test_real_widgets_roundtrip_and_deferred_hotkey_save(self):
        ui = self.ui
        self.assertEqual(ui._collect_form(), app.DEFAULT_CONFIG)
        ui.var_api_key.set("  dummy  ")
        ui.var_show_key.set(True)
        ui._toggle_key_show()
        self.assertEqual(ui.entry_api_key.cget("show"), "")
        ui.var_show_key.set(False)
        ui._toggle_key_show()
        self.assertEqual(ui.entry_api_key.cget("show"), "*")
        ui.var_web_search.set(False)
        ui.var_kb_enabled.set(False)
        ui.var_monitor.set("全部屏幕")
        ui.var_card_width.set("780")
        ui.var_font_size.set("17")
        ui.var_card_max_height.set("400")
        ui.var_hotkey.set("Ctrl+F7")
        ui.save_settings()
        self.listener.reload.assert_called_once_with("ctrl+f7")
        self.assertEqual(self.saved()["hotkey"], app.DEFAULT_CONFIG["hotkey"])
        ui.save_settings()
        self.assertIn("正在更新", self.status())
        ui.queue.put(("hotkey_ready", "ctrl+f7"))
        ui._poll_queue()
        disk = self.saved()
        self.assertEqual(app.load_config(), ui.cfg)
        self.assertEqual(disk["hotkey"], "ctrl+f7")
        self.assertNotIn("api_key", disk)
        self.assertIn("credential_id", disk)
        self.assertNotIn("dummy", app.CONFIG_PATH.read_text("utf-8"))
        self.assertEqual(disk["monitor"], "all")
        self.assertFalse(disk["web_search"] or disk["kb_enabled"])
        self.assertNotIn("dummy", app.LOG_PATH.read_text("utf-8"))

    def test_key_error_skips_capture_and_recovery_requires_explicit_replacement(self):
        ui = self.ui
        fixture = json.dumps({"credential_id": "a" * 32})
        app.CONFIG_PATH.write_text(fixture, encoding="utf-8")
        ui.cfg = app.load_config()
        ui._refresh_key_hint()
        self.assertIn("失败", ui.key_hint.cget("text"))
        with patch.object(ui, "_show_error") as error:
            ui.trigger()
            error.assert_called_once()
            self.grab.assert_not_called()
            self.post.assert_not_called()
        ui.save_settings()
        self.assertIn("失败", self.status())
        self.assertEqual(fixture, app.CONFIG_PATH.read_text("utf-8"))
        ui.var_api_key.set("replacement")
        ui.var_show_key.set(True)
        ui._toggle_key_show()
        ui.save_settings()
        self.assertEqual("replacement", app.load_config()["api_key"])
        self.assertNotIn("_credential_error", ui.cfg)
        self.assertNotIn("失败", ui.key_hint.cget("text"))
        self.assertFalse(ui.var_show_key.get())
        self.assertEqual(ui.entry_api_key.cget("show"), "*")
        self.assertNotIn("replacement", app.CONFIG_PATH.read_text("utf-8"))

    def test_stale_form_and_region_cannot_erase_an_externally_rotated_key(self):
        ui = self.ui
        ui.var_api_key.set("original")
        ui.save_settings()
        app.save_config(dict(app.load_config(), api_key="replacement", model="external"))
        expected = app.CONFIG_PATH.read_bytes()
        ui.var_font_size.set("16")
        ui.save_settings()
        self.assertIn("已修改", self.status())
        self.assertEqual(expected, app.CONFIG_PATH.read_bytes())
        ui._region = [1, 2, 60, 60]
        ui.var_capture_scope.set(app.CAPTURE_SCOPE_LABELS[1])
        ui._apply_region_config("selected")
        self.assertIn("已修改", self.status())
        self.assertEqual(expected, app.CONFIG_PATH.read_bytes())
        self.assertEqual("replacement", app.load_config()["api_key"])

    def test_changing_privacy_settings_cancels_busy_request_and_stale_answer(self):
        ui = self.ui
        before = ui._gen
        ui.state = "busy"
        ui.var_kb_enabled.set(False)
        ui.queue.put(("answer", before, "stale"))
        with patch.object(ui, "_render_result") as render:
            ui.save_settings()
            ui._poll_queue()
            render.assert_not_called()
        self.assertFalse(ui.cfg["kb_enabled"])
        self.assertEqual(ui.state, "idle")
        self.assertGreater(ui._gen, before)
        self.assertNotIn("stale", ui.full_text)

    def test_queued_hotkey_cannot_run_after_switch_from_region_to_whole_screen(self):
        ui = self.ui
        ui._region = [10, 20, 120, 180]
        ui.var_capture_scope.set(app.CAPTURE_SCOPE_LABELS[1])
        ui._apply_region_config("saved")
        ui._enqueue_hotkey()
        ui.clear_region()
        with patch.object(ui, "trigger") as trigger:
            ui._poll_queue()
            trigger.assert_not_called()
            ui._enqueue_hotkey()
            ui._poll_queue()
            trigger.assert_called_once_with(False)

    def test_private_paths_and_custom_model_are_not_logged(self):
        self.ui.var_model.set("private-model-name")
        self.ui.save_settings()
        entries = app.LOG_PATH.read_text("utf-8")
        self.assertNotIn("private-model-name", entries)
        self.assertNotIn(str(self.temp), entries)

    def test_form_validation_does_not_apply_partial_changes(self):
        ui = self.ui
        for var, bad in ((ui.var_card_width, "abc"), (ui.var_card_width, "1650"),
                         (ui.var_card_max_height, "60"), (ui.var_font_size, "80"),
                         (ui.var_hotkey, "q"), (ui.var_capture_scope, app.CAPTURE_SCOPE_LABELS[1])):
            with self.subTest(value=bad):
                original = var.get()
                var.set(bad)
                ui.save_settings()
                self.assertEqual(ui.status_label.cget("fg"), app.DANGER)
                self.assertEqual(self.saved(), app.DEFAULT_CONFIG)
                var.set(original)
        self.listener.reload.assert_not_called()
        self.set_startup.assert_not_called()

    def test_failed_autostart_or_write_does_not_commit_form(self):
        ui = self.ui
        self.set_startup.return_value = False, "shortcut error"
        ui.var_autostart.set(True)
        ui.save_settings()
        self.assertFalse(ui.var_autostart.get())
        self.assertIn("shortcut error", self.status())
        ui.var_model.set("changed")
        with patch.object(app, "save_config", side_effect=OSError("disk full")):
            ui.save_settings()
        self.assertIn("保存配置失败", self.status())
        self.assertEqual(ui.cfg, app.DEFAULT_CONFIG)

    def test_disk_failure_rolls_back_autostart_change(self):
        ui = self.ui
        ui.var_autostart.set(True)
        with patch.object(app, "save_config", side_effect=OSError("disk full")):
            ui.save_settings()
        self.assertEqual([c.args[0] for c in self.set_startup.call_args_list], [True, False])
        self.assertFalse(ui.var_autostart.get())
        self.assertFalse(ui.cfg["autostart"])
        self.assertEqual(self.saved(), app.DEFAULT_CONFIG)

    def test_invalid_api_destination_is_rejected_without_persisting_key(self):
        self.ui.var_api_key.set("test-only")
        self.ui.var_base_url.set("http://example.invalid")
        self.ui.save_settings()
        self.assertIn("HTTPS", self.status())
        self.assertEqual(self.saved(), app.DEFAULT_CONFIG)
        self.post.assert_not_called()

    def test_hotkey_conflict_keeps_previous_setting(self):
        ui = self.ui
        ui.var_hotkey.set("ctrl+alt+j")
        ui.save_settings()
        ui.queue.put(("hotkey_error", "占用"))
        with patch.object(ui, "show_settings") as show:
            ui._poll_queue()
            show.assert_called_once()
        self.assertIn("当前仍为", self.status())
        self.assertEqual(ui._active_hotkey, self.saved()["hotkey"])
        self.assertFalse(ui._hotkey_pending)

    def test_pause_save_resume_and_local_test(self):
        ui = self.ui
        ui.toggle_pause()
        ui.toggle_pause()
        self.listener.reload.assert_called_once_with("")
        ui.queue.put(("hotkey_ready", ""))
        ui._poll_queue()
        ui.toggle_local_test()
        self.assertFalse(ui._local_test)
        ui.var_hotkey.set("ctrl+f7")
        ui.save_settings()
        self.assertEqual(self.saved()["hotkey"], "ctrl+f7")
        self.assertIn("暂停", self.status())
        ui.toggle_pause()
        self.listener.reload.assert_called_with("ctrl+f7")
        ui.queue.put(("hotkey_ready", "ctrl+f7"))
        ui._poll_queue()
        ui.toggle_local_test()
        self.assertTrue(ui._local_test)
        with patch.object(app.threading, "Thread") as thread:
            ui._enqueue_hotkey()
            ui._poll_queue()
            self.assertEqual(ui.state, "busy")
            ui.toggle_local_test()
            ui.trigger()
            self.assertTrue(ui._local_test)
            thread.assert_called_once()
            self.assertTrue(thread.call_args.kwargs["args"][-1])
        ui.hide_all()
        self.assertEqual(ui.state, "idle")
        self.grab.assert_not_called()
        self.post.assert_not_called()

    def test_form_region_picked_invalid_clear_and_refresh(self):
        ui = self.ui
        with patch.object(ui, "_restore_settings_window"):
            ui._on_region_picked([0, 0, 50, 20])
            self.assertIn("无效", self.status())
            ui._on_region_picked([4, 9, 50, 60])
        self.assertEqual(self.saved()["capture_region"], [4, 9, 50, 60])
        self.assertEqual(ui._collect_form()["capture_mode"], "region")
        ui.clear_region()
        self.assertIsNone(self.saved()["capture_region"])
        self.assertEqual(ui._collect_form()["capture_mode"], "monitor")
        (app.KB_DIR / "notes.txt").write_text("哪个选项是正确的|A", encoding="utf-8")
        ui.refresh_kb_clicked()
        self.assertIn("题库 1 条", ui.kb_status.cget("text"))
        self.assertIn("notes.txt", ui.kb_list.get(0))
        ui.delete_kb_selected()
        self.assertIn("选中", self.status())
        with patch.object(os, "startfile") as opening:
            ui.open_kb_folder()
            opening.assert_called_once_with(str(app.KB_DIR))

    def test_connection_worker_success_and_malformed_response(self):
        ui = self.ui
        ui.test_connection()
        self.assertIn("API Key", self.status())
        ui.var_api_key.set("dummy")
        self.post.side_effect = [(200, '{"choices":[{"message":{"content":"OK"}}]}'), (200, '{}')]
        with patch.object(app.threading, "Thread", side_effect=self.inline_thread):
            ui.test_connection()
            ui._poll_queue()
            self.assertIn("连接正常", self.status())
            ui.test_connection()
            ui._poll_queue()
            self.assertIn("连接失败", self.status())
        self.assertEqual(ui.conn_btn.cget("state"), "normal")
        self.grab.assert_not_called()

    @staticmethod
    def inline_thread(target, args=(), **kwargs):
        return SimpleNamespace(start=lambda: target(*args))

    def test_worker_roundtrip_using_synthetic_image_and_actual_queue(self):
        ui = self.ui
        ui.var_api_key.set("dummy")
        ui.save_settings()
        self.grab.side_effect = None
        img = app.Image.new("RGB", (640, 480), "white")
        img.putpixel((1, 1), (90, 10, 10))
        self.grab.return_value = img
        self.post.side_effect = [(200, '{"choices":[{"message":{"content":"答案：PRIVATE"}}]}')]
        with patch.object(app.threading, "Thread", side_effect=self.inline_thread), \
                patch.object(app.time, "sleep"), patch.object(ui.pill, "deiconify"):
            ui.trigger()
            ui._poll_queue()
            self.assertEqual(ui.full_text, "答案：PRIVATE")
            self.assertEqual(ui.state, "shown")
            self.assertEqual(ui.pill_label.cget("text"), "答案：PRIVATE")
            self.assertEqual(ui._overlay_bounds(), (0, 0, 640, 480))
            ui.on_close()
        self.assertEqual(ui.state, "idle")
        self.assertNotIn("PRIVATE", app.LOG_PATH.read_text("utf-8"))

    def test_settings_hidden_during_busy_and_stale_progress_cannot_resurrect_result(self):
        ui = self.ui
        ui.state = "busy"
        gen = ui._gen
        ui.on_close()
        self.assertEqual(ui.state, "busy")
        ui.hide_all()
        for event in [("answer", gen, "old"), ("error", gen, "old"),
                      ("capture_status", gen, "old", "ok"), ("thinking", gen, None, "old")]:
            ui.queue.put(event)
        ui._poll_queue()
        self.assertEqual(ui.state, "idle")
        self.assertEqual(ui.full_text, "")
        self.assertNotIn("old", self.status())

    def test_error_queue_and_card_updates_never_open_a_real_window(self):
        ui = self.ui
        with patch.object(ui.pill, "deiconify"), patch.object(ui.card, "deiconify"), \
                patch.object(ui.card, "focus_force"), patch.object(ui.card, "lift"):
            ui.trigger()
            self.assertIn("API Key", ui.full_text)
            ui._on_pill_click()
            self.assertTrue(ui.card_visible)
            self.assertIn("API Key", ui.card_text.get("1.0", "end"))
            ui.queue.put(("error", ui._gen, "连接超时"))
            ui._poll_queue()
            self.assertIn("连接超时", ui.card_text.get("1.0", "end"))
            ui.queue.put(("answer", ui._gen, "答案：42\n解析：\n\n第二段"))
            ui._poll_queue()
            self.assertIn("解析", ui.card_text.get("1.0", "end"))
            ui.collapse_card()
            self.assertFalse(ui.card_visible)
            self.assertEqual(ui.pill_label.cget("text"), "答案：42")
            ui.hide_all()
            ui.expand_card()
            self.assertFalse(ui.card_visible)
        self.grab.assert_not_called()
        self.post.assert_not_called()

    def test_recording_does_not_authorize_capture_and_supports_cancel(self):
        ui = self.ui
        with patch.object(app.tk, "Toplevel") as top, patch.object(app.tk, "Label"), \
                patch.object(app.threading, "Thread") as thread:
            ui.record_hotkey()
            dlg = top.return_value
            on_key = dlg.bind.call_args.args[1]
            ui._enqueue_hotkey()
            ui.trigger(local_test=True)
            thread.assert_not_called()
            self.assertTrue(ui.queue.empty())
            for sym, state in (("Control_L", 0), ("Alt_L", 4 | 8 | 1), ("Num_Lock", 0),
                               ("unknown_key", 0), ("z", 0)):
                on_key(SimpleNamespace(keysym=sym, state=state))
                self.assertIsNotNone(ui._recording)
            on_key(SimpleNamespace(keysym="Escape", state=0))
            self.assertIsNone(ui._recording)
            self.assertEqual(ui.var_hotkey.get(), ui.cfg["hotkey"])
            dlg.grab_release.assert_called_once()
            for sym, state, spec in (("Q", 0x20004, "ctrl+alt+q"), ("F12", 1, "shift+f12"),
                                     ("Prior", 0x40, "win+pageup")):
                ui.record_hotkey()
                dlg.bind.call_args.args[1](SimpleNamespace(keysym=sym, state=state))
                self.assertEqual(ui.var_hotkey.get(), spec)
                self.assertIsNone(ui._recording)
            self.assertEqual(self.saved()["hotkey"], app.DEFAULT_CONFIG["hotkey"])

    def test_visible_key_is_hidden_before_capture_and_when_settings_close(self):
        ui = self.ui
        ui.var_api_key.set("synthetic-key")
        ui.save_settings()
        ui.var_show_key.set(True)
        ui._toggle_key_show()
        with patch.object(app.threading, "Thread") as thread:
            ui.trigger()
            thread.assert_not_called()
        self.assertEqual(ui.state, "idle")
        self.assertEqual(ui.entry_api_key.cget("show"), "*")
        ui.var_show_key.set(True)
        ui._toggle_key_show()
        ui.on_close()
        self.assertEqual(ui.entry_api_key.cget("show"), "*")
        self.assertFalse(ui.var_show_key.get())
        self.grab.assert_not_called()

    def test_settings_visibility_state_and_copy_use_mock_clipboard(self):
        ui = self.ui
        with patch.object(ui.root, "deiconify"), patch.object(ui.root, "lift"), \
                patch.object(ui.root, "attributes") as attributes, patch.object(ui.root, "focus_force"):
            ui.show_settings()
            self.assertIn("已就绪", self.status())
            ui._drop_topmost()
            attributes.assert_called_with("-topmost", False)
            ui._paused = True
            ui.show_settings()
            self.assertIn("暂停", self.status())
            ui._paused = False
            ui._local_test = True
            ui.show_settings()
            self.assertIn("自检", self.status())
        with patch.object(ui.root, "clipboard_clear") as clear, \
                patch.object(ui.root, "clipboard_append") as append, \
                patch.object(ui.root, "update"):
            ui.full_text = "答案：测试文本"
            ui._copy_text()
            ui._copy_text()
            self.assertEqual(clear.call_count, 2)
            append.assert_called_with(ui.full_text)
            self.assertEqual(ui.copy_btn.cget("text"), "已复制")

    def test_picker_cancel_and_failures_restore_settings_without_writing(self):
        ui = self.ui
        ui._paused = True
        ui.record_region()
        self.assertFalse(ui._picking)
        ui._paused = False
        with patch.object(ui.root, "after") as later, patch.object(ui.root, "update"), \
                patch.object(ui, "_restore_settings_window") as show, \
                patch.object(app.tk, "Toplevel") as top, patch.object(app.tk, "Canvas"):
            ui.record_region()
            ui.record_region()
            self.assertTrue(ui._picking)
            later.assert_called_once_with(150, ui._open_region_picker)
            self.grab.side_effect = OSError("no screen")
            later.call_args.args[1]()
            if ui._picking:
                ui.show_settings()
            self.assertFalse(ui._picking)
            self.assertIsNone(ui._shot_img)
            show.assert_called()
            ui._picking = True
            top.side_effect = RuntimeError("unavailable")
            ui._open_region_picker()
            self.assertFalse(ui._picking)
            self.assertIsNone(ui._picker)
        self.assertEqual(self.saved(), app.DEFAULT_CONFIG)
        self.post.assert_not_called()

    def test_long_card_measurement_is_bounded_and_drag_remains_reachable(self):
        ui = self.ui
        ui._overlay_rect = (-800, 0, 0, 600)
        ui.full_text = "长" * 25000
        with patch.object(app.tkfont, "Font") as font:
            font.return_value.measure.return_value = 15
            font.return_value.metrics.return_value = 14
            ui._place_card()
            self.assertLess(font.return_value.measure.call_count, 5000)
        with patch.object(ui.card, "geometry") as geometry, \
                patch.object(ui.card, "winfo_width", return_value=700), \
                patch.object(ui.card, "winfo_height", return_value=300):
            ui._card_drag_start(SimpleNamespace(x_root=0, y_root=0))
            ui._card_drag_move(SimpleNamespace(x_root=9000, y_root=9000))
            geometry.assert_called_with("+-700+300")
            ui._card_drag_move(SimpleNamespace(x_root=-9000, y_root=-9000))
            geometry.assert_called_with("+-800+0")

    def test_picker_timeout_and_second_cancel_preserve_existing_region(self):
        ui = self.ui
        ui._region = [10, 20, 80, 65]
        ui.var_capture_scope.set(app.CAPTURE_SCOPE_LABELS[1])
        ui._apply_region_config("saved")
        before = self.saved()
        self.grab.side_effect = None
        img = app.Image.new("RGB", (640, 480), "white")
        img.putpixel((0, 0), (0, 0, 0))
        self.grab.return_value = img
        with patch.object(app.tk, "Toplevel") as top, patch.object(app.tk, "Canvas"), \
                patch.object(ui, "_restore_settings_window") as show:
            ui._picking = True
            ui._open_region_picker()
            timeout, cancel = top.return_value.after.call_args.args
            self.assertEqual(timeout, 60000)
            self.assertEqual(cancel(), "break")
            self.assertEqual(cancel(), "break")
            top.return_value.destroy.assert_called_once()
            show.assert_called_once()
        self.assertIsNone(ui._shot_img)
        self.assertFalse(ui._picking)
        self.assertEqual(self.saved(), before)
        self.post.assert_not_called()

    def test_show_or_close_during_picker_calls_cancel_before_opening_settings(self):
        ui = self.ui
        ui._picking = True
        ui._pick_cancel_fn = Mock()
        with patch.object(ui.root, "deiconify") as show:
            ui.show_settings()
            ui.on_close()
            show.assert_not_called()
        self.assertEqual(ui._pick_cancel_fn.call_count, 2)
        ui._picking = False

    def test_connection_rejects_missing_key_bad_hotkey_and_invalid_form_without_network(self):
        ui = self.ui
        with patch.object(app.threading, "Thread") as thread:
            ui.test_connection()
            self.assertIn("API Key", self.status())
            ui.var_api_key.set("dummy")
            ui.var_hotkey.set("invalid")
            ui.test_connection()
            self.assertIn("热键", self.status())
            ui.var_card_width.set("1")
            ui.test_connection()
            self.assertIn("无法测试", self.status())
            thread.assert_not_called()
        self.post.assert_not_called()

    def test_mock_picker_events_reject_small_then_accept_reverse_drag(self):
        ui = self.ui
        self.grab.side_effect = None
        img = app.Image.new("RGB", (640, 480), "white")
        img.putpixel((0, 0), (0, 0, 0))
        self.grab.return_value = img
        with patch.object(app.tk, "Toplevel") as top, patch.object(app.tk, "Canvas") as canvas, \
                patch.object(ui, "_restore_settings_window"):
            ui._picking = True
            ui._open_region_picker()
            bindings = {call.args[0]: call.args[1] for call in canvas.return_value.bind.call_args_list}
            press, move, release = (bindings[key] for key in
                                    ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"))
            press(SimpleNamespace(x=50, y=50))
            release(SimpleNamespace(x=51, y=51))
            self.assertTrue(ui._picking)
            ui._reset_pick_hint()
            press(SimpleNamespace(x=155, y=140))
            move(SimpleNamespace(x=20, y=40))
            release(SimpleNamespace(x=20, y=40))
            self.assertFalse(ui._picking)
            self.assertEqual(self.saved()["capture_region"], [20, 40, 135, 100])
            top.return_value.destroy.assert_called_once()
            self.assertIsNone(ui._shot_img)
        self.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
