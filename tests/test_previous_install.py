"""Taking over from an older SongSnap install: the .env names, settings, library and models."""

import os
from pathlib import Path
import sys
import tempfile
from unittest import mock
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from app_case import AppStateCase
import legacy_names
from session_store import _load_dotenv, load_app_prefs


class OldEnvNamesTests(unittest.TestCase):
    def _load(self, text: str, environ: dict | None = None) -> dict:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, environ or {}, clear=True):
            (Path(tmp) / ".env").write_text(text, encoding="utf-8")
            _load_dotenv(Path(tmp))
            prefs = load_app_prefs(Path(tmp))
            return dict(os.environ) | {"prefs": prefs}

    def test_old_privacy_and_offline_lines_still_apply(self):
        env = self._load("SONGSNAP_PRIVACY=1\nSONGSNAP_OFFLINE=1\n")
        self.assertTrue(env["prefs"]["privacy_forced_by_env"])
        self.assertTrue(env["prefs"]["offline_forced_by_env"])

    def test_new_name_wins_regardless_of_order_and_process_env_wins_over_both(self):
        env = self._load("SONGSNAP_RESCUE=off\nHEARSHAPE_RESCUE=auto\n")
        self.assertEqual(env["HEARSHAPE_RESCUE"], "auto")
        env = self._load("SONGSNAP_RESCUE=off\nHEARSHAPE_RESCUE=auto\n", {"HEARSHAPE_RESCUE": "noisy"})
        self.assertEqual(env["HEARSHAPE_RESCUE"], "noisy")


class CopyFromOldFolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old = Path(tmp.name) / "SongSnap"
        self.new = Path(tmp.name) / "HearShape"
        for folder in (self.old / "library", self.old / "models", self.old / ".songsnap_cache", self.new):
            folder.mkdir(parents=True)
        (self.old / ".env").write_text("SONGSNAP_PRIVACY=1\n", "utf-8")
        (self.old / "library" / "mine.wav").write_bytes(b"wav")
        (self.old / "models" / "net.onnx").write_bytes(b"onnx")
        (self.old / ".songsnap_cache" / "app_prefs.json").write_text("{}", "utf-8")

    def test_settings_library_and_models_are_copied_once_and_never_overwritten(self):
        (self.new / "models").mkdir()
        (self.new / "models" / "net.onnx").write_bytes(b"newer")
        legacy_names.adopt_legacy_install(self.new)
        self.assertEqual((self.new / ".env").read_text("utf-8"), "SONGSNAP_PRIVACY=1\n")
        self.assertTrue((self.new / "library" / "mine.wav").is_file())
        self.assertEqual((self.new / "models" / "net.onnx").read_bytes(), b"newer")
        self.assertTrue((self.old / "library" / "mine.wav").is_file())
        (self.new / "library" / "mine.wav").unlink()
        legacy_names.adopt_legacy_install(self.new)
        self.assertFalse((self.new / "library" / "mine.wav").exists())

    def test_a_checkout_that_is_itself_named_songsnap_is_left_alone(self):
        legacy_names.adopt_legacy_install(self.old)
        self.assertEqual(sorted(p.name for p in self.old.iterdir()), [".env", ".songsnap_cache", "library", "models"])

    def test_an_interrupted_cache_copy_is_not_treated_as_complete(self):
        def half_copy(source, target, *args, **kwargs):
            Path(target).mkdir()
            raise OSError("disk full")

        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch.object(legacy_names.shutil, "copytree", half_copy):
                self.assertEqual(legacy_names.default_cache_dir(self.new), self.old / ".songsnap_cache")
            cache = legacy_names.default_cache_dir(self.new)
        self.assertTrue((cache / "app_prefs.json").is_file())


class CopyProblemsTests(AppStateCase):
    def test_one_unreadable_file_does_not_stop_the_rest_of_the_migration(self):
        old, new = self.tmp / "SongSnap", self.tmp / "HearShape"
        new.mkdir()
        for name in ("library", "models"):
            (old / name).mkdir(parents=True)
        (old / "library" / "bad.wav").write_bytes(b"bad")
        (old / "models" / "good.bin").write_bytes(b"good")
        real = legacy_names.shutil.copy2

        def copy(source, target, **kwargs):
            if Path(source).name == "bad.wav":
                raise PermissionError("locked")
            return real(source, target, **kwargs)

        with mock.patch.object(legacy_names.shutil, "copy2", copy):
            legacy_names.adopt_legacy_install(new)
        self.assertEqual((new / "models" / "good.bin").read_bytes(), b"good")
        self.assertFalse((new / ".legacy_adopted").exists())
        legacy_names.adopt_legacy_install(new)
        self.assertTrue((new / "library" / "bad.wav").exists())
        self.assertTrue((new / ".legacy_adopted").exists())


class LateLibraryCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_the_old_library_can_be_copied_after_startup(self):
        old, new = self.tmp / "SongSnap", self.tmp / "HearShape"
        (old / "library").mkdir(parents=True)
        new.mkdir()
        (old / "library" / "mine.wav").write_bytes(b"wav")
        (old / ".env").write_text("A=1\n", "utf-8")
        finish = legacy_names.adopt_legacy_install(new, defer_library=True)
        self.assertTrue((new / ".env").is_file())
        self.assertFalse((new / "library" / "mine.wav").exists())
        self.assertFalse((new / ".legacy_adopted").exists())
        finish()
        self.assertTrue((new / "library" / "mine.wav").is_file())
        self.assertTrue((new / ".legacy_adopted").is_file())


if __name__ == "__main__":
    unittest.main()
