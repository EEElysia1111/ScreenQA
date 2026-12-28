"""Portable configuration, file operations and display safety, using temporary data only."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import screenqa_win as app


class PortableCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.data = self.base / "移动目录"
        self.legacy = self.base / "legacy"
        old_paths = {k: getattr(app, k) for k in ("DATA_DIR", "CONFIG_PATH", "KB_DIR", "LOG_PATH")}
        for key, value in old_paths.items():
            self.addCleanup(setattr, app, key, value)
        self.use(patch.dict(os.environ, DEEPSEEK_API_KEY="", SCREENQA_HOTKEY="", SCREENQA_MODEL="",
                            SCREENQA_DATA_DIR="", SCREENQA_STARTUP_DIR=str(self.base / "startup")))
        self.use(patch.object(app, "LEGACY_DIR", self.legacy))
        self.use(patch.object(app, "_script_dir", return_value=self.base))
        self.use(patch.object(app.ImageGrab, "grab", side_effect=AssertionError("no screen")))
        self.use(patch.object(app, "_post_json", side_effect=AssertionError("no API")))
        app.init_paths(self.data)
        self.config = self.data / "config.json"

    def use(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def read_config(self):
        return json.loads(self.config.read_text(encoding="utf-8-sig"))

    def make_app(self):
        ui = app.ScreenQAApp.__new__(app.ScreenQAApp)
        ui.root = Mock()
        ui._refresh_kb = Mock()
        ui._set_status = Mock()
        ui._update_region_ui = Mock()
        ui.var_capture_scope = Mock()
        ui.var_capture_scope.get.return_value = app.CAPTURE_SCOPE_LABELS[1]
        ui.cfg = dict(app.DEFAULT_CONFIG)
        ui.state = "idle"
        ui._gen = 0
        ui._region = None
        ui._picking = False
        return ui


class ConfigTests(PortableCase):
    def test_default_environment_and_cli_path_precedence(self):
        self.assertEqual(app.init_paths(), self.base / "data")
        os.environ["SCREENQA_DATA_DIR"] = str(self.base / "env")
        self.assertEqual(app.init_paths(), self.base / "env")
        self.assertEqual(app.init_paths(self.data), self.data)
        self.assertEqual(app.load_config(), app.DEFAULT_CONFIG)
        self.assertEqual(self.read_config(), app.DEFAULT_CONFIG)

    def test_environment_key_does_not_persist_when_other_settings_change(self):
        for saved in ("", "local-only"):
            app.save_config({"api_key": saved, "model": "saved-model", "hotkey": "ctrl+f8"})
            with patch.dict(os.environ, DEEPSEEK_API_KEY="private-env", SCREENQA_MODEL="session-model",
                            SCREENQA_HOTKEY="alt+f7"):
                cfg = app.load_config()
                self.assertEqual(cfg["api_key"], "private-env")
                self.assertEqual(cfg["hotkey"], "alt+f7")
                app.save_config(dict(cfg, font_size=15))
                disk = self.read_config()
                self.assertFalse(disk.get("api_key"))
                self.assertEqual("credential_id" in disk, bool(saved))
                self.assertNotIn("private-env", self.config.read_text("utf-8"))
                with patch.dict(os.environ, DEEPSEEK_API_KEY=""):
                    self.assertEqual(app.load_config()["api_key"], saved)
                self.assertEqual((disk["hotkey"], disk["model"]), ("ctrl+f8", "saved-model"))
                self.assertEqual(disk["font_size"], 15)
                self.assertNotIn("private-env", app.LOG_PATH.read_text("utf-8") if app.LOG_PATH.exists() else "")

    def test_override_is_not_written_by_region_picker(self):
        os.environ["DEEPSEEK_API_KEY"] = "session-secret"
        ui = self.make_app()
        ui.cfg = app.load_config()
        ui._region = [1, 2, 50, 60]
        ui._apply_region_config("已保存")
        self.assertEqual(self.read_config()["api_key"], "")
        self.assertEqual(self.read_config()["capture_region"], ui._region)
        self.assertEqual(ui.cfg["api_key"], "session-secret")

    def test_invalid_config_never_grabs_monitor_or_overwrites_original(self):
        self.data.mkdir()
        for raw in ("not json", "[]", "null", "{"):
            with self.subTest(raw=raw):
                self.config.write_text(raw, encoding="utf-8")
                os.environ["DEEPSEEK_API_KEY"] = "session"
                cfg = app.load_config()
                with patch.object(app, "pick_monitor_rect") as choose:
                    with self.assertRaises(app.CaptureError):
                        app.capture_target_rect(cfg)
                    choose.assert_not_called()
                with self.assertRaises((OSError, app.UserError)):
                    app.save_config(cfg)
                self.assertEqual(self.config.read_text("utf-8"), raw)

    def test_corrupt_legacy_config_does_not_silently_enable_whole_monitor(self):
        self.legacy.mkdir()
        original = self.legacy / "config.json"
        app.init_paths()
        for text in ('{"capture_mode":"region",', '[]', 'null'):
            with self.subTest(text=text):
                original.write_text(text, encoding="utf-8")
                with patch.dict(os.environ, DEEPSEEK_API_KEY="synthetic"):
                    cfg = app.load_config()
                with patch.object(app, "pick_monitor_rect") as choose:
                    with self.assertRaises(app.CaptureError):
                        app.capture_target_rect(cfg)
                    choose.assert_not_called()
                self.assertFalse(app.CONFIG_PATH.exists())
                self.assertEqual(original.read_text("utf-8"), text)

    def test_old_format_migrates_bom_and_preserves_newer_kb_files(self):
        self.legacy.mkdir()
        (self.legacy / "config.json").write_text('{"font_size":15}', encoding="utf-8-sig")
        (self.legacy / "kb").mkdir()
        for name in ("notes.md", "new.text", "ignored.bin"):
            (self.legacy / "kb" / name).write_text("old", encoding="utf-8")
        app.init_paths()
        app.KB_DIR.mkdir(parents=True)
        (app.KB_DIR / "notes.md").write_text("new", encoding="utf-8")
        self.assertEqual(app.load_config()["font_size"], 15)
        self.assertEqual((app.KB_DIR / "notes.md").read_text("utf-8"), "new")
        self.assertEqual((app.KB_DIR / "new.text").read_text("utf-8"), "old")
        self.assertFalse((app.KB_DIR / "ignored.bin").exists())
        self.assertTrue((self.legacy / "config.json").exists())

    def test_explicit_data_dir_does_not_import_another_profiles_private_files(self):
        self.legacy.mkdir()
        (self.legacy / "config.json").write_text('{"api_key":"private-legacy"}', encoding="utf-8")
        self.assertEqual(app.load_config()["api_key"], "")
        self.assertNotIn("private-legacy", self.config.read_text("utf-8"))

    def test_replace_failure_preserves_existing_and_cleans_only_own_temp(self):
        app.save_config({"model": "original"})
        other = self.data / "config.json.tmp"
        other.write_text("existing file", encoding="utf-8")
        with patch.object(Path, "replace", side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                app.save_config({"model": "new"})
        self.assertEqual(self.read_config()["model"], "original")
        self.assertEqual(other.read_text("utf-8"), "existing file")
        self.assertEqual(set(self.data.iterdir()), {self.config, other})

    def test_empty_model_and_invalid_boolean_strings(self):
        cfg = app.normalize_config(dict(model="   ", base_url="  ", web_search="false",
                                        kb_enabled="0", autostart="false", hotkey="  "))
        for key in ("base_url", "model", "hotkey"):
            self.assertEqual(cfg[key], app.DEFAULT_CONFIG[key])
        self.assertFalse(cfg["web_search"] or cfg["kb_enabled"] or cfg["autostart"])

    def test_range_and_unknown_setting_round_trip(self):
        cfg = app.normalize_config(dict(card_width=10000, card_max_height=20, font_size="?", max_width=10,
                                        my_option={"中文": "保留"}))
        self.assertEqual([cfg[k] for k in ("card_width", "card_max_height", "font_size", "max_width")],
                         [1600, 200, 11, 800])
        app.save_config(cfg)
        self.assertEqual(app.load_config(), cfg)

    def test_bad_capture_mode_does_not_widen_a_selection(self):
        for mode in ("Region", "region ", None, "", "custom"):
            with self.subTest(mode=mode):
                cfg = app.normalize_config({"capture_mode": mode, "capture_region": [0, 0, 100, 100]})
                with patch.object(app, "valid_screen_region", return_value=[0, 0, 100, 100]), \
                     patch.object(app, "pick_monitor_rect") as choose:
                    try:
                        rect, is_region = app.capture_target_rect(cfg)
                        self.assertTrue(is_region)
                        self.assertEqual(rect, (0, 0, 100, 100))
                    except app.CaptureError:
                        pass
                    choose.assert_not_called()

    def test_failed_region_save_restores_ui_and_live_capture_scope(self):
        ui = self.make_app()
        ui.cfg.update(capture_mode="region", capture_region=[0, 0, 70, 70])
        ui._region = ui.cfg["capture_region"]
        with patch.object(app, "save_config", side_effect=PermissionError()):
            ui.clear_region()
            self.assertEqual(ui._region, ui.cfg["capture_region"])
            ui.var_capture_scope.set.assert_called_with(app.CAPTURE_SCOPE_LABELS[1])
            with patch.object(app, "valid_screen_region", side_effect=lambda x: x):
                ui._on_region_picked([0, 0, 80, 80])
                self.assertEqual(ui._region, ui.cfg["capture_region"])
            self.assertEqual(ui._set_status.call_args.args[1], "error")


class FileTests(PortableCase):
    def test_failed_import_keeps_existing_file_and_cleans_partial_copy(self):
        ui = self.make_app()
        app.KB_DIR.mkdir(parents=True)
        existing = app.KB_DIR / "notes.txt"
        existing.write_bytes(b"keep")
        source = self.base / "notes.txt"
        source.write_bytes(b"replacement")
        real_open = Path.open

        def disk_full(path, *args, **kwargs):
            stream = real_open(path, *args, **kwargs)
            if args and args[0] == "xb":
                stream.write(b"partial")
                stream.write = Mock(side_effect=OSError("private-error"))
            return stream

        with patch.object(app.filedialog, "askopenfilenames", return_value=[source]), \
                patch.object(Path, "open", disk_full):
            ui.import_kb_files()
        self.assertEqual(list(app.KB_DIR.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertEqual(source.read_bytes(), b"replacement")
        self.assertEqual(ui._set_status.call_args.args[1], "error")
        self.assertNotIn("private-error", app.LOG_PATH.read_text("utf-8"))

    def test_failed_picker_and_unavailable_kb_directory_leave_user_file_alone(self):
        ui = self.make_app()
        self.data.mkdir()
        app.KB_DIR.write_bytes(b"unrelated")
        with patch.object(app.filedialog, "askopenfilenames", side_effect=OSError()):
            ui.import_kb_files()
            ui._refresh_kb.assert_not_called()
        with patch.object(app.filedialog, "askopenfilenames", return_value=[self.base / "try.txt"]):
            ui.import_kb_files()
        self.assertEqual(ui._set_status.call_args.args[1], "error")
        self.assertEqual(app.KB_DIR.read_bytes(), b"unrelated")
        self.assertIsNone(app.open_kb())
        self.assertEqual(app.kb_stats(None), {"files": [], "qas": 0, "chunks": 0})

    def test_locked_file_and_no_selection_are_not_reported_as_deleted(self):
        ui = self.make_app()
        ui.kb_list = Mock()
        app.KB_DIR.mkdir(parents=True)
        file = app.KB_DIR / "keep.txt"
        file.write_bytes(b"keep")
        ui._kb_files = [file.name]
        with patch.object(app.messagebox, "askyesno", return_value=True) as ask:
            ui.kb_list.curselection.return_value = ()
            ui.delete_kb_selected()
            ask.assert_not_called()
            ui.kb_list.curselection.return_value = (0,)
            with patch.object(Path, "unlink", side_effect=PermissionError("locked")):
                ui.delete_kb_selected()
        self.assertEqual(file.read_bytes(), b"keep")
        self.assertEqual(ui._set_status.call_args.args, ("没有删除任何文件", "error"))

    def test_partial_kb_failures_do_not_mask_available_statistics(self):
        kb = Mock()
        kb.ensure.side_effect = kb.file_list.side_effect = OSError("unreadable")
        kb.qas.return_value, kb.chunks.return_value = [1], [1, 2]
        self.assertEqual(app.kb_stats(kb), {"files": [], "qas": 1, "chunks": 2})
        kb.qas.side_effect = kb.chunks.side_effect = OSError()
        self.assertEqual(app.kb_stats(kb), {"files": [], "qas": 0, "chunks": 0})

    def test_import_only_indexable_files_and_never_replace(self):
        ui = self.make_app()
        app.KB_DIR.mkdir(parents=True)
        (app.KB_DIR / "原文.txt").write_text("first", encoding="utf-8")
        docs = []
        for name, data in (("原文.txt", b"second"), ("a.md", b"info"),
                           ("ignored.exe", b"not text"), ("large.txt", b"a" * 2_000_001)):
            p = self.base / name
            p.write_bytes(data)
            docs.append(str(p))
        with patch.object(app.filedialog, "askopenfilenames", return_value=docs):
            ui.import_kb_files()
        self.assertEqual({p.name for p in app.KB_DIR.iterdir()}, {"原文.txt", "原文 (2).txt", "a.md"})
        self.assertEqual((app.KB_DIR / "原文.txt").read_text("utf-8"), "first")
        self.assertEqual((app.KB_DIR / "原文 (2).txt").read_text("utf-8"), "second")
        self.assertIn("2", ui._set_status.call_args.args[0])

    def test_delete_requires_confirmation_and_exact_top_level_file(self):
        ui = self.make_app()
        ui.kb_list = Mock()
        ui.kb_list.curselection.return_value = (0,)
        app.KB_DIR.mkdir(parents=True)
        sibling = self.data / "kb-backup"
        sibling.mkdir()
        outside = sibling / "safe.txt"
        outside.write_text("outside", encoding="utf-8")
        inside = app.KB_DIR / "safe.txt"
        inside.write_text("inside", encoding="utf-8")
        with patch.object(app.messagebox, "askyesno", return_value=True) as confirm:
            ui._kb_files = [{"name": "../kb-backup/safe.txt"}]
            ui.delete_kb_selected()
            self.assertTrue(outside.exists())
            ui._kb_files = [{"name": "safe.txt"}]
            confirm.return_value = False
            ui.delete_kb_selected()
            self.assertTrue(inside.exists())
            confirm.return_value = True
            ui.delete_kb_selected()
            self.assertFalse(inside.exists())
            self.assertTrue(outside.exists())

    def test_bad_hotkeys_do_not_silently_register_another_key(self):
        for spec in ("ctrl+a+b", "alt+ß", "ctrl+界", "ctrl++a", "+alt+a", "ctrl+f1+",
                     "a", "ctrl", "ctrl+f25", "ctrl+enter+escape", ""):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                app.parse_hotkey(spec)

    def test_valid_hotkey_aliases_and_normalization(self):
        self.assertEqual(app.parse_hotkey(" control + ALT + q "), (app.MOD_ALT | app.MOD_CONTROL, 81))
        self.assertEqual(app.parse_hotkey("meta+shift+F24"), (app.MOD_WIN | app.MOD_SHIFT, 0x87))
        self.assertEqual(app.parse_hotkey("super+del"), app.parse_hotkey("win+delete"))
        self.assertEqual(app.hotkey_label("control+alt+f7"), "Ctrl+Alt+F7")
        self.assertEqual(app.hotkey_label("super+shift+space"), "Win+Shift+Space")


if __name__ == "__main__":
    unittest.main()
