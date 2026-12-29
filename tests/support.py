# -*- coding: utf-8 -*-
"""Shared test fixtures: repo import path, fake audio backend, recording VBAN client."""
from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
import tempfile

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# keep every test away from the real per-user data dir
os.environ["MSM_DATA_DIR"] = tempfile.mkdtemp(prefix="msm-test-data-")

EXAMPLE_CONFIG = REPO_ROOT / "config" / "devices.example.json"


def example_data() -> dict:
    return json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))


def minimal_data(**overrides) -> dict:
    d = {
        "schema_version": 1,
        "devices": [
            {"id": "a", "name": "Speaker A", "match": "alpha", "matrix_slot": "WIN1", "routes": [[1, 1], [2, 2]]},
        ],
    }
    d.update(overrides)
    return copy.deepcopy(d)


class FakeBackend:
    """In-memory stand-in for CoreAudioBackend (no hardware, deterministic)."""

    def __init__(self, endpoints):
        self.endpoints = list(endpoints)  # [(id, name)]
        self.db = {ep_id: -30.0 for ep_id, _ in self.endpoints}
        self.scalar = {ep_id: 0.5 for ep_id, _ in self.endpoints}
        self.muted = {ep_id: False for ep_id, _ in self.endpoints}
        self.calls = []

    def list_endpoints(self, max_age: float = 2.0):
        return list(self.endpoints)

    def get_volume(self, ep_id, lut=None):
        if ep_id not in self.db:
            return None
        pct = lut.db_to_pct(self.db[ep_id]) if lut else round(self.scalar[ep_id] * 100, 1)
        return {"pct": pct, "db": self.db[ep_id], "muted": self.muted[ep_id]}

    def set_volume(self, ep_id, pct=None, muted=None, lut=None):
        self.calls.append(("set_volume", ep_id, pct, muted))
        if ep_id not in self.db:
            return False
        if pct is not None:
            if lut:
                self.db[ep_id] = lut.pct_to_db(pct)
            else:
                self.scalar[ep_id] = pct / 100.0
        if muted is not None:
            self.muted[ep_id] = muted
        return True

    def get_db(self, ep_id):
        return self.db.get(ep_id)

    def set_db(self, ep_id, db):
        self.calls.append(("set_db", ep_id, db))
        if ep_id not in self.db:
            return False
        self.db[ep_id] = db
        return True


class RecordingClient:
    """Collects VBAN text commands instead of sending UDP packets."""

    def __init__(self):
        self.sent: list[str] = []

    def send(self, text: str) -> bool:
        self.sent.append(text)
        return True

    def send_all(self, commands) -> bool:
        for c in commands:
            self.send(c)
        return True
