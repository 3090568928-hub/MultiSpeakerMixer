# -*- coding: utf-8 -*-
"""Hardware volume curve calibration: percent <-> endpoint dB lookup tables (LUT).

Many USB / Wi-Fi smart speakers expose a hardware volume control to Windows whose *scalar*
curve does not match what the speaker's own app shows. Measuring a handful of points
("speaker app says 40 %" -> "Windows endpoint reports -32 dB") and interpolating between them
lets every speaker follow the same perceived percent scale.

CLI (interactive capture against a real endpoint)::

    python -m app.lut_calibrator list
    python -m app.lut_calibrator capture --device left
    python -m app.lut_calibrator show --device left
"""
from __future__ import annotations

import argparse
import bisect
import json
import sys
from dataclasses import dataclass, field
from typing import Iterable, Sequence

PCT_MIN, PCT_MAX = 0.0, 100.0
DB_MIN, DB_MAX = -120.0, 24.0
DEFAULT_TARGETS: tuple[float, ...] = (0, 5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100)


class LUTError(ValueError):
    """Invalid lookup table (out of range, unsorted or non-monotonic)."""


def _num(v, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise LUTError(f"{what} must be a number, got {v!r}")
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        raise LUTError(f"{what} must be finite")
    return f


@dataclass(frozen=True)
class VolumeLUT:
    """Piecewise-linear, monotonic percent -> dB curve with exact inverse."""

    points: tuple[tuple[float, float], ...]

    @classmethod
    def from_pairs(cls, pairs: Iterable[Sequence[float]]) -> "VolumeLUT":
        pts: list[tuple[float, float]] = []
        for i, pair in enumerate(pairs):
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise LUTError(f"point {i} must be a [percent, dB] pair")
            pct = _num(pair[0], f"point {i} percent")
            db = _num(pair[1], f"point {i} dB")
            if not PCT_MIN <= pct <= PCT_MAX:
                raise LUTError(f"point {i} percent {pct} outside 0..100")
            if not DB_MIN <= db <= DB_MAX:
                raise LUTError(f"point {i} dB {db} outside {DB_MIN}..{DB_MAX}")
            pts.append((pct, db))
        if len(pts) < 2:
            raise LUTError("a LUT needs at least 2 points")
        for i in range(1, len(pts)):
            if pts[i][0] <= pts[i - 1][0]:
                raise LUTError(f"percent must be strictly increasing (point {i})")
            if pts[i][1] < pts[i - 1][1]:
                raise LUTError(f"dB must be non-decreasing (point {i})")
        if pts[-1][1] <= pts[0][1]:
            raise LUTError("dB range must not be flat")
        return cls(tuple(pts))

    # -- forward ---------------------------------------------------------
    def pct_to_db(self, pct: float) -> float:
        p = max(PCT_MIN, min(PCT_MAX, float(pct)))
        pts = self.points
        if p <= pts[0][0]:
            return pts[0][1]
        if p >= pts[-1][0]:
            return pts[-1][1]
        xs = [x for x, _ in pts]
        i = bisect.bisect_right(xs, p) - 1
        (p0, d0), (p1, d1) = pts[i], pts[i + 1]
        t = (p - p0) / (p1 - p0)
        return round(d0 + (d1 - d0) * t, 2)

    # -- inverse ---------------------------------------------------------
    def db_to_pct(self, db: float) -> float:
        d = float(db)
        pts = self.points
        if d <= pts[0][1]:
            return pts[0][0]
        if d >= pts[-1][1]:
            return pts[-1][0]
        for i in range(len(pts) - 1):
            (p0, d0), (p1, d1) = pts[i], pts[i + 1]
            if d0 <= d <= d1:
                if d1 == d0:
                    return p0
                t = (d - d0) / (d1 - d0)
                return round(p0 + (p1 - p0) * t, 1)
        return pts[-1][0]  # pragma: no cover - unreachable for validated tables

    def to_pairs(self) -> list[list[float]]:
        return [[p, d] for p, d in self.points]


def isotonic_fit(values: Sequence[float]) -> list[float]:
    """Pool-adjacent-violators: the closest non-decreasing sequence (least squares)."""
    blocks: list[list[float]] = []  # [sum, count]
    for v in values:
        blocks.append([float(v), 1.0])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out: list[float] = []
    for s, c in blocks:
        out.extend([round(s / c, 2)] * int(c))
    return out


def build_lut_from_measurements(measurements: Iterable[Sequence[float]]) -> VolumeLUT:
    """Turn raw (percent, dB) captures into a valid LUT.

    Duplicate percents are averaged, points are sorted, and measurement noise that breaks
    monotonicity is smoothed with an isotonic fit instead of being rejected.
    """
    acc: dict[float, list[float]] = {}
    for i, m in enumerate(measurements):
        if not isinstance(m, (list, tuple)) or len(m) != 2:
            raise LUTError(f"measurement {i} must be a [percent, dB] pair")
        pct = _num(m[0], f"measurement {i} percent")
        db = _num(m[1], f"measurement {i} dB")
        acc.setdefault(round(pct, 3), []).append(db)
    if len(acc) < 2:
        raise LUTError("need at least 2 distinct percent captures")
    xs = sorted(acc)
    ys = isotonic_fit([sum(acc[x]) / len(acc[x]) for x in xs])
    return VolumeLUT.from_pairs(list(zip(xs, ys)))


@dataclass
class CalibrationSession:
    """Step-by-step capture state used by the CLI and the web wizard."""

    device_id: str
    targets: tuple[float, ...] = DEFAULT_TARGETS
    captures: dict[float, float] = field(default_factory=dict)

    def capture(self, pct: float, db: float) -> None:
        pct = _num(pct, "percent")
        db = _num(db, "dB")
        if not PCT_MIN <= pct <= PCT_MAX:
            raise LUTError("percent outside 0..100")
        self.captures[pct] = db

    def next_target(self) -> float | None:
        for t in self.targets:
            if float(t) not in self.captures:
                return float(t)
        return None

    @property
    def progress(self) -> tuple[int, int]:
        done = sum(1 for t in self.targets if float(t) in self.captures)
        return done, len(self.targets)

    def to_lut(self) -> VolumeLUT:
        return build_lut_from_measurements(sorted(self.captures.items()))


# ---------------------------------------------------------------- CLI
def _cli(argv: list[str] | None = None) -> int:
    from app import audio_endpoints, config

    ap = argparse.ArgumentParser(prog="python -m app.lut_calibrator", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list active render endpoints and which configured device they match")
    p_show = sub.add_parser("show", help="print the LUT of a configured device")
    p_show.add_argument("--device", required=True)
    p_cap = sub.add_parser("capture", help="interactive capture: set the speaker in its own app, press Enter")
    p_cap.add_argument("--device", required=True)
    p_cap.add_argument("--targets", default=",".join(str(int(t)) for t in DEFAULT_TARGETS))
    p_cap.add_argument("--write", action="store_true", help="write the LUT into config/devices.json")
    args = ap.parse_args(argv)

    cfg = config.load_config()
    if args.cmd == "list":
        eps = audio_endpoints.list_active_render_endpoints(max_age=0)
        matched = audio_endpoints.match_devices(cfg.devices, eps)
        for ep_id, name in eps:
            owner = next((d for d, m in matched.items() if m and m[0] == ep_id), "-")
            print(f"{owner:>12} | {name}")
        return 0

    dev = cfg.device(args.device)
    if dev is None:
        print(f"unknown device id: {args.device}", file=sys.stderr)
        return 2
    if args.cmd == "show":
        if dev.volume_lut is None:
            print("(no LUT: Windows scalar volume is used)")
        else:
            for p, d in dev.volume_lut.points:
                print(f"{p:6.1f} %  ->  {d:7.2f} dB")
        return 0

    backend = audio_endpoints.CoreAudioBackend()
    ep = audio_endpoints.match_devices([dev], backend.list_endpoints()).get(dev.id)
    if not ep:
        print(f"device '{dev.id}' not connected (match: {dev.match_src})", file=sys.stderr)
        return 1
    targets = tuple(float(x) for x in args.targets.split(",") if x.strip())
    session = CalibrationSession(dev.id, targets)
    print(f"Calibrating '{dev.name}' -> {ep[1]}")
    while (t := session.next_target()) is not None:
        input(f"Set the speaker to {t:g}% in its own app/remote, then press Enter... ")
        db = backend.get_db(ep[0])
        if db is None:
            print("  could not read endpoint level, retry")
            continue
        session.capture(t, db)
        print(f"  captured {t:g}% -> {db:.2f} dB  ({session.progress[0]}/{session.progress[1]})")
    lut = session.to_lut()
    print(json.dumps({"volume_lut": lut.to_pairs()}))
    if args.write:
        config.update_device_fields(dev.id, {"volume_lut": lut.to_pairs()})
        print("written to config/devices.json")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
