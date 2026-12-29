# -*- coding: utf-8 -*-
"""Inter-speaker latency alignment (per Matrix output slot delay, 0.5 ms resolution).

Different transports have different latency: a Bluetooth-bridged or Wi-Fi smart speaker can
lag a plain USB DAC by 20-200 ms. Delaying the *faster* outputs makes every speaker hit the
same instant. Only relative delay matters, so :func:`normalize_delays` shifts the table until
the slowest speaker sits at 0 ms (minimum added latency).

CLI::

    python -m app.delay_tuner --show
    python -m app.delay_tuner --set desk=42.5 left=0 right=0 [--normalize] [--save]
"""
from __future__ import annotations

import argparse
import re
import sys
from typing import Iterable, Mapping

MAX_DELAY_MS = 250.0
STEP_MS = 0.5


def quantize(ms: float) -> float:
    """Clamp to 0..MAX_DELAY_MS and snap to the 0.5 ms grid Matrix uses."""
    v = float(ms)
    if v != v:  # NaN
        return 0.0
    return max(0.0, min(MAX_DELAY_MS, round(v / STEP_MS) * STEP_MS))


def normalize_delays(delays: Mapping[str, float]) -> dict[str, float]:
    """Shift all delays so the minimum is 0 ms, preserving relative alignment."""
    if not delays:
        return {}
    floor = min(float(v) for v in delays.values())
    return {k: quantize(float(v) - floor) for k, v in delays.items()}


def plan_delay_commands(devices: Iterable, delays: Mapping[str, float]) -> list[str]:
    from app import vban

    cmds = []
    for dev in devices:
        if not getattr(dev, "matrix_slot", None):
            continue
        cmds.append(vban.slot_delay_command(dev.matrix_slot, quantize(delays.get(dev.id, 0.0))))
    return cmds


_ODELAY_RE = re.compile(r"<AMDevice\b[^>]*\buniq='(?P<slot>[A-Z]{2,6}[0-9]{1,2})\.OUT'[^>]*>", re.IGNORECASE)


def parse_delays_from_xml(xml_text: str) -> dict[str, float]:
    """Read per-slot output delay (``ODelayOn='1' ODelayMs='x'``) from a saved Matrix profile."""
    out: dict[str, float] = {}
    for m in _ODELAY_RE.finditer(xml_text):
        tag = m.group(0)
        on = re.search(r"\bODelayOn='([01])'", tag)
        ms = re.search(r"\bODelayMs='([0-9.]+)'", tag)
        out[m.group("slot").upper()] = quantize(float(ms.group(1))) if (on and on.group(1) == "1" and ms) else 0.0
    return out


def _cli(argv: list[str] | None = None) -> int:
    from app import config, vban

    ap = argparse.ArgumentParser(prog="python -m app.delay_tuner")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--set", nargs="*", default=[], metavar="ID=MS")
    ap.add_argument("--normalize", action="store_true")
    ap.add_argument("--save", action="store_true", help="persist into config/devices.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    cfg = config.load_config()
    delays = {d.id: d.delay_ms for d in cfg.devices}
    for item in args.set:
        dev_id, _, val = item.partition("=")
        if cfg.device(dev_id) is None:
            print(f"unknown device id: {dev_id}", file=sys.stderr)
            return 2
        delays[dev_id] = quantize(float(val))
    if args.normalize:
        delays = normalize_delays(delays)
    for k, v in delays.items():
        print(f"{k:>12}: {v:6.1f} ms")
    if args.show and not args.set:
        return 0
    cmds = plan_delay_commands(cfg.devices, delays)
    if args.dry_run:
        print("\n".join(cmds))
    else:
        vban.VbanTextClient(cfg.matrix.vban_host, cfg.matrix.vban_port, cfg.matrix.vban_stream).send_all(cmds)
    if args.save:
        for k, v in delays.items():
            config.update_device_fields(k, {"delay_ms": v})
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
