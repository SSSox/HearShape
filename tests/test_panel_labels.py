"""Labels the main panel writes itself: the support link and the history badges."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUPPORT_URL = "https://ko-fi.com/sssox"


class SupportLinkTests(unittest.TestCase):
    def test_panel_footer_opens_the_support_page_in_a_new_tab(self):
        page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        footer = page[page.index('class="footer-actions"'):]
        link = re.search(r'<a[^>]*id="supportLink"[^>]*>', footer[:footer.index("</div>")])
        self.assertIsNotNone(link, "support link is missing from the panel footer")
        self.assertIn(f'href="{SUPPORT_URL}"', link.group(0))
        self.assertIn('target="_blank"', link.group(0))
        self.assertIn('rel="noopener noreferrer"', link.group(0))

    def test_link_label_is_translated_in_all_five_languages(self):
        source = (ROOT / "static" / "i18n.js").read_text(encoding="utf-8")
        labels = re.findall(r"'scene\.footer_support': '([^']+)'", source)
        self.assertEqual(len(labels), 5)
        self.assertEqual(len(set(labels)), 5, "each language needs its own label")
        self.assertIn("supportLink: 'scene.footer_support'", source)


class HistoryBadgeTests(unittest.TestCase):
    def test_buffer_and_file_badges_follow_the_interface_language(self):
        # The badge sits inside .history-title, which the page translator leaves alone,
        # so the script has to translate it where it is written.
        script = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        line = next(row for row in script.splitlines() if "const shortTag" in row)
        self.assertIn("tr('history.from_buffer'", line)
        self.assertIn("translate('Из файла')", line)


if __name__ == "__main__":
    unittest.main()
