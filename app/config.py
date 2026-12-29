# -*- coding: utf-8 -*-
"""Configuration loading and strict validation for devices and (optional) Matrix profiles.

Lookup order for the device config:
    1. explicit path argument
    2. ``config/devices.json``          (user file, git-ignored, written by the web wizard)
    3. ``config/devices.example.json``  (shipped example)
"""
from __future__ import annotations

import copy
import json
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any

from app import paths
from app.lut_calibrator import LUTError, VolumeLUT

SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SLOT_RE = re.compile(r"^[A-Z]{2,6}[0-9]{1,2}$")
STREAM_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
PROCESS_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}\.exe$")
MAX_REGEX_LEN = 200
MAX_DEVICES = 32
MAX_CHANNEL = 64
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
POINT_DB_MIN, POINT_DB_MAX = -60.0, 12.0


class ConfigError(ValueError):
    """Configuration file is malformed. Message starts with the JSON path of the problem."""


@dataclass(frozen=True)
class MatrixConfig:
    enabled: bool = True
    vban_host: str = "127.0.0.1"
    vban_port: int = 6980
    vban_stream: str = "Command1"
    virtual_input: str = "VAIO1"
    virtual_input_match: str = "VBMatrix In"
    process_name: str = "VBAudioMatrix_x64.exe"


@dataclass(frozen=True)
class MasterConfig:
    min_db: float = -60.0
    step_db: float = 0.6
    default_db: float = -12.0


@dataclass(frozen=True)
class OsdConfig:
    enabled: bool = True
    hide_after_s: float = 1.45
    y_ratio: float = 0.885


@dataclass(frozen=True)
class ConsoleConfig:
    lock_port: int = 59879
    window_width: int = 540
    window_height: int = 780


@dataclass(frozen=True)
class DeviceConfig:
    id: str
    name: str
    match_src: str
    match: re.Pattern
    matrix_slot: str | None
    routes: tuple[tuple[int, int], ...]
    volume_lut: VolumeLUT | None
    gain_offset_db: float
    delay_ms: float
    group: str | None

    @property
    def strip_id(self) -> str:
        return self.group or self.id


@dataclass(frozen=True)
class Strip:
    """One fader in the console: a single device or a linked group (e.g. a L/R pair)."""

    id: str
    label: str
    devices: tuple[DeviceConfig, ...]


@dataclass
class AppConfig:
    matrix: MatrixConfig
    master: MasterConfig
    osd: OsdConfig
    console: ConsoleConfig
    devices: list[DeviceConfig]
    raw: dict[str, Any] = field(default_factory=dict)
    source: pathlib.Path | None = None

    def device(self, device_id: str) -> DeviceConfig | None:
        return next((d for d in self.devices if d.id == device_id), None)

    def strips(self) -> list[Strip]:
        order: list[str] = []
        members: dict[str, list[DeviceConfig]] = {}
        for d in self.devices:
            sid = d.strip_id
            if sid not in members:
                order.append(sid)
                members[sid] = []
            members[sid].append(d)
        labels = self.raw.get("groups", {}) if isinstance(self.raw.get("groups"), dict) else {}
        out = []
        for sid in order:
            devs = tuple(members[sid])
            label = labels.get(sid) if isinstance(labels.get(sid), str) else None
            if not label:
                label = devs[0].name if len(devs) == 1 else " + ".join(d.name for d in devs)
            out.append(Strip(sid, label, devs))
        return out

    def strip(self, strip_id: str) -> Strip | None:
        return next((s for s in self.strips() if s.id == strip_id), None)


# ------------------------------------------------------------------ helpers
def _expect(cond: bool, where: str, msg: str) -> None:
    if not cond:
        raise ConfigError(f"{where}: {msg}")


def _get_num(obj: dict, key: str, default: float, where: str, lo: float, hi: float) -> float:
    v = obj.get(key, default)
    _expect(isinstance(v, (int, float)) and not isinstance(v, bool), f"{where}.{key}", "must be a number")
    v = float(v)
    _expect(lo <= v <= hi, f"{where}.{key}", f"must be within {lo}..{hi}")
    return v


def _get_int(obj: dict, key: str, default: int, where: str, lo: int, hi: int) -> int:
    v = obj.get(key, default)
    _expect(isinstance(v, int) and not isinstance(v, bool), f"{where}.{key}", "must be an integer")
    _expect(lo <= v <= hi, f"{where}.{key}", f"must be within {lo}..{hi}")
    return v


def _get_str(obj: dict, key: str, default: str, where: str, pattern: re.Pattern | None = None) -> str:
    v = obj.get(key, default)
    _expect(isinstance(v, str), f"{where}.{key}", "must be a string")
    if pattern is not None:
        _expect(bool(pattern.match(v)), f"{where}.{key}", f"invalid value {v!r}")
    return v


def _get_bool(obj: dict, key: str, default: bool, where: str) -> bool:
    v = obj.get(key, default)
    _expect(isinstance(v, bool), f"{where}.{key}", "must be true/false")
    return v


