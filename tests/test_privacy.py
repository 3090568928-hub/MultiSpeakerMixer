# -*- coding: utf-8 -*-
"""Privacy gate: the published tree must not leak machine identity or local paths.

Generic patterns are always checked. Maintainers add their own literal identifiers (user
name, host name, speaker serial suffixes...) through the ``MSM_PRIVACY_DENYLIST`` env var
(comma separated) or a git-ignored ``.privacy-denylist`` file (one literal per line), so the
identifiers themselves never have to be committed.
"""
import os
import pathlib
import re
import unittest

import support

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv"}
TEXT_SUFFIXES = {".py", ".md", ".json", ".html", ".ps1", ".cmd", ".cs", ".yml", ".yaml", ".txt", ".toml", ".cfg", ""}

# Patterns are assembled from fragments so that a literal grep for host-name prefixes over the
# published tree (part of the release audit) does not hit this file itself.
_HOST_PREFIX = "DESK" + "TOP-"

GENERIC_PATTERNS = {
    "windows default host name": re.compile(r"\b" + _HOST_PREFIX + r"[A-Z0-9]{7}\b"),
    "private LAN IPv4": re.compile(r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"),
    "concrete user profile path": re.compile(
        r"\b[A-Za-z]:[\\/]+Users[\\/]+(?!Public\b|Default\b|<|%|\{|\$|YOUR|you\b|name\b)[^\\/\s\"'`<>|]+",
        re.IGNORECASE),
    "MAC address": re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"),
    "CoreAudio endpoint id": re.compile(r"\{0\.0\.0\.00000000\}\.\{[0-9a-fA-F-]{36}\}"),
}


def iter_repo_text_files():
    for dirpath, dirnames, filenames in os.walk(support.REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = pathlib.Path(dirpath) / fn
            if fn == ".privacy-denylist" or p.suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                yield p, p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                yield p, p.read_bytes().decode("latin-1")


def load_denylist() -> list[str]:
    items = [x.strip() for x in os.environ.get("MSM_PRIVACY_DENYLIST", "").split(",")]
    f = support.REPO_ROOT / ".privacy-denylist"
    if f.exists():
        items += [x.strip() for x in f.read_text(encoding="utf-8").splitlines()]
    return [x for x in items if len(x) >= 3 and not x.startswith("#")]


def scan_text(text: str, denylist: list[str]) -> list[str]:
    hits = [label for label, rx in GENERIC_PATTERNS.items() if rx.search(text)]
    low = text.lower()
    hits += [f"denylisted literal #{i}" for i, lit in enumerate(denylist) if lit.lower() in low]
    return hits


class PrivacyGateTests(unittest.TestCase):
    def test_scanner_detects_seeded_leaks(self):
        # built at runtime so this file itself stays clean
        seeds = [
            "host " + _HOST_PREFIX + "AB12CD3",
            "ping " + "192." + "168.7.21",
            "C:" + "\\Users\\" + "alice\\Music",
            "mac " + ":".join(["a4"] * 6),
            "{0.0.0." + "00000000}.{" + "12345678-1234-1234-1234-1234567890ab}",
        ]
        for s in seeds:
            with self.subTest(seed=s):
                self.assertTrue(scan_text(s, []), s)
        self.assertEqual(scan_text("serial XYZ-0042 here", ["xyz-0042"]), ["denylisted literal #0"])

    def test_scanner_allows_placeholders(self):
        for ok in ("%USERPROFILE%\\Music", "C:\\Users\\<you>\\Music", "C:\\Users\\Public\\x",
                   "http://127.0.0.1:6980/", "version 10.0.19045"):
            with self.subTest(ok=ok):
                self.assertEqual(scan_text(ok, []), [])

    def test_repository_tree_has_no_privacy_leaks(self):
        deny = load_denylist()
        leaks = {}
        files = 0
        for path, text in iter_repo_text_files():
            files += 1
            hits = scan_text(text, deny)
            if hits:
                leaks[str(path.relative_to(support.REPO_ROOT))] = hits
        self.assertGreater(files, 20)
        self.assertEqual(leaks, {})

    def test_no_binaries_or_installers_committed(self):
        banned = {".exe", ".dll", ".sys", ".zip", ".msi", ".cat", ".inf", ".pyd"}
        found = []
        for dirpath, dirnames, filenames in os.walk(support.REPO_ROOT):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            found += [fn for fn in filenames if pathlib.Path(fn).suffix.lower() in banned]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
