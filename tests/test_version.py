"""VERSION is the single source of the release number; documents and the dependency lock must agree with it."""

import base64
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
NUMERIC = VERSION.split("-", 1)[0]
# A release number written in prose or file names: "v0.1.0" or "0.1.0-alpha", never an IP address.
MENTION = re.compile(r"\bv(\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)(?:\.\d+)?)?)|\b(\d+\.\d+\.\d+-(?:alpha|beta|rc)(?:\.\d+)?)")


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def documents() -> list[str]:
    names = ["README.md", "README.ru.md", "SECURITY.md", "CONTRIBUTING.md"]
    names += [f"docs/{p.name}" for p in (ROOT / "docs").iterdir() if p.suffix in (".md", ".html")]
    templates = ROOT / ".github" / "ISSUE_TEMPLATE"
    if templates.is_dir():  # absent from the release ZIP
        names += [f".github/ISSUE_TEMPLATE/{p.name}" for p in templates.glob("*.md")]
    return names


class VersionTests(unittest.TestCase):
    def test_version_file_is_a_release_number(self):
        self.assertRegex(VERSION, r"^\d+\.\d+\.\d+(-(alpha|beta|rc)(\.\d+)?)?$")

    def test_documents_name_the_current_version_only(self):
        for name in documents():
            with self.subTest(name=name):
                found = {a or b for a, b in MENTION.findall(read(name))}
                self.assertLessEqual(found, {VERSION}, f"{name} disagrees with VERSION={VERSION}")
        for name in ("README.md", "README.ru.md", "SECURITY.md", "docs/index.html", "docs/index.ru.html"):
            with self.subTest(required=name):
                self.assertIn(f"v{VERSION}", read(name))

    def test_extension_and_crates_carry_the_numeric_part(self):
        manifest = json.loads(read("browser_extension/manifest.json"))
        self.assertEqual(manifest["version"], NUMERIC)
        for crate in ("launcher", "installer"):
            with self.subTest(crate=crate):
                declared = re.search(r'(?m)^version = "([^"]+)"', read(f"rust/{crate}/Cargo.toml"))
                self.assertEqual(declared.group(1), NUMERIC)

    def test_build_scripts_and_apps_do_not_hardcode_it(self):
        for name in ("build_release_zip.ps1", "build_exe_and_installer.ps1", "rust/launcher/src/main.rs"):
            with self.subTest(name=name):
                self.assertNotIn(VERSION, read(name))
                self.assertIn("VERSION", read(name))
        installer = read("rust/installer/src/main.rs").split("#[cfg(test)]")[0]
        self.assertNotIn(VERSION, installer)
        self.assertIn('include_str!("../../../VERSION")', installer)

    def test_extension_key_gives_the_id_the_server_accepts(self):
        key = base64.b64decode(json.loads(read("browser_extension/manifest.json"))["key"])
        extension_id = "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(key).hexdigest()[:32])
        accepted = re.search(r'COMPANION_CHROME_ID = "([a-p]{32})"', read("session_store.py"))
        self.assertEqual(extension_id, accepted.group(1))


def pins(text: str) -> dict[str, str]:
    return {name.lower().replace("_", "-"): version for name, version in re.findall(r"(?m)^([A-Za-z0-9_.-]+)==([^\s;\\]+)", text)}


class DependencyLockTests(unittest.TestCase):
    def test_lock_holds_every_direct_pin_with_hashes(self):
        direct, lock = pins(read("requirements.txt")), read("requirements-lock.txt")
        locked = pins(lock)
        self.assertTrue(direct)
        for name, version in direct.items():
            with self.subTest(name=name):
                self.assertEqual(locked.get(name), version, "regenerate requirements-lock.txt (see CONTRIBUTING.md)")
        for block in re.split(r"(?m)^(?=[A-Za-z0-9])", lock):
            if "==" in block:
                self.assertIn("--hash=sha256:", block, block.splitlines()[0])

    def test_every_locked_package_has_a_license_notice(self):
        notices = read("THIRD_PARTY_NOTICES.md").lower()
        for name in pins(read("requirements-lock.txt")):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", notices)


if __name__ == "__main__":
    unittest.main()
