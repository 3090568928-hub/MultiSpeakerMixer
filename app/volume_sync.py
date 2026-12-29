# -*- coding: utf-8 -*-
"""Master gain engine: one shared state file -> every Matrix crosspoint of every active speaker.

State lives in ``%LOCALAPPDATA%\\MultiSpeakerMixer\\state.json``::

    {"master_db": -12.0, "muted": false, "profile": "", "solo": "all"}

Writers: the OSD keyboard daemon (volume keys) and the web console (master fader).
This module turns that state into VBAN commands. Run it as a daemon to re-apply the state
whenever the file or the device config changes, and optionally fire one clean audio-engine
restart after logon so every USB speaker initialises in sync::

    python -m app.volume_sync --watch --boot-restart
    python -m app.volume_sync --once
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
from dataclasses import asdict, dataclass

from app import config as config_mod
from app import delay_tuner, paths, vban

STATE_NAME = "state.json"
SYNC_LOCK_PORT = 59877


@dataclass
class MixerState:
    master_db: float = -12.0
    muted: bool = False
    profile: str = ""
    solo: str = "all"


def state_path() -> pathlib.Path:
    return paths.data_dir() / STATE_NAME


def clamp_master(db: float, master: config_mod.MasterConfig) -> float:
    return round(max(master.min_db, min(0.0, float(db))), 2)


def db_to_pct(db: float, master: config_mod.MasterConfig) -> float:
    return round(max(0.0, min(100.0, (float(db) - master.min_db) / (0.0 - master.min_db) * 100.0)), 1)


def pct_to_db(pct: float, master: config_mod.MasterConfig) -> float:
    p = max(0.0, min(100.0, float(pct)))
    return round(master.min_db + (0.0 - master.min_db) * p / 100.0, 2)


def read_state(path: pathlib.Path, master: config_mod.MasterConfig) -> MixerState:
    st = MixerState(master_db=master.default_db)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return st
    if not isinstance(d, dict):
        return st
    try:
        st.master_db = clamp_master(float(d.get("master_db", master.default_db)), master)
    except (TypeError, ValueError):
        pass
    st.muted = bool(d.get("muted", False))
    st.profile = d.get("profile") if isinstance(d.get("profile"), str) else ""
    st.solo = d.get("solo") if isinstance(d.get("solo"), str) else "all"
    return st


def write_state(path: pathlib.Path, st: MixerState) -> None:
    paths.atomic_write_text(path, json.dumps(asdict(st)))


def active_devices(cfg: config_mod.AppConfig, profiles: list[config_mod.Profile], profile_id: str):
    prof = next((p for p in profiles if p.id == profile_id), None)
    if prof is None or not prof.devices:
        return list(cfg.devices)
    return [d for d in cfg.devices if d.id in prof.devices]


def plan_gain_commands(cfg: config_mod.AppConfig, st: MixerState, devices) -> list[str]:
    """Commands that push master gain (+ per-device offset, solo, mute) to all crosspoints."""
    cmds: list[str] = []
    for dev in devices:
        if not dev.matrix_slot:
            continue
        soloed_out = st.solo not in ("", "all") and dev.strip_id != st.solo
        muted = st.muted or soloed_out
        db = st.master_db + dev.gain_offset_db
        for in_ch, out_ch in dev.routes:
            pt = vban.point(cfg.matrix.virtual_input, in_ch, dev.matrix_slot, out_ch)
            cmds.extend(vban.point_gain_commands(pt, db, muted))
    return cmds


def plan_full_sync(cfg: config_mod.AppConfig, st: MixerState, devices) -> list[str]:
    """Gains + per-device delays: everything needed to bring Matrix in line with config/state."""
    delays = {d.id: d.delay_ms for d in devices}
    return plan_gain_commands(cfg, st, devices) + delay_tuner.plan_delay_commands(devices, delays)


def nudge_master(st: MixerState, master: config_mod.MasterConfig, direction: int) -> MixerState:
    """Volume key semantics: +1 up, -1 down (both unmute), 0 toggles mute."""
    if direction == 0:
        st.muted = not st.muted
    else:
        st.muted = False
        st.master_db = clamp_master(st.master_db + master.step_db * (1 if direction > 0 else -1), master)
    return st


# ------------------------------------------------------------------ daemon
def _boot_restart(client: vban.VbanTextClient, probe: vban.MatrixProbe, log) -> None:
    deadline = time.time() + 90.0
    while time.time() < deadline:
        if probe():
            break
        time.sleep(1.5)
    else:
        log("BOOT_RESTART skipped: Matrix not detected within 90s")
        return
    time.sleep(5.0)  # let USB endpoints settle before restarting the audio engine
    log(f"BOOT_RESTART Command.Restart ok={client.send(vban.RESTART_ENGINE)}")
    time.sleep(2.5)


def _mtime(p: pathlib.Path | None) -> int:
    try:
        return p.stat().st_mtime_ns if p else -1
    except OSError:
        return -1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.volume_sync")
    ap.add_argument("--once", action="store_true", help="apply state once and exit")
    ap.add_argument("--watch", action="store_true", help="keep running and re-apply on changes")
    ap.add_argument("--boot-restart", action="store_true", help="restart Matrix audio engine once after logon")
    ap.add_argument("--dry-run", action="store_true", help="print commands instead of sending them")
    args = ap.parse_args(argv)

    log = paths.RotatingLog(paths.data_dir() / "volume-sync.log")
    cfg = config_mod.load_config()
    if not cfg.matrix.enabled:
        print("matrix.enabled is false: nothing to sync")
        return 0
    sp = state_path()

    def plan() -> list[str]:
        c = config_mod.load_config()
        profiles = config_mod.load_profiles(c)
        st = read_state(sp, c.master)
        return plan_full_sync(c, st, active_devices(c, profiles, st.profile))

    if args.dry_run:
        print("\n".join(plan()))
        return 0

    client = vban.VbanTextClient(cfg.matrix.vban_host, cfg.matrix.vban_port, cfg.matrix.vban_stream)
    probe = vban.MatrixProbe(cfg.matrix.process_name)
    if not args.watch:
        ok = client.send_all(plan())
        log(f"ONCE ok={ok}")
        return 0 if ok else 1

    lock = paths.SingleInstance(SYNC_LOCK_PORT)
    if not lock.acquire():
        return 0
    log(f"start watch boot_restart={args.boot_restart}")
    if args.boot_restart:
        _boot_restart(client, probe, log)
    last = None
    while True:
        try:
            key = (_mtime(sp), _mtime(config_mod.default_config_path()), probe())
            if key != last:
                last = key
                if key[2]:
                    log(f"SYNC ok={client.send_all(plan())}")
        except config_mod.ConfigError as exc:
            log(f"CONFIG_ERROR {exc}")
        time.sleep(0.25)


if __name__ == "__main__":
    sys.exit(main())
