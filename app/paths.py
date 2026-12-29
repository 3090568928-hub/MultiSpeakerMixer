# -*- coding: utf-8 -*-
"""Filesystem layout helpers: repo root, config dir, per-user data dir and traversal-safe joins."""
from __future__ import annotations

import os
import pathlib
import re
import socket
import time

from app import APP_NAME

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
PROFILES_DIR = CONFIG_DIR / "profiles"
UI_DIR = REPO_ROOT / "ui"

USER_CONFIG_NAME = "devices.json"
EXAMPLE_CONFIG_NAME = "devices.example.json"
USER_PROFILES_NAME = "profiles.json"
EXAMPLE_PROFILES_NAME = "profiles.example.json"

_WIN_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class UnsafePathError(ValueError):
    """Raised when a user supplied relative path tries to escape its sandbox directory."""


def data_dir(create: bool = True) -> pathlib.Path:
    """Per-user writable data directory (state, logs, browser profile).

    ``MSM_DATA_DIR`` overrides the location (used by tests and portable installs).
    """
    override = os.environ.get("MSM_DATA_DIR", "").strip()
    if override:
        base = pathlib.Path(override)
    else:
        local = os.environ.get("LOCALAPPDATA", "").strip()
        root = pathlib.Path(local) if local else pathlib.Path.home() / "AppData" / "Local"
        base = root / APP_NAME
    if create:
        base.mkdir(parents=True, exist_ok=True)
    return base


def chromium_candidates() -> list[pathlib.Path]:
    """Edge first (always present on Windows 10/11), then Chrome system/user installs."""
    out: list[pathlib.Path] = []
    for env_key, rel in (
        ("ProgramFiles(x86)", r"Microsoft\Edge\Application\msedge.exe"),
        ("ProgramFiles", r"Microsoft\Edge\Application\msedge.exe"),
        ("ProgramFiles", r"Google\Chrome\Application\chrome.exe"),
        ("ProgramFiles(x86)", r"Google\Chrome\Application\chrome.exe"),
        ("LOCALAPPDATA", r"Google\Chrome\Application\chrome.exe"),
    ):
        root = os.environ.get(env_key, "").strip()
        if root:
            out.append(pathlib.Path(root) / rel)
    return out


def find_chromium() -> pathlib.Path | None:
    return next((p for p in chromium_candidates() if p.is_file()), None)


def safe_child(base: pathlib.Path, relative: str) -> pathlib.Path:
    """Resolve ``relative`` strictly inside ``base``.

    Rejects: empty values, NUL bytes, absolute / drive-letter / UNC paths, NTFS alternate data
    streams (``:``), ``..`` segments, Windows reserved device names and anything that resolves
    (e.g. through a junction) outside ``base``.
    """
    if not isinstance(relative, str) or not relative.strip():
        raise UnsafePathError("empty path")
    if "\x00" in relative:
        raise UnsafePathError("NUL byte in path")
    rel = relative.strip().replace("\\", "/")
    if rel.startswith("/") or _DRIVE_RE.match(rel):
        raise UnsafePathError("absolute paths are not allowed")
    if ":" in rel:
        raise UnsafePathError("alternate data streams are not allowed")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts:
        raise UnsafePathError("empty path")
    for part in parts:
        if part == "..":
            raise UnsafePathError("parent directory segments are not allowed")
        stem = part.split(".", 1)[0].lower()
        if stem in _WIN_RESERVED:
            raise UnsafePathError(f"reserved device name: {part}")
        if part.endswith((" ", ".")):
            raise UnsafePathError("trailing dot/space segments are not allowed")
    base_resolved = base.resolve()
    candidate = base_resolved.joinpath(*parts).resolve()
    if candidate != base_resolved and base_resolved not in candidate.parents:
        raise UnsafePathError("path escapes its base directory")
    return candidate


def atomic_write_text(path: pathlib.Path, text: str) -> None:
    """Write UTF-8 text atomically (temp file + os.replace) so readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class SingleInstance:
    """Loopback TCP port lock: the cheapest cross-process single-instance guard on Windows."""

    def __init__(self, port: int) -> None:
        self.port = int(port)
        self._sock: socket.socket | None = None

    def acquire(self) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", self.port))
            s.listen(1)
        except OSError:
            s.close()
            return False
        self._sock = s
        return True

    def release(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None


class RotatingLog:
    """Tiny append-only log that truncates itself once it grows past ``max_bytes``."""

    def __init__(self, path: pathlib.Path, max_bytes: int = 200_000) -> None:
        self.path = path
        self.max_bytes = max_bytes

    def __call__(self, msg: str) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                self.path.unlink()
            with self.path.open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass
