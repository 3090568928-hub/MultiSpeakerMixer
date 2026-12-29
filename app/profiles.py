# -*- coding: utf-8 -*-
"""Optional VB-Audio Matrix profile hot-switching driven by ``config/profiles.json``.

A profile is a Matrix XML preset you saved yourself (Matrix menu -> Save Settings) and copied
into ``config/profiles/``. Switching = rename-proof device names -> ``Command.Load`` ->
re-apply master gain/delays -> ``Command.Restart`` (re-clocks every USB endpoint together).
"""
from __future__ import annotations

import pathlib
import re
import time
from typing import Mapping

from app import config as config_mod
from app import vban, volume_sync

_AMDEVICE_NAME_RE = r"(<AMDevice\s+uniq='{slot}\.OUT'[^>]*\bname=\")([^\"]*)(\")"


def xml_escape_attr(value: str) -> str:
    return (value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;"))


def sync_device_names(xml_text: str, slot_names: Mapping[str, str]) -> str:
    """Rewrite ``<AMDevice uniq='WINn.OUT' name="...">`` with the *current* endpoint names.

    Windows sometimes renames endpoints (``2- USB Speaker``) after re-plugging; Matrix binds
    slots by name, so refreshing names before ``Command.Load`` keeps routing stable.
    """
    out = xml_text
    for slot, name in slot_names.items():
        if not name or not re.match(r"^[A-Z]{2,6}[0-9]{1,2}$", slot):
            continue
        safe = xml_escape_attr(name)
        out = re.sub(
            _AMDEVICE_NAME_RE.format(slot=re.escape(slot)),
            lambda m, s=safe: m.group(1) + s + m.group(3),
            out,
        )
    return out


def switch_profile(
    cfg: config_mod.AppConfig,
    profile: config_mod.Profile,
    client: vban.VbanTextClient,
    endpoint_names: Mapping[str, str],
    state_file: pathlib.Path,
    settle_s: float = 0.8,
) -> bool:
    """Load ``profile`` into Matrix and re-apply gains/delays. ``endpoint_names``: device id -> name."""
    if not profile.xml_path.exists():
        return False
    slot_names = {d.matrix_slot: endpoint_names.get(d.id, "") for d in cfg.devices if d.matrix_slot}
    try:
        txt = profile.xml_path.read_text(encoding="utf-8")
        new_txt = sync_device_names(txt, slot_names)
        if new_txt != txt:
            profile.xml_path.write_text(new_txt, encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        pass
    ok = client.send(vban.load_profile_command(str(profile.xml_path)))
    time.sleep(settle_s)
    st = volume_sync.read_state(state_file, cfg.master)
    st.profile = profile.id
    st.solo = "all"
    volume_sync.write_state(state_file, st)
    devices = [d for d in cfg.devices if not profile.devices or d.id in profile.devices]
    ok = client.send_all(volume_sync.plan_full_sync(cfg, st, devices)) and ok
    ok = client.send(vban.RESTART_ENGINE) and ok
    return ok
