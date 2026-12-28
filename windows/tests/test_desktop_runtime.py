"""Desktop process and Win32 contracts. No screen, registered hotkey or live Startup folder."""
import io
import json
import os
import sys
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app


class RuntimeCase(unittest.TestCase):
    def use(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "临时的 data"
        self.startup = self.root / "开机启动 测试"
        self.use(patch.dict(os.environ, DEEPSEEK_API_KEY="", SCREENQA_MODEL="",
                            SCREENQA_HOTKEY="", SCREENQA_DATA_DIR=str(self.data),
                            SCREENQA_STARTUP_DIR=str(self.startup)))
        for k in ("DATA_DIR", "CONFIG_PATH", "KB_DIR", "LOG_PATH", "_command_hotkey", "_mutex_handle"):
            self.addCleanup(setattr, app, k, getattr(app, k))
        self.use(patch.object(app, "_command_hotkey", ""))
        self.use(patch.object(app, "LEGACY_DIR", self.root / "legacy"))
        app.init_paths()
        self.user = self.use(patch.object(app, "user32"))
        self.kernel = self.use(patch.object(app, "kernel32"))
        self.grab = self.use(patch.object(app.ImageGrab, "grab", side_effect=AssertionError("live screen")))
        self.post = self.use(patch.object(app, "_post_json", side_effect=AssertionError("real HTTP")))

    def tearDown(self):
        self.grab.assert_not_called()


class CliTests(RuntimeCase):
    def setUp(self):
        super().setUp()
        self.use(patch.object(app, "enable_dpi_awareness"))
        self.gui = self.use(patch.object(app, "ScreenQAApp"))
        self.single = self.use(patch.object(app, "acquire_single_instance", return_value=True))
        self.notify = self.use(patch.object(app, "signal_show", return_value=True))
        self.use(patch.object(app, "is_autostart_enabled", return_value=False))

    def test_version_exits_before_loading_any_data(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            app.main(["--version"])
        self.assertEqual(exit_info.exception.code, 0)
        self.assertIn(app.APP_VERSION, out.getvalue())
        self.assertFalse(self.data.exists())
        self.single.assert_not_called()

    def test_legacy_config_and_data_dir_precedence_minimized_hotkey_is_temporary(self):
        explicit = self.root / "explicit"
        os.environ["SCREENQA_HOTKEY"] = "ctrl+f7"
        self.assertEqual(app.main(["--config", str(self.root / "other" / "config.json"),
                                   "--data-dir", str(explicit), "--minimized",
                                   "--hotkey", "Ctrl+Alt+F8"]), 0)
        cfg = self.gui.call_args.args[0]
        self.assertEqual(cfg["hotkey"], "ctrl+alt+f8")
        self.assertFalse(self.gui.call_args.kwargs["show_window"])
        app.save_config(cfg)
        self.assertEqual(json.loads((explicit / "config.json").read_text("utf-8"))["hotkey"],
                         app.DEFAULT_CONFIG["hotkey"])
        self.assertFalse((self.root / "other").exists())
        self.assertEqual(app.main(["--config", str(self.data / "config.json")]), 0)
        self.assertEqual(app.DATA_DIR, self.data)
        self.assertEqual(self.gui.call_args.args[0]["hotkey"], "ctrl+f7")
        self.assertTrue(self.gui.call_args.kwargs["show_window"])

    def test_invalid_hotkey_never_enables_an_unrequested_combination(self):
        self.assertEqual(app.main(["--hotkey", "alt+invalid-private", "--minimized"]), 0)
        self.assertEqual(self.gui.call_args.args[0]["hotkey"], "alt+invalid-private")
        self.assertTrue(self.gui.call_args.kwargs["show_window"])
        self.assertNotIn("invalid-private", app.LOG_PATH.read_text("utf-8"))

    def test_second_instance_only_notifies_original(self):
        self.single.return_value = False
        self.assertEqual(app.main([]), 0)
        self.notify.assert_called_once()
        self.gui.assert_not_called()

    def test_second_instance_does_not_migrate_configuration_under_running_owner(self):
        self.data.mkdir(exist_ok=True)
        fixture = b'{"api_key":"legacy-test-only"}'
        path = self.data / "config.json"
        path.write_bytes(fixture)
        self.single.return_value = False
        self.assertEqual(app.main([]), 0)
        self.assertEqual(path.read_bytes(), fixture)
        self.assertFalse((self.data / "credentials").exists())
        self.notify.assert_called_once()

    def test_minimized_start_with_unreadable_record_opens_recovery_form(self):
        self.data.mkdir(exist_ok=True)
        path = self.data / "config.json"
        fixture = json.dumps({"credential_id": "a" * 32})
        path.write_text(fixture, encoding="utf-8")
        self.assertEqual(app.main(["--minimized"]), 0)
        self.assertTrue(self.gui.call_args.kwargs["show_window"])
        cfg = self.gui.call_args.args[0]
        self.assertTrue(cfg["_credential_error"])
        self.assertEqual("", cfg["api_key"])
        self.assertEqual(fixture, path.read_text("utf-8"))

    def test_startup_and_mainloop_failures_return_status_and_close(self):
        self.gui.side_effect = RuntimeError("fake error")
        with patch.object(app.tk, "Tk") as tk, patch.object(app.messagebox, "showerror") as error:
            self.assertEqual(app.main([]), 1)
            tk.return_value.destroy.assert_called_once()
            error.assert_called_once()
        self.gui.side_effect = None
        ui = self.gui.return_value
        ui.run.side_effect = [KeyboardInterrupt(), RuntimeError("loop error")]
        self.assertEqual(app.main([]), 0)
        self.assertEqual(app.main([]), 1)
        self.assertEqual(ui.quit.call_count, 2)

    def test_image_cli_passes_jpeg_to_mock_and_skips_desktop(self):
        path = self.root / "合成图.png"
        with app.Image.new("RGBA", (150, 90), "red") as image:
            image.save(path)
        app.save_config(dict(app.DEFAULT_CONFIG, api_key="test-only"))
        self.post.side_effect = None
        self.post.return_value = (200, json.dumps(
            {"choices": [{"message": {"content": "答案：6"}, "finish_reason": "stop"}],
             "usage": {"total_tokens": 10}}))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(app.main(["--test-image", str(path)]), 0)
        self.assertIn("答案：6", out.getvalue())
        self.assertIn("total_tokens", out.getvalue())
        self.assertNotIn("test-only", out.getvalue())
        self.assertIn("data:image/jpeg;base64,", json.dumps(self.post.call_args.args[2]))
        self.single.assert_not_called()
        self.gui.assert_not_called()

    def test_bad_image_or_encoding_failure_never_uploads(self):
        path = self.root / "test.jpg"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(app.main(["--test-image", str(path)]), 2)
            with app.Image.new("RGB", (10, 10), "blue") as image:
                image.save(path)
            with patch.object(app, "encode_image_for_api", side_effect=OSError("damaged")):
                self.assertEqual(app.main(["--test-image", str(path)]), 2)
            self.assertEqual(app.main(["--test-image", str(path)]), 1)
        self.post.assert_not_called()

    def test_remote_failure_during_transcription_does_not_upload_twice(self):
        kb = Mock()
        kb.has_content.return_value = True
        cfg = dict(app.DEFAULT_CONFIG, api_key="demo")
        for error in [TimeoutError(), urllib.error.URLError("network"), app.UserError("bad format")]:
            with self.subTest(error=type(error).__name__):
                self.post.reset_mock()
                self.post.side_effect = error
                with self.assertRaises(type(error)):
                    app.answer_for_capture(cfg, "fake", (100, 100), kb)
                self.assertEqual(self.post.call_count, 1)


class DisplaysTests(RuntimeCase):
    def setUp(self):
        super().setUp()
        self.left = (-800, -200, 0, 500)
        self.main = (0, 0, 1000, 600)
        self.all = (-800, -200, 1000, 600)
        self.monitors = [self.left, self.main]
        self.metrics = {app.SM_XVIRTUALSCREEN: -800, app.SM_YVIRTUALSCREEN: -200,
                        app.SM_CXVIRTUALSCREEN: 1800, app.SM_CYVIRTUALSCREEN: 800,
                        app.SM_CXSCREEN: 1000, app.SM_CYSCREEN: 600}
        self.user.GetSystemMetrics.side_effect = self.metrics.get

        def enumerate_monitors(dc, clip, callback, data):
            for i in range(len(self.monitors)):
                callback(i + 1, None, None, 0)
            return 1

        def info(hmon, ptr):
            r = ptr._obj.rcMonitor
            r.left, r.top, r.right, r.bottom = self.monitors[hmon - 1]
            return True

        def pos(ptr):
            ptr._obj.x, ptr._obj.y = -50, 250
            return True

        self.user.EnumDisplayMonitors.side_effect = enumerate_monitors
        self.user.GetMonitorInfoW.side_effect = info
        self.user.GetCursorPos.side_effect = pos

    def test_real_enumeration_callback_and_negative_coordinates(self):
        self.assertEqual(app.list_monitors(), self.monitors)
        self.assertEqual(app.virtual_screen_rect(), self.all)
        self.assertEqual(app.cursor_pos(), (-50, 250))
        for mode, expected in (("cursor", self.left), ("primary", self.main), ("all", self.all)):
            self.assertEqual(app.capture_target_rect({"monitor": mode}), (expected, False))
        self.assertEqual(app.monitor_for_rect((-700, -130, -400, 90)), self.left)
        self.assertEqual(app.monitor_for_rect((2200, 900, 2300, 1000)), self.main)
        self.metrics[app.SM_CXVIRTUALSCREEN] = 0
        self.assertEqual(app.virtual_screen_rect(), self.main)

    def test_missing_or_out_of_bounds_cursor_stops_before_grab(self):
        for position in (None, (1200, 800), (20, -150)):
            with patch.object(app, "cursor_pos", return_value=position):
                with self.assertRaises(app.CaptureError):
                    app.capture_target_rect({"monitor": "cursor"})
        self.user.GetCursorPos.side_effect = None
        self.user.GetCursorPos.return_value = False
        self.assertIsNone(app.cursor_pos())

    def test_missing_displays_never_default_to_primary(self):
        self.monitors.clear()
        for mode in ("cursor", "primary", "all"):
            with self.assertRaises(app.CaptureError):
                app.capture_target_rect({"monitor": mode})
        self.assertEqual(app.monitor_for_rect(self.all), self.all)

    def test_missing_mode_cannot_expand_saved_region(self):
        self.data.mkdir()
        for region in ([-200, 30, 100, 100], ["bad"]):
            raw = dict(capture_region=region, monitor="cursor")
            app.CONFIG_PATH.write_text(json.dumps(raw), encoding="utf-8")
            cfg = app.load_config()
            self.assertEqual(cfg["capture_mode"], "region")
            if len(region) == 4:
                self.assertEqual(app.capture_target_rect(cfg), ((-200, 30, -100, 130), True))
            else:
                with self.assertRaises(app.CaptureError):
                    app.capture_target_rect(cfg)


class ShortcutTests(RuntimeCase):
    def test_arguments_retain_custom_data_dir_for_exe_and_source(self):
        for frozen in (True, False):
            with patch.object(sys, "frozen", frozen, create=True):
                target, args, work = app.autostart_target()
                self.assertTrue(Path(target).is_absolute())
                self.assertTrue(Path(work).is_absolute())
                self.assertIn("--minimized", args)
                self.assertIn("--data-dir", args)
                self.assertIn(str(self.data), args)
                if not frozen:
                    self.assertIn(str(Path(app.__file__).resolve()), args)
        self.assertEqual(app._ps_quote("a'b"), "'a''b'")

    def test_powershell_shortcut_matches_gui_and_preserves_other_installation(self):
        script = Path(app.__file__).with_name("install-autostart.ps1")
        self.assertIn("SCREENQA_STARTUP_DIR", script.read_text(encoding="utf-8-sig"))
        self.assertEqual(app._autostart_lnk().parent, self.startup)
        profile = self.root / "profile"
        profile.mkdir()
        env = dict(os.environ, USERPROFILE=str(profile), APPDATA=str(profile / "Roaming"))
        target = app.autostart_target()[0]

        def launch(*args):
            return subprocess.run(
                ["powershell.exe", "-NonInteractive", "-NoProfile", "-File", str(script),
                 "-Pythonw", target, *args], creationflags=subprocess.CREATE_NO_WINDOW,
                capture_output=True, timeout=25, cwd=self.root, env=env,
            )

        created = launch()
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertTrue(app.is_autostart_enabled())
        link = app._autostart_lnk()
        before = link.read_bytes()
        env["SCREENQA_DATA_DIR"] = str(self.root / "other")
        self.assertNotEqual(launch("-Remove").returncode, 0)
        self.assertNotEqual(launch().returncode, 0)
        self.assertEqual(link.read_bytes(), before)
        env["SCREENQA_DATA_DIR"] = str(self.data)
        self.assertEqual(launch("-Remove").returncode, 0)
        self.assertFalse(link.exists())

    def test_own_shortcut_roundtrip_in_isolated_directory(self):
        self.assertEqual(app._autostart_lnk().parent, self.startup)
        self.assertFalse(app.is_autostart_enabled())
        success, detail = app.set_autostart(True)
        self.assertTrue(success, detail)
        self.assertTrue(app.is_autostart_enabled())
        self.assertTrue(app.set_autostart(False)[0])
        self.assertFalse(app.is_autostart_enabled())

    def test_another_scripts_shortcut_is_not_ours_and_must_be_preserved(self):
        self.startup.mkdir()
        link = app._autostart_lnk()
        link.write_bytes(b"other-link")
        target = app.autostart_target()[0]
        result = SimpleNamespace(returncode=0, stdout=target + '|"other.py" --minimized', stderr="")
        with patch.object(app.subprocess, "run", return_value=result):
            self.assertFalse(app.is_autostart_enabled())
            for flag in (False, True):
                self.assertFalse(app.set_autostart(flag)[0])
                self.assertEqual(link.read_bytes(), b"other-link")

    def test_unreadable_existing_shortcut_is_preserved(self):
        self.startup.mkdir()
        link = app._autostart_lnk()
        link.write_bytes(b"unknown")
        with patch.object(app.subprocess, "run", side_effect=OSError("unavailable")):
            self.assertFalse(app.is_autostart_enabled())
            self.assertFalse(app.set_autostart(False)[0])
            self.assertTrue(link.exists())

    def test_failed_shortcut_creation_does_not_report_success(self):
        with patch.object(app.subprocess, "run", side_effect=OSError("no shell")):
            self.assertFalse(app.set_autostart(True)[0])
        with patch.object(app.subprocess, "run", return_value=SimpleNamespace(
                returncode=1, stderr="shortcut error", stdout="")):
            self.assertFalse(app.set_autostart(True)[0])
        with patch.dict(os.environ, SCREENQA_STARTUP_DIR="", APPDATA=str(self.root)):
            self.assertTrue(app._startup_dir().is_relative_to(self.root))


class HotkeyRuntimeTests(RuntimeCase):
    def setUp(self):
        super().setUp()
        self.fired = Mock()
        self.ready = Mock()
        self.error = Mock()
        self.listener = app.HotkeyListener("ctrl+f7", self.fired, self.ready, self.error)
        self.kernel.GetModuleHandleW.return_value = 0x1_0000_1234
        self.user.CreateWindowExW.return_value = 123
        self.user.RegisterClassW.return_value = 1
        self.user.RegisterHotKey.return_value = True
        self.user.UnregisterHotKey.return_value = True
        self.user.PostMessageW.return_value = True

    def test_message_loop_processes_messages_and_releases_resources_on_exit(self):
        self.user.GetMessageW.side_effect = [1, 0]
        self.listener.run()
        self.ready.assert_called_once_with("ctrl+f7")
        self.user.TranslateMessage.assert_called_once()
        self.user.DispatchMessageW.assert_called_once()
        self.user.UnregisterHotKey.assert_called_once_with(123, app.HOTKEY_ID)
        self.user.DestroyWindow.assert_called_once_with(123)
        self.user.UnregisterClassW.assert_called_once_with(app.HOTKEY_CLASS, 0x1_0000_1234)
        self.assertIsNone(self.listener.hwnd)
        self.assertEqual(self.listener.hotkey, "")
        self.error.assert_not_called()

    def test_getmessage_failure_is_reported_and_does_not_leave_hotkey_registered(self):
        self.user.GetMessageW.return_value = -1
        self.listener.run()
        self.error.assert_called_once()
        self.user.UnregisterHotKey.assert_called_once()
        self.user.DispatchMessageW.assert_not_called()
        self.assertIsNone(self.listener.hwnd)

    def test_stop_before_window_creation_prevents_late_registration(self):
        self.user.GetMessageW.return_value = 0
        self.listener.stop()
        self.listener.run()
        self.user.RegisterHotKey.assert_not_called()
        self.ready.assert_not_called()

    def test_window_creation_failure_is_reported(self):
        self.user.CreateWindowExW.return_value = 0
        self.listener.run()
        self.error.assert_called_once()
        self.user.RegisterHotKey.assert_not_called()
        self.user.UnregisterClassW.assert_called_once()

    def test_wndproc_filters_ids_catches_handler_error_and_ignores_late_hotkeys(self):
        listener = self.listener
        listener.hwnd = 123
        listener._reload_now()
        listener._wndproc(123, app.WM_HOTKEY, app.HOTKEY_ID + 1, 0)
        self.fired.assert_not_called()
        self.fired.side_effect = RuntimeError("handler")
        listener._wndproc(123, app.WM_HOTKEY, app.HOTKEY_ID, 0)
        self.fired.assert_called_once()
        listener.reload("ALT+F8")
        listener._wndproc(123, app.WM_APP_RELOAD, 0, 0)
        self.assertEqual(listener.hotkey, "alt+f8")
        self.assertEqual(listener._hotkey_id, app.HOTKEY_ID + 1)
        listener.stop()
        self.user.PostMessageW.assert_called_with(123, app.WM_CLOSE, 0, 0)
        listener._wndproc(123, app.WM_CLOSE, 0, 0)
        listener._wndproc(123, app.WM_HOTKEY, app.HOTKEY_ID + 1, 0)
        self.fired.assert_called_once()
        self.user.PostQuitMessage.assert_called_once_with(0)
        self.assertEqual(listener.hotkey, "")
        self.assertIsNone(listener.hwnd)

    def test_reload_failures_and_equivalent_hotkeys_preserve_current_combination(self):
        listener = self.listener
        listener.hwnd = 123
        listener._reload_now()
        listener.reload("control+F7")
        listener._reload_now()
        self.user.RegisterHotKey.assert_called_once()
        listener.reload("bad")
        listener._reload_now()
        self.user.UnregisterHotKey.return_value = False
        listener.reload("")
        listener._reload_now()
        listener.reload("ctrl+q")
        listener._reload_now()
        self.user.UnregisterHotKey.assert_called_with(123, app.HOTKEY_ID + 1)
        self.user.PostMessageW.return_value = False
        listener.reload("alt+q")
        listener._reload_now()
        self.assertEqual(self.error.call_count, 4)
        self.assertEqual(listener.hotkey, "control+f7")
        self.user.DefWindowProcW.return_value = 17
        self.assertEqual(listener._wndproc(123, 999, 0, 0), 17)


class SingleInstanceTests(RuntimeCase):
    def test_mutex_creation_failure_never_grants_primary_instance(self):
        self.kernel.CreateMutexW.return_value = 0
        with patch.object(app.ctypes, "get_last_error", return_value=5):
            with self.assertRaises(OSError):
                app.acquire_single_instance()

    def test_duplicate_instance_closes_only_its_extra_mutex_handle(self):
        self.kernel.CreateMutexW.side_effect = [100, 200]
        with patch.object(app.ctypes, "get_last_error", side_effect=[0, 183]):
            self.assertTrue(app.acquire_single_instance())
            self.assertFalse(app.acquire_single_instance())
        self.assertEqual(app._mutex_handle, 100)
        self.kernel.CloseHandle.assert_called_once_with(200)

    def test_window_signal_reports_failures_and_closes_every_handle(self):
        self.kernel.OpenEventW.side_effect = [None, 1, 2, 3]
        self.kernel.SetEvent.side_effect = [True, False, OSError("unavailable")]
        self.assertFalse(app.signal_show())
        self.assertTrue(app.signal_show())
        self.assertFalse(app.signal_show())
        self.assertFalse(app.signal_show())
        self.assertEqual(self.kernel.CloseHandle.call_args_list, [call(1), call(2), call(3)])

    def test_event_loop_handles_callback_exception_and_wait_failure(self):
        self.kernel.CreateEventW.return_value = 70
        event = threading.Event()
        show = Mock(side_effect=ValueError("callback"))
        self.kernel.WaitForSingleObject.side_effect = [258, 0, 0xFFFFFFFF, AssertionError("spin")]
        app._show_event_loop(event, show)
        self.assertEqual(self.kernel.WaitForSingleObject.call_count, 3)
        show.assert_called_once()
        self.kernel.CloseHandle.assert_called_once_with(70)

    def test_normal_event_loop_shutdown_and_unavailable_handle(self):
        self.kernel.CreateEventW.side_effect = [None, 120]
        event = threading.Event()
        app._show_event_loop(event, self.fail)
        self.kernel.WaitForSingleObject.return_value = 0
        app._show_event_loop(event, event.set)
        self.assertTrue(event.is_set())
        self.kernel.CloseHandle.assert_called_once_with(120)


if __name__ == "__main__":
    unittest.main()
