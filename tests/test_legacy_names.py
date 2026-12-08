import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from legacy_names import adopt_legacy_env, default_cache_dir


class LegacyNamesTest(unittest.TestCase):
    def test_old_env_variable_applies_but_new_one_wins(self):
        env = {"SONGSNAP_CACHE": "0", "SONGSNAP_RESCUE": "off", "HEARSHAPE_RESCUE": "auto"}
        adopt_legacy_env(env)
        self.assertEqual(env["HEARSHAPE_CACHE"], "0")
        self.assertEqual(env["HEARSHAPE_RESCUE"], "auto")

    def test_old_settings_follow_the_rename(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            app = Path(tmp) / "app"
            (app / ".songsnap_cache").mkdir(parents=True)
            (app / ".songsnap_cache" / "app_prefs.json").write_text("{}")
            cache = default_cache_dir(app)
            self.assertEqual(cache.name, ".hearshape_cache")
            self.assertTrue((cache / "app_prefs.json").is_file())

    def test_previous_install_folder_is_copied_not_moved(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            old = Path(tmp) / "SongSnap" / ".songsnap_cache"
            old.mkdir(parents=True)
            (old / "collections.json").write_text("[]")
            cache = default_cache_dir(Path(tmp) / "HearShape")
            self.assertTrue((cache / "collections.json").is_file())
            self.assertTrue(old.is_dir())


if __name__ == "__main__":
    unittest.main()
