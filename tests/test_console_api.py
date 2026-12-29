# -*- coding: utf-8 -*-
"""End-to-end tests of the loopback console API with a fake audio backend (no hardware)."""
import http.client
import json
import pathlib
import secrets
import shutil
import tempfile
import threading
import unittest

import support

from app import config, console_server, paths, security, volume_sync

ENDPOINTS = [
    ("ep-l", "Smart Speaker A (L)"),
    ("ep-r", "Smart Speaker B (R)"),
    ("ep-d", "Speakers (USB Audio Device)"),
]


class ConsoleApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg_dir = pathlib.Path(tempfile.mkdtemp(prefix="msm-api-"))
        shutil.copy(support.EXAMPLE_CONFIG, cls.cfg_dir / paths.EXAMPLE_CONFIG_NAME)
        cfg = config.load_config(config_dir=cls.cfg_dir)
        cls.backend = support.FakeBackend(ENDPOINTS)
        cls.client = support.RecordingClient()
        cls.state_file = cls.cfg_dir / "state.json"
        cls.token = secrets.token_hex(16)
        cls.app = console_server.ConsoleApp(cfg, [], cls.backend, cls.client, lambda: True, cls.state_file,
                                            token=cls.token, config_dir=cls.cfg_dir)
        cls.server = console_server.create_server(cls.app, 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.cfg_dir, ignore_errors=True)

    # ------------------------------------------------------------ helpers
    def req(self, method, path, body=None, headers=None, token=True, host=None, ctype="application/json", clen=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        if token:
            conn.putheader("X-UI-Token", self.token if token is True else token)
        data = b""
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            if ctype:
                conn.putheader("Content-Type", ctype)
        if method == "POST":
            conn.putheader("Content-Length", str(len(data) if clen is None else clen))
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders(data or None)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = raw.decode("utf-8", "replace")
        return resp.status, payload, dict(resp.getheaders())

    # ------------------------------------------------------------ security
    def test_server_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_index_injects_token_and_strict_headers(self):
        status, body, headers = self.req("GET", "/", token=False)
        self.assertEqual(status, 200)
        self.assertIn(self.token, body)
        self.assertNotIn("__UI_TOKEN__", body)
        self.assertIn(f"nonce-{self.app.csp_nonce}", headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_missing_token_is_401(self):
        status, body, _ = self.req("GET", "/api/state", token=False)
        self.assertEqual((status, body["error"]), (401, "missing token"))

    def test_wrong_token_is_401(self):
        status, _, _ = self.req("GET", "/api/state", token="0" * 32)
        self.assertEqual(status, 401)

    def test_query_token_only_accepted_for_beacon(self):
        status, _, _ = self.req("GET", f"/api/state?token={self.token}", token=False)
        self.assertEqual(status, 401)
        status, _, _ = self.req("POST", f"/api/bye?token={self.token}", token=False, body=b"", ctype=None)
        self.assertEqual(status, 200)

    def test_dns_rebinding_host_is_403(self):
        status, body, _ = self.req("GET", "/api/state", host=f"attacker.example:{self.port}")
        self.assertEqual((status, body["error"]), (403, "host not allowed"))
        status, _, _ = self.req("GET", "/", token=False, host="attacker.example")
        self.assertEqual(status, 403)

    def test_cross_origin_post_is_403(self):
        status, body, _ = self.req("POST", "/api/master", {"pct": 10}, headers={"Origin": "https://evil.example"})
        self.assertEqual((status, body["error"]), (403, "cross-origin request blocked"))

    def test_cross_site_fetch_metadata_is_403(self):
        status, _, _ = self.req("POST", "/api/master", {"pct": 10}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        status, _, _ = self.req("GET", "/api/state", headers={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(status, 403)

    def test_same_origin_browser_request_allowed(self):
        status, body, _ = self.req("GET", "/api/state", headers={
            "Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200)
        self.assertEqual([s["id"] for s in body["strips"]], ["pair", "desk"])

    def test_form_style_post_is_415(self):
        status, _, _ = self.req("POST", "/api/master", b"pct=10", ctype="application/x-www-form-urlencoded")
        self.assertEqual(status, 415)
        status, _, _ = self.req("POST", "/api/master", b'{"pct":10}', ctype="text/plain")
        self.assertEqual(status, 415)

    def test_oversized_body_is_413(self):
        status, _, _ = self.req("POST", "/api/master", b"{}", clen=security.MAX_BODY_BYTES + 1)
        self.assertEqual(status, 413)

    def test_bad_json_and_unknown_routes(self):
        self.assertEqual(self.req("POST", "/api/master", b"{nope")[0], 400)
        self.assertEqual(self.req("POST", "/api/master", b"[1,2]")[0], 400)
        self.assertEqual(self.req("POST", "/api/nope", {})[0], 404)
        self.assertEqual(self.req("PUT", "/api/master", {})[0], 405)

    def test_pure_gate_function(self):
        h = {"Host": "127.0.0.1:9", "X-UI-Token": "t" * 32}
        self.assertIsNone(security.check_request("GET", "/api/state", h, "t" * 32, 9))
        self.assertEqual(security.check_request("GET", "/api/state", {"host": "LOCALHOST:9"}, "x", 9).status, 401)
        self.assertFalse(security.tokens_equal("", ""))
        self.assertTrue(security.tokens_equal("abc", "abc"))

    # ------------------------------------------------------------ behaviour
    def test_master_fader_updates_state_and_matrix(self):
        self.client.sent.clear()
        status, body, _ = self.req("POST", "/api/master", {"pct": 50})
        self.assertEqual(status, 200)
        self.assertEqual(body["master"]["db"], -30.0)
        self.assertIn("Point(VAIO1.IN[1],WIN1.OUT[1]).dBGain = -30.0;", self.client.sent)
        self.assertEqual(volume_sync.read_state(self.state_file, self.app.cfg.master).master_db, -30.0)
        self.assertEqual(self.req("POST", "/api/master", {"pct": "loud"})[0], 400)
        self.assertEqual(self.req("POST", "/api/master", {"pct": 101})[0], 400)

    def test_linked_strip_drives_both_speakers_through_lut(self):
        status, body, _ = self.req("POST", "/api/strip/volume", {"strip": "pair", "pct": 40})
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.db["ep-l"], -32.0)
        self.assertEqual(self.backend.db["ep-r"], -32.0)
        self.assertEqual(body["info"]["pct"], 40.0)
        self.req("POST", "/api/strip/volume", {"strip": "desk", "pct": 25})
        self.assertEqual(self.backend.scalar["ep-d"], 0.25)
        self.assertEqual(self.req("POST", "/api/strip/volume", {"strip": "ghost", "pct": 1})[0], 404)

    def test_solo_and_delay_endpoints(self):
        self.client.sent.clear()
        self.assertEqual(self.req("POST", "/api/solo", {"strip": "desk"})[0], 200)
        self.assertIn("Point(VAIO1.IN[1],WIN1.OUT[1]).Mute = 1;", self.client.sent)
        self.assertEqual(self.req("POST", "/api/solo", {"strip": "nope"})[0], 404)
        self.req("POST", "/api/solo", {"strip": "all"})
        status, body, _ = self.req("POST", "/api/delay", {"delays": {"desk": 33.3}})
        self.assertEqual((status, body["delays"]["desk"]), (200, 33.5))
        self.assertEqual(self.req("POST", "/api/delay", {"delays": {"ghost": 1}})[0], 404)

    def test_calibration_capture_probe_and_save(self):
        self.backend.db["ep-d"] = -41.25
        status, body, _ = self.req("POST", "/api/calibration/capture", {"device": "desk"})
        self.assertEqual((status, body["db"]), (200, -41.25))
        self.assertEqual(self.req("POST", "/api/calibration/probe", {"device": "desk", "db": -20})[0], 200)
        self.assertEqual(self.backend.db["ep-d"], -20)
        bad = self.req("POST", "/api/calibration/save", {"device": "desk", "lut": [[0, 0], [100, -60]]})
        self.assertEqual(bad[0], 400)
        good = self.req("POST", "/api/calibration/save", {"device": "desk", "lut": [[0, -60], [50, -20], [100, 0]]})
        self.assertEqual(good[0], 200)
        saved = json.loads((self.cfg_dir / paths.USER_CONFIG_NAME).read_text(encoding="utf-8"))
        self.assertEqual(next(d for d in saved["devices"] if d["id"] == "desk")["volume_lut"], [[0, -60], [50, -20], [100, 0]])
        self.assertIsNotNone(self.app.cfg.device("desk").volume_lut)
        self.assertEqual(self.req("POST", "/api/calibration/save", {"device": "desk", "lut": None})[0], 200)
        self.assertIsNone(self.app.cfg.device("desk").volume_lut)

    def test_config_save_validates_before_writing(self):
        status, body, _ = self.req("POST", "/api/config/save", {"config": {"devices": [{"id": "BAD!", "match": "x"}]}})
        self.assertEqual(status, 400)
        self.assertIn("$.devices[0].id", body["error"])

    def test_scan_reports_matches(self):
        status, body, _ = self.req("GET", "/api/scan")
        self.assertEqual(status, 200)
        owners = {e["name"]: e["device"] for e in body["endpoints"]}
        self.assertEqual(owners["Speakers (USB Audio Device)"], "desk")


if __name__ == "__main__":
    unittest.main()
