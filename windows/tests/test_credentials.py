"""Exercise actual CurrentUser DPAPI under temporary roots, never live credentials."""
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("Windows only")

from test_storage import PortableCase
import screenqa_win as app
import credentials


class CredentialTests(PortableCase):
    KEY = "test-仅本机-credential-419"

    def legacy_config(self):
        self.data.mkdir(exist_ok=True)
        cfg = {"api_key": self.KEY, "future": [1, 2], "capture_region": [-90, 0, 60, 70],
               "model": "mock", "base_url": "https://localhost.invalid/v1/"}
        self.config.write_text(json.dumps(cfg), encoding="utf-8-sig")
        return self.config.read_bytes()

    def record(self):
        return self.data / "credentials" / (self.read_config()["credential_id"] + ".dpapi")

    def files(self):
        return {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file() and p.suffix != ".log"}

    def assert_no_secret(self):
        for path in self.data.rglob("*"):
            if path.is_file():
                for value in (self.KEY.encode(), self.KEY.encode("utf-16-le"),
                              json.dumps(self.KEY)[1:-1].encode()):
                    self.assertNotIn(value, path.read_bytes())

    def test_dpapi_roundtrip_migrates_once_preserving_unknown_and_region(self):
        self.legacy_config()
        cfg = app.load_config()
        self.assertEqual(cfg["api_key"], self.KEY)
        self.assertEqual(cfg["capture_mode"], "region")
        self.assertEqual(self.read_config()["future"], [1, 2])
        self.assertNotIn("api_key", self.read_config())
        self.assertNotIn("credential_id", cfg)
        self.assertTrue(self.record().is_file())
        self.assert_no_secret()
        before = self.files()
        self.assertEqual(app.load_config(), cfg)
        self.assertEqual(self.files(), before)
        app.save_config(dict(cfg, hotkey="alt+f6"))
        self.assertEqual(self.record().read_bytes(), before[self.record()])
        self.assertEqual(app.load_config()["api_key"], self.KEY)
        self.assert_no_secret()

    def test_prior_profile_migration_keeps_legacy_original(self):
        self.legacy.mkdir()
        origin = self.legacy / "config.json"
        origin.write_text(json.dumps({"api_key": self.KEY}), encoding="utf-8-sig")
        old = origin.read_bytes()
        app.init_paths()
        self.data, self.config = app.DATA_DIR, app.CONFIG_PATH
        self.assertEqual(app.load_config()["api_key"], self.KEY)
        self.assertEqual(origin.read_bytes(), old)
        self.assert_no_secret()

    def test_rotation_and_clear_only_retire_own_verified_record(self):
        app.save_config({"api_key": self.KEY})
        old = self.record()
        other = old.parent / "unrelated.dpapi"
        other.write_bytes(b"keep")
        app.save_config({"api_key": "other"})
        current = self.record()
        self.assertNotEqual(old, current)
        self.assertFalse(old.exists())
        self.assertEqual(app.load_config()["api_key"], "other")
        app.save_config({"api_key": ""})
        self.assertFalse(current.exists())
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertEqual(app.load_config()["api_key"], "")
        self.assertNotIn("credential_id", self.read_config())

    def test_malformed_address_does_not_bind_legacy_key_to_a_different_host(self):
        self.data.mkdir()
        for invalid in (None, False, 0, [], "", "  ", "http://example.invalid", "https://example.invalid/?x=1"):
            with self.subTest(address=invalid):
                raw = json.dumps({"api_key": self.KEY, "base_url": invalid}).encode()
                self.config.write_bytes(raw)
                loaded = app.load_config()
                self.assertTrue(loaded.get("_credential_error"))
                self.assertEqual(loaded["api_key"], "")
                self.assertEqual(self.files(), {self.config: raw})
        app.save_config(dict(loaded, api_key="replacement", base_url="https://example.invalid"),
                        replace_unreadable=True)
        self.assertEqual(app.load_config()["api_key"], "replacement")

    def test_provider_failure_leaves_original_and_disables_online_until_restart(self):
        old = self.legacy_config()
        with patch.object(credentials, "_crypt", side_effect=OSError(self.KEY)), \
                patch.dict(os.environ, DEEPSEEK_API_KEY="session"):
            cfg = app.load_config()
            self.assertTrue(cfg["_credential_error"])
            self.assertEqual(cfg["api_key"], "")
            self.assertEqual(cfg["capture_mode"], "region")
            with self.assertRaises(app.UserError):
                app.save_config(cfg)
            self.assertEqual(self.config.read_bytes(), old)
            self.assertNotIn(self.KEY, app.LOG_PATH.read_text("utf-8"))
        self.assertEqual(app.load_config()["api_key"], self.KEY)
        self.assert_no_secret()

    def test_migration_rejected_when_cannot_verify_new_record(self):
        old = self.legacy_config()
        with patch.object(credentials, "read", return_value="other"):
            self.assertTrue(app.load_config()["_credential_error"])
        self.assertEqual(self.files(), {self.config: old})

    def test_failed_config_commit_keeps_original_at_migration_and_rotation(self):
        old = self.legacy_config()
        with patch.object(Path, "replace", side_effect=PermissionError()):
            self.assertTrue(app.load_config()["_credential_error"])
        self.assertEqual(self.files(), {self.config: old})
        cfg = app.load_config()
        before = self.files()
        with patch.object(Path, "replace", side_effect=PermissionError()), self.assertRaises(PermissionError):
            app.save_config(dict(cfg, api_key="replacement"))
        self.assertEqual(self.files(), before)
        self.assertEqual(app.load_config()["api_key"], self.KEY)

    def test_corrupt_missing_and_oversized_file_not_overwritten_by_implicit_save(self):
        app.save_config({"api_key": self.KEY})
        path = self.record()
        for bad in (b"", b"bad", bytes(65537), None):
            with self.subTest(size=None if bad is None else len(bad)):
                if bad is None:
                    path.unlink()
                else:
                    path.write_bytes(bad)
                before = self.files()
                cfg = app.load_config()
                self.assertEqual(cfg["api_key"], "")
                self.assertTrue(cfg["_credential_error"])
                for allow in (True, False):
                    with self.assertRaises(app.UserError):
                        app.save_config(cfg, replace_unreadable=allow)
                self.assertEqual(before, self.files())
        app.save_config(dict(cfg, api_key="new"), replace_unreadable=True)
        self.assertEqual(app.load_config()["api_key"], "new")
        self.assertNotIn("_credential_error", self.read_config())

    def test_traversal_and_conflicting_fields_fail_closed(self):
        self.data.mkdir()
        outside = self.data / "keep.dpapi"
        outside.write_bytes(b"KEEP")
        for value in ("../keep", "0" * 33, "", [], 0, None):
            self.config.write_text(json.dumps({"credential_id": value}), encoding="utf-8")
            self.assertTrue(app.load_config()["_credential_error"])
        self.config.write_text(json.dumps({"credential_id": "0"*32, "api_key": self.KEY}), encoding="utf-8")
        self.assertEqual(app.load_config()["api_key"], "")
        self.assertEqual(outside.read_bytes(), b"KEEP")

    def test_binding_prevents_swapped_records_and_config_endpoint_edits(self):
        app.save_config({"api_key": self.KEY})
        path, sealed = self.record(), self.record().read_bytes()
        alt = path.with_name("0" * 32 + ".dpapi")
        shutil.copyfile(path, alt)
        for changes in (dict(credential_id=alt.stem), dict(base_url="https://different.invalid")):
            original = self.config.read_bytes()
            self.config.write_text(json.dumps(dict(self.read_config(), **changes)), encoding="utf-8")
            self.assertTrue(app.load_config()["_credential_error"])
            self.assertEqual(path.read_bytes(), sealed)
            self.config.write_bytes(original)
        app.save_config(dict(app.load_config(), base_url="https://new.invalid"))
        self.assertEqual(app.load_config()["api_key"], self.KEY)
        self.assertNotEqual(self.record(), path)
        self.assertTrue(alt.is_file())

    def test_env_at_migration_and_endpoint_change_cannot_rebind_disk_key(self):
        self.legacy_config()
        with patch.dict(os.environ, DEEPSEEK_API_KEY="session-value"):
            cfg = app.load_config()
            self.assertEqual(cfg["api_key"], "session-value")
            app.save_config(dict(cfg, model="edited"))
            before = self.files()
            with self.assertRaises(app.UserError):
                app.save_config(dict(cfg, base_url="https://changed.invalid"))
            self.assertEqual(before, self.files())
            self.assertNotIn(b"session-value", self.config.read_bytes())
        self.assertEqual(app.load_config()["api_key"], self.KEY)

    def test_exclusive_create_collision_keeps_existing_file(self):
        app.save_config({"api_key": self.KEY})
        before = self.files()
        with patch.object(credentials.uuid, "uuid4") as make_id:
            make_id.return_value.hex = self.record().stem
            with self.assertRaises(app.UserError):
                app.save_config({"api_key": "changed"})
        self.assertEqual(before, self.files())

    def test_too_long_or_invalid_input_never_serializes(self):
        for bad in ("x" * 16385, "\ud800"):
            with self.assertRaises(app.UserError):
                app.save_config({"api_key": bad})
            self.assertEqual(self.files(), {})
        self.config.write_text('{"api_key": [1]}', encoding="utf-8")
        self.assertTrue(app.load_config()["_credential_error"])

    def test_external_edit_during_write_aborts_and_preserves_newer_version(self):
        app.save_config({"api_key": self.KEY})
        before = self.files()
        publish = app._write_config
        def competing(saved, disk):
            self.config.write_text(json.dumps(dict(saved, model="competing")), encoding="utf-8")
            publish(saved, disk)
        with patch.object(app, "_write_config", side_effect=competing), self.assertRaises(app.UserError):
            app.save_config({"api_key": "replacement"})
        self.assertEqual(set(self.files()), set(before))
        self.assertEqual(app.load_config()["model"], "competing")
        self.assertEqual(app.load_config()["api_key"], self.KEY)