def compile_match(src: str, where: str) -> re.Pattern:
    _expect(isinstance(src, str) and src.strip() != "", where, "must be a non-empty regex string")
    _expect(len(src) <= MAX_REGEX_LEN, where, f"regex longer than {MAX_REGEX_LEN} chars")
    try:
        return re.compile(src, re.IGNORECASE)
    except re.error as exc:
        raise ConfigError(f"{where}: invalid regex ({exc})") from None


# ------------------------------------------------------------------ parsing
def parse_config(data: Any, source: pathlib.Path | None = None) -> AppConfig:
    _expect(isinstance(data, dict), "$", "top level must be an object")
    ver = data.get("schema_version", SCHEMA_VERSION)
    _expect(ver == SCHEMA_VERSION, "$.schema_version", f"unsupported version {ver!r}")

    m = data.get("matrix", {})
    _expect(isinstance(m, dict), "$.matrix", "must be an object")
    host = _get_str(m, "vban_host", "127.0.0.1", "$.matrix")
    _expect(host in LOOPBACK_HOSTS, "$.matrix.vban_host", "VBAN text commands are unauthenticated: loopback only")
    matrix = MatrixConfig(
        enabled=_get_bool(m, "enabled", True, "$.matrix"),
        vban_host=host,
        vban_port=_get_int(m, "vban_port", 6980, "$.matrix", 1, 65535),
        vban_stream=_get_str(m, "vban_stream", "Command1", "$.matrix", STREAM_RE),
        virtual_input=_get_str(m, "virtual_input", "VAIO1", "$.matrix", SLOT_RE),
        virtual_input_match=_get_str(m, "virtual_input_match", "VBMatrix In", "$.matrix"),
        process_name=_get_str(m, "process_name", "VBAudioMatrix_x64.exe", "$.matrix", PROCESS_RE),
    )
    compile_match(matrix.virtual_input_match, "$.matrix.virtual_input_match")

    ms = data.get("master", {})
    _expect(isinstance(ms, dict), "$.master", "must be an object")
    min_db = _get_num(ms, "min_db", -60.0, "$.master", -96.0, -10.0)
    master = MasterConfig(
        min_db=min_db,
        step_db=_get_num(ms, "step_db", 0.6, "$.master", 0.1, 6.0),
        default_db=_get_num(ms, "default_db", -12.0, "$.master", min_db, 0.0),
    )

    o = data.get("osd", {})
    _expect(isinstance(o, dict), "$.osd", "must be an object")
    osd = OsdConfig(
        enabled=_get_bool(o, "enabled", True, "$.osd"),
        hide_after_s=_get_num(o, "hide_after_s", 1.45, "$.osd", 0.3, 10.0),
        y_ratio=_get_num(o, "y_ratio", 0.885, "$.osd", 0.05, 0.95),
    )

    c = data.get("console", {})
    _expect(isinstance(c, dict), "$.console", "must be an object")
    console = ConsoleConfig(
        lock_port=_get_int(c, "lock_port", 59879, "$.console", 1024, 65535),
        window_width=_get_int(c, "window_width", 540, "$.console", 360, 1600),
        window_height=_get_int(c, "window_height", 780, "$.console", 480, 1600),
    )

    devs_raw = data.get("devices")
    _expect(isinstance(devs_raw, list) and devs_raw, "$.devices", "must be a non-empty array")
    _expect(len(devs_raw) <= MAX_DEVICES, "$.devices", f"at most {MAX_DEVICES} devices")
    devices: list[DeviceConfig] = []
    seen_ids: set[str] = set()
    seen_slots: set[str] = set()
    for i, d in enumerate(devs_raw):
        w = f"$.devices[{i}]"
        _expect(isinstance(d, dict), w, "must be an object")
        dev_id = _get_str(d, "id", "", w, ID_RE)
        _expect(dev_id not in seen_ids, f"{w}.id", f"duplicate id {dev_id!r}")
        seen_ids.add(dev_id)
        name = _get_str(d, "name", dev_id, w)
        _expect(0 < len(name) <= 64, f"{w}.name", "must be 1..64 chars")
        match_src = d.get("match")
        pattern = compile_match(match_src, f"{w}.match")

        slot = d.get("matrix_slot")
        if slot is not None:
            _expect(isinstance(slot, str) and bool(SLOT_RE.match(slot)), f"{w}.matrix_slot", f"invalid slot {slot!r}")
            _expect(slot != matrix.virtual_input, f"{w}.matrix_slot", "cannot route into the virtual input itself")
            _expect(slot not in seen_slots, f"{w}.matrix_slot", f"slot {slot} already used by another device")
            seen_slots.add(slot)

        routes_raw = d.get("routes", [[1, 1], [2, 2]])
        _expect(isinstance(routes_raw, list) and routes_raw, f"{w}.routes", "must be a non-empty array")
        routes: list[tuple[int, int]] = []
        for j, r in enumerate(routes_raw):
            rw = f"{w}.routes[{j}]"
            _expect(isinstance(r, list) and len(r) == 2, rw, "must be [input_channel, output_channel]")
            for ch in r:
                _expect(isinstance(ch, int) and not isinstance(ch, bool) and 1 <= ch <= MAX_CHANNEL, rw,
                        f"channels must be integers 1..{MAX_CHANNEL}")
            _expect((r[0], r[1]) not in routes, rw, "duplicate route")
            routes.append((r[0], r[1]))

        lut = None
        if d.get("volume_lut") is not None:
            try:
                lut = VolumeLUT.from_pairs(d["volume_lut"])
            except LUTError as exc:
                raise ConfigError(f"{w}.volume_lut: {exc}") from None

        group = d.get("group")
        if group is not None:
            _expect(isinstance(group, str) and bool(ID_RE.match(group)), f"{w}.group", "invalid group id")

        devices.append(DeviceConfig(
            id=dev_id,
            name=name,
            match_src=match_src,
            match=pattern,
            matrix_slot=slot,
            routes=tuple(routes),
            volume_lut=lut,
            gain_offset_db=_get_num(d, "gain_offset_db", 0.0, w, -30.0, 12.0),
            delay_ms=_get_num(d, "delay_ms", 0.0, w, 0.0, 250.0),
            group=group,
        ))
    for dv in devices:
        if dv.group is not None:
            _expect(dv.group not in seen_ids, "$.devices", f"group id {dv.group!r} collides with a device id")

    return AppConfig(matrix, master, osd, console, devices, raw=copy.deepcopy(data), source=source)


