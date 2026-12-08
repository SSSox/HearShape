"""The app's own browser windows must not go online by themselves."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import desktop_window
import widget_host


class QuietBrowserTests(unittest.TestCase):
    def test_windows_of_our_own_do_not_fetch_or_report_by_themselves(self):
        for switch in ("--disable-component-update", "--disable-background-networking", "--disable-sync"):
            self.assertIn(switch, desktop_window.QUIET_BROWSER_ARGS)
            self.assertIn(switch, widget_host.QUIET_NETWORK_ARGS)
        source = Path(desktop_window.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("*QUIET_BROWSER_ARGS,"), 2, "both Edge windows must start with them")
        self.assertIn('"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"', Path(widget_host.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
