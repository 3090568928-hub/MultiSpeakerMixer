# -*- coding: utf-8 -*-
"""VBAN-TEXT remote control for VB-Audio Matrix + safe command builders.

VB-Audio Matrix accepts plain-text scripting commands inside VBAN "TEXT" sub-protocol UDP
packets (default ``127.0.0.1:6980``, stream name ``Command1``). Every builder below validates
its inputs so a hostile config value can never inject an extra ``;`` separated command.
"""
from __future__ import annotations

import re
import socket
import struct
import subprocess
import threading
import time
from typing import Iterable

VBAN_MAGIC = b"VBAN"
VBAN_PROTOCOL_TEXT = 0x40
VBAN_DATATYPE_UTF8 = 0x10
VBAN_HEADER_FMT = "<4s4B16sI"
VBAN_HEADER_SIZE = struct.calcsize(VBAN_HEADER_FMT)  # 28 bytes
VBAN_MAX_PAYLOAD = 1436

_SLOT_RE = re.compile(r"^[A-Z]{2,6}[0-9]{1,2}$")
_STREAM_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
CREATE_NO_WINDOW = 0x08000000

RESTART_ENGINE = "Command.Restart;"


class VbanError(ValueError):
    pass


def build_text_packet(text: str, stream: str = "Command1", frame: int = 0) -> bytes:
    if not _STREAM_RE.match(stream):
        raise VbanError(f"invalid VBAN stream name {stream!r}")
    payload = text.encode("utf-8")
    if not payload:
        raise VbanError("empty command")
    if len(payload) > VBAN_MAX_PAYLOAD:
        raise VbanError(f"command longer than {VBAN_MAX_PAYLOAD} bytes")
    header = struct.pack(
        VBAN_HEADER_FMT, VBAN_MAGIC, VBAN_PROTOCOL_TEXT, 0x00, 0x00, VBAN_DATATYPE_UTF8,
        stream.encode("ascii").ljust(16, b"\x00"), frame & 0xFFFFFFFF,
    )
    return header + payload


def parse_text_packet(packet: bytes) -> tuple[str, int, str]:
    """Inverse of :func:`build_text_packet` -> (stream, frame, text). Used by tests/diagnostics."""
    if len(packet) < VBAN_HEADER_SIZE:
        raise VbanError("packet too short")
    magic, proto, _, _, dtype, stream, frame = struct.unpack(VBAN_HEADER_FMT, packet[:VBAN_HEADER_SIZE])
    if magic != VBAN_MAGIC or proto != VBAN_PROTOCOL_TEXT or dtype != VBAN_DATATYPE_UTF8:
        raise VbanError("not a VBAN text packet")
    return stream.rstrip(b"\x00").decode("ascii"), frame, packet[VBAN_HEADER_SIZE:].decode("utf-8")


class VbanTextClient:
    """Fire-and-forget UDP sender with a monotonically increasing frame counter."""

    def __init__(self, host: str = "127.0.0.1", port: int = 6980, stream: str = "Command1") -> None:
        self.addr = (host, int(port))
        self.stream = stream
        self._frame = 0
        self._lock = threading.Lock()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, text: str) -> bool:
        with self._lock:
            pkt = build_text_packet(text, self.stream, self._frame)
            self._frame += 1
        try:
            self._sock.sendto(pkt, self.addr)
            return True
        except OSError:
            return False

    def send_all(self, commands: Iterable[str]) -> bool:
        ok = True
        for c in commands:
            ok = self.send(c) and ok
        return ok

    def close(self) -> None:
        self._sock.close()


# ------------------------------------------------------------------ command builders
def _slot(s: str) -> str:
    if not isinstance(s, str) or not _SLOT_RE.match(s):
        raise VbanError(f"invalid Matrix slot {s!r}")
    return s


def _ch(c: int) -> int:
    if isinstance(c, bool) or not isinstance(c, int) or not 1 <= c <= 64:
        raise VbanError(f"invalid channel {c!r}")
    return c


def point(in_slot: str, in_ch: int, out_slot: str, out_ch: int) -> str:
    """``Point(VAIO1.IN[1],WIN2.OUT[1])`` - one crosspoint of the Matrix grid."""
    return f"Point({_slot(in_slot)}.IN[{_ch(in_ch)}],{_slot(out_slot)}.OUT[{_ch(out_ch)}])"


def point_gain_commands(pt: str, db: float, muted: bool) -> list[str]:
    if muted:
        return [f"{pt}.Mute = 1;"]
    db = max(-60.0, min(12.0, float(db)))
    return [f"{pt}.Mute = 0;", f"{pt}.dBGain = {db:.1f};"]


def slot_delay_command(slot: str, ms: float) -> str:
    s = _slot(slot)
    ms = max(0.0, min(250.0, round(float(ms) * 2.0) / 2.0))
    if ms <= 0.05:
        return f"Slot({s}.OUT).Delay.Enable = 0; Slot({s}.OUT).Delay.ms = 0.00;"
    return f"Slot({s}.OUT).Delay.Enable = 1; Slot({s}.OUT).Delay.ms = {ms:.2f};"


def _quoted_path(path: str) -> str:
    p = str(path)
    if any(ch in p for ch in '";\r\n\x00'):
        raise VbanError("path contains characters that would break the Matrix script")
    return f'"{p}"'


def load_profile_command(path: str) -> str:
    return f"Command.Load = {_quoted_path(path)};"


def save_profile_command(path: str) -> str:
    return f"Command.Save = {_quoted_path(path)};"


# ------------------------------------------------------------------ process probe
class MatrixProbe:
    """Cached ``tasklist`` probe: is the Matrix process running?"""

    def __init__(self, process_name: str = "VBAudioMatrix_x64.exe", ttl: float = 3.0) -> None:
        self.process_name = process_name
        self.ttl = ttl
        self._at = 0.0
        self._ok = False

    def __call__(self) -> bool:
        now = time.time()
        if now - self._at < self.ttl:
            return self._ok
        self._at = now
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {self.process_name}", "/NH"],
                capture_output=True, text=True, timeout=3, creationflags=CREATE_NO_WINDOW,
            ).stdout
            self._ok = self.process_name.lower() in out.lower()
        except Exception:
            self._ok = False
        return self._ok