def default_config_path(config_dir: pathlib.Path | None = None) -> pathlib.Path:
    cdir = config_dir or paths.CONFIG_DIR
    user = cdir / paths.USER_CONFIG_NAME
    return user if user.exists() else cdir / paths.EXAMPLE_CONFIG_NAME


def load_config(path: pathlib.Path | None = None, config_dir: pathlib.Path | None = None) -> AppConfig:
    p = path or default_config_path(config_dir)
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise ConfigError(f"$: config file not found: {p.name}") from None
    except json.JSONDecodeError as exc:
        raise ConfigError(f"$: invalid JSON in {p.name} (line {exc.lineno})") from None
    return parse_config(data, source=p)


def save_user_config(data: dict, config_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Validate then atomically write ``config/devices.json``. Invalid data never hits disk."""
    parse_config(data)
    target = (config_dir or paths.CONFIG_DIR) / paths.USER_CONFIG_NAME
    paths.atomic_write_text(target, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return target


def update_device_fields(device_id: str, fields: dict, config_dir: pathlib.Path | None = None) -> pathlib.Path:
    """Patch whitelisted fields of one device and persist to the user config."""
    allowed = {"volume_lut", "gain_offset_db", "delay_ms", "match", "name"}
    bad = set(fields) - allowed
    if bad:
        raise ConfigError(f"$: fields not editable: {sorted(bad)}")
    cfg = load_config(config_dir=config_dir)
    data = copy.deepcopy(cfg.raw)
    for d in data.get("devices", []):
        if isinstance(d, dict) and d.get("id") == device_id:
            d.update(fields)
            break
    else:
        raise ConfigError(f"$.devices: unknown device id {device_id!r}")
    return save_user_config(data, config_dir=config_dir)


# ------------------------------------------------------------------ profiles
@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    xml_path: pathlib.Path
    devices: tuple[str, ...]  # active device ids; empty tuple = all devices


def parse_profiles(data: Any, known_devices: set[str], profiles_dir: pathlib.Path) -> list[Profile]:
    _expect(isinstance(data, dict), "$", "top level must be an object")
    items = data.get("profiles", [])
    _expect(isinstance(items, list), "$.profiles", "must be an array")
    out: list[Profile] = []
    seen: set[str] = set()
    for i, p in enumerate(items):
        w = f"$.profiles[{i}]"
        _expect(isinstance(p, dict), w, "must be an object")
        pid = _get_str(p, "id", "", w, ID_RE)
        _expect(pid not in seen, f"{w}.id", f"duplicate id {pid!r}")
        seen.add(pid)
        label = _get_str(p, "label", pid, w)
        xml_rel = _get_str(p, "xml", "", w)
        _expect(xml_rel.lower().endswith(".xml"), f"{w}.xml", "must point to a .xml Matrix profile")
        try:
            xml_path = paths.safe_child(profiles_dir, xml_rel)
        except paths.UnsafePathError as exc:
            raise ConfigError(f"{w}.xml: {exc}") from None
        devs = p.get("devices", [])
        _expect(isinstance(devs, list) and all(isinstance(x, str) for x in devs), f"{w}.devices", "must be an array of ids")
        unknown = [x for x in devs if x not in known_devices]
        _expect(not unknown, f"{w}.devices", f"unknown device ids {unknown}")
        out.append(Profile(pid, label, xml_path, tuple(devs)))
    return out


def load_profiles(cfg: AppConfig, config_dir: pathlib.Path | None = None) -> list[Profile]:
    cdir = config_dir or paths.CONFIG_DIR
    p = cdir / paths.USER_PROFILES_NAME
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"$: invalid JSON in {p.name} (line {exc.lineno})") from None
    return parse_profiles(data, {d.id for d in cfg.devices}, cdir / "profiles")
