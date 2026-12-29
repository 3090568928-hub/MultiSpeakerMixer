# -*- coding: utf-8 -*-
"""MultiSpeakerMixer web console: loopback-only JSON API + single-window Chromium app launcher.

* binds ``127.0.0.1`` on a random free port, never ``0.0.0.0``
* Host allow-list + Origin/Sec-Fetch-Site checks + per-launch random ``X-UI-Token``
* JSON-only POST bodies (64 KB cap), strict CSP with a per-launch script nonce
* opens a normal (never always-on-top) Edge/Chrome ``--app`` window with its own profile
* a second launch focuses the existing window instead of opening another one
* closing the window restores "all speakers on" and stops the backend within seconds
"""
from __future__ import annotations

import argparse
import ctypes
import json
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from app import __version__, audio_endpoints, delay_tuner, paths, profiles as profiles_mod, security, vban, volume_sync
from app import config as config_mod
from app.lut_calibrator import LUTError, VolumeLUT

WINDOW_TITLE = "MultiSpeakerMixer Console"
UI_HTML = paths.UI_DIR / "index.html"
CREATE_NO_WINDOW = 0x08000000


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class ConsoleApp:
    """All console behaviour, independent of HTTP. Hardware access goes through injected parts."""

    def __init__(self, cfg, profiles, backend, client, probe, state_file, token: str | None = None, config_dir=None) -> None:
        self.cfg = cfg
        self.profiles = profiles
        self.backend = backend
        self.client = client
        self.probe = probe
        self.state_file = state_file
        self.config_dir = config_dir
        self.token = token or secrets.token_hex(16)
        self.csp_nonce = secrets.token_urlsafe(16)
        self.lock = threading.RLock()
        self.delays = {d.id: d.delay_ms for d in cfg.devices}
        self.last_seen = time.time()
        self.bye_at: float | None = None

    # ------------------------------------------------------------ helpers
    def _state(self) -> volume_sync.MixerState:
        return volume_sync.read_state(self.state_file, self.cfg.master)

    def _active(self, st: volume_sync.MixerState):
        return volume_sync.active_devices(self.cfg, self.profiles, st.profile)

    def resolve(self) -> dict:
        return audio_endpoints.match_devices(self.cfg.devices, self.backend.list_endpoints())

    def _device_or_404(self, device_id):
        dev = self.cfg.device(str(device_id))
        if dev is None:
            raise ApiError(404, "unknown device")
        return dev

    def _endpoint_or_409(self, dev):
        ep = self.resolve().get(dev.id)
        if not ep:
            raise ApiError(409, f"device '{dev.id}' is not connected")
        return ep

    def _push_gains(self, st) -> bool:
        if not self.cfg.matrix.enabled:
            return True
        return self.client.send_all(volume_sync.plan_gain_commands(self.cfg, st, self._active(st)))

    # ------------------------------------------------------------ queries
    def snapshot(self) -> dict:
        st = self._state()
        resolved = self.resolve()
        active_ids = {d.id for d in self._active(st)}
        strips = []
        for s in self.cfg.strips():
            devs = []
            for d in s.devices:
                ep = resolved.get(d.id)
                vol = self.backend.get_volume(ep[0], d.volume_lut) if ep else None
                devs.append({
                    "id": d.id,
                    "name": d.name,
                    "endpoint": ep[1] if ep else "",
                    "online": bool(ep and vol is not None),
                    "active": d.id in active_ids,
                    "slot": d.matrix_slot or "",
                    "lut": d.volume_lut is not None,
                    "delay_ms": self.delays.get(d.id, 0.0),
                    "volume": vol,
                })
            lead = next((x["volume"] for x in devs if x["volume"]), None)
            strips.append({"id": s.id, "label": s.label, "devices": devs, "volume": lead})
        return {
            "ok": True,
            "version": __version__,
            "matrix_enabled": self.cfg.matrix.enabled,
            "matrix_running": bool(self.probe()) if self.cfg.matrix.enabled else False,
            "master": {"db": st.master_db, "pct": volume_sync.db_to_pct(st.master_db, self.cfg.master), "muted": st.muted},
            "solo": st.solo,
            "profile": st.profile,
            "profiles": [{"id": p.id, "label": p.label, "available": p.xml_path.exists()} for p in self.profiles],
            "strips": strips,
            "config_source": self.cfg.source.name if self.cfg.source else "",
        }

    def scan(self) -> dict:
        eps = self.backend.list_endpoints(max_age=0)
        resolved = audio_endpoints.match_devices(self.cfg.devices, eps)
        owner = {v[0]: k for k, v in resolved.items() if v}
        return {
            "ok": True,
            "endpoints": [{"name": n, "device": owner.get(i, "")} for i, n in eps],
            "devices": [{"id": d.id, "name": d.name, "match": d.match_src, "connected": bool(resolved.get(d.id)),
                         "lut": d.volume_lut.to_pairs() if d.volume_lut else None} for d in self.cfg.devices],
            "config": self.cfg.raw,
        }

    # ------------------------------------------------------------ commands
    def set_strip_volume(self, strip_id, pct=None, muted=None) -> dict:
        strip = self.cfg.strip(str(strip_id))
        if strip is None:
            raise ApiError(404, "unknown strip")
        if pct is not None:
            pct = _num(pct, "pct", 0.0, 100.0)
        if muted is not None and not isinstance(muted, bool):
            raise ApiError(400, "muted must be boolean")
        resolved = self.resolve()
        ok, info = True, None
        for d in strip.devices:
            ep = resolved.get(d.id)
            if not ep:
                continue
            ok = self.backend.set_volume(ep[0], pct=pct, muted=muted, lut=d.volume_lut) and ok
            info = info or self.backend.get_volume(ep[0], d.volume_lut)
        return {"ok": ok, "info": info}

    def set_master(self, pct=None, db=None, muted=None) -> dict:
        with self.lock:
            st = self._state()
            if db is not None:
                st.master_db = volume_sync.clamp_master(_num(db, "db", -96.0, 0.0), self.cfg.master)
            elif pct is not None:
                st.master_db = volume_sync.pct_to_db(_num(pct, "pct", 0.0, 100.0), self.cfg.master)
            if muted is not None:
                if not isinstance(muted, bool):
                    raise ApiError(400, "muted must be boolean")
                st.muted = muted
            volume_sync.write_state(self.state_file, st)
            ok = self._push_gains(st)
        return {"ok": ok, "master": {"db": st.master_db, "pct": volume_sync.db_to_pct(st.master_db, self.cfg.master), "muted": st.muted}}

    def set_solo(self, strip_id) -> dict:
        sid = str(strip_id or "all")
        if sid != "all" and self.cfg.strip(sid) is None:
            raise ApiError(404, "unknown strip")
        with self.lock:
            st = self._state()
            st.solo = sid
            volume_sync.write_state(self.state_file, st)
            ok = self._push_gains(st)
        return {"ok": ok, "solo": sid}

    def _parse_delays(self, raw) -> dict:
        if not isinstance(raw, dict):
            raise ApiError(400, "delays must be an object")
        out = dict(self.delays)
        for k, v in raw.items():
            self._device_or_404(k)
            out[k] = delay_tuner.quantize(_num(v, "delay", -1e6, 1e6))
        return out

    def set_delays(self, raw) -> dict:
        with self.lock:
            self.delays = self._parse_delays(raw)
            ok = self.client.send_all(delay_tuner.plan_delay_commands(self.cfg.devices, self.delays)) if self.cfg.matrix.enabled else True
        return {"ok": ok, "delays": self.delays}

    def save_delays(self, raw) -> dict:
        res = self.set_delays(raw)
        for dev_id, ms in self.delays.items():
            config_mod.update_device_fields(dev_id, {"delay_ms": ms}, config_dir=self.config_dir)
        self.reload()
        return res

    def switch_profile(self, profile_id) -> dict:
        prof = next((p for p in self.profiles if p.id == str(profile_id)), None)
        if prof is None:
            raise ApiError(404, "unknown profile")
        names = {k: v[1] for k, v in self.resolve().items() if v}
        ok = profiles_mod.switch_profile(self.cfg, prof, self.client, names, self.state_file)
        return {"ok": ok}

    def restart_engine(self) -> dict:
        ok = self.client.send(vban.RESTART_ENGINE)
        time.sleep(0.05)
        st = self._state()
        ok = self.client.send_all(volume_sync.plan_full_sync(self.cfg, st, self._active(st))) and ok
        return {"ok": ok}

    def calibration_capture(self, device_id) -> dict:
        dev = self._device_or_404(device_id)
        db = self.backend.get_db(self._endpoint_or_409(dev)[0])
        if db is None:
            raise ApiError(409, "endpoint volume not readable")
        return {"ok": True, "db": db}

    def calibration_probe(self, device_id, db) -> dict:
        dev = self._device_or_404(device_id)
        ok = self.backend.set_db(self._endpoint_or_409(dev)[0], _num(db, "db", -120.0, 24.0))
        return {"ok": ok}

    def save_lut(self, device_id, pairs) -> dict:
        dev = self._device_or_404(device_id)
        try:
            lut = VolumeLUT.from_pairs(pairs) if pairs is not None else None
        except LUTError as exc:
            raise ApiError(400, f"invalid LUT: {exc}") from None
        config_mod.update_device_fields(dev.id, {"volume_lut": lut.to_pairs() if lut else None}, config_dir=self.config_dir)
        self.reload()
        return {"ok": True}

    def save_config(self, data) -> dict:
        try:
            target = config_mod.save_user_config(data, config_dir=self.config_dir)
        except config_mod.ConfigError as exc:
            raise ApiError(400, str(exc)) from None
        self.reload()
        return {"ok": True, "saved": target.name}

    def reload(self) -> None:
        with self.lock:
            self.cfg = config_mod.load_config(config_dir=self.config_dir)
            self.profiles = config_mod.load_profiles(self.cfg, config_dir=self.config_dir)
            self.delays = {d.id: d.delay_ms for d in self.cfg.devices}

    def bye(self) -> None:
        if self._state().solo != "all":
            self.set_solo("all")
        self.bye_at = time.time()


def _num(v, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ApiError(400, f"{what} must be a number")
    f = float(v)
    if f != f or not lo <= f <= hi:
        raise ApiError(400, f"{what} out of range")
    return f


# ---------------------------------------------------------------- HTTP layer
def make_handler(app: ConsoleApp):
    def _post_routes(d: dict) -> dict:
        return {
            "/api/strip/volume": lambda: app.set_strip_volume(d.get("strip"), d.get("pct"), d.get("muted")),
            "/api/master": lambda: app.set_master(d.get("pct"), d.get("db"), d.get("muted")),
            "/api/solo": lambda: app.set_solo(d.get("strip", "all")),
            "/api/delay": lambda: app.set_delays(d.get("delays")),
            "/api/delay/save": lambda: app.save_delays(d.get("delays")),
            "/api/profile": lambda: app.switch_profile(d.get("id")),
            "/api/restart-engine": app.restart_engine,
            "/api/calibration/capture": lambda: app.calibration_capture(d.get("device")),
            "/api/calibration/probe": lambda: app.calibration_probe(d.get("device"), d.get("db")),
            "/api/calibration/save": lambda: app.save_lut(d.get("device"), d.get("lut")),
            "/api/config/save": lambda: app.save_config(d.get("config")),
        }

    class Handler(BaseHTTPRequestHandler):
        server_version = "MultiSpeakerMixer"
        sys_version = ""

        def log_message(self, fmt, *args):  # keep the console silent
            return

        def _common_headers(self, ctype: str, length: int) -> None:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._common_headers("application/json; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)

        def _gate(self, method: str) -> str | None:
            url = urlparse(self.path)
            qtok = parse_qs(url.query).get("token", [""])[0]
            port = self.server.server_address[1]
            verdict = security.check_request(method, url.path, dict(self.headers.items()), app.token, port, qtok)
            if verdict is not None:
                self._json(verdict.status, {"ok": False, "error": verdict.reason})
                return None
            return url.path

        def do_GET(self):
            path = self._gate("GET")
            if path is None:
                return
            app.last_seen, app.bye_at = time.time(), None
            try:
                if path in ("/", "/index.html"):
                    html = (UI_HTML.read_text("utf-8")
                            .replace("__UI_TOKEN__", app.token)
                            .replace("__CSP_NONCE__", app.csp_nonce)).encode("utf-8")
                    self.send_response(200)
                    self._common_headers("text/html; charset=utf-8", len(html))
                    self.send_header(
                        "Content-Security-Policy",
                        f"default-src 'none'; script-src 'nonce-{app.csp_nonce}'; style-src 'unsafe-inline'; "
                        "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                    )
                    self.end_headers()
                    self.wfile.write(html)
                elif path == "/api/state":
                    self._json(200, app.snapshot())
                elif path == "/api/scan":
                    self._json(200, app.scan())
                else:
                    self._json(404, {"ok": False, "error": "not found"})
            except ApiError as exc:
                self._json(exc.status, {"ok": False, "error": exc.message})
            except Exception:
                self._json(500, {"ok": False, "error": "internal error"})

        def do_POST(self):
            path = self._gate("POST")
            if path is None:
                return
            if path == "/api/bye":
                app.bye()
                self._json(200, {"ok": True})
                return
            app.last_seen, app.bye_at = time.time(), None
            try:
                n = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(n) if n > 0 else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise ApiError(400, "invalid JSON") from None
                if not isinstance(data, dict):
                    raise ApiError(400, "JSON object expected")
                route = _post_routes(data).get(path)
                if route is None:
                    raise ApiError(404, "not found")
                self._json(200, route())
            except ApiError as exc:
                self._json(exc.status, {"ok": False, "error": exc.message})
            except config_mod.ConfigError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
            except Exception:
                self._json(500, {"ok": False, "error": "internal error"})

        def do_PUT(self):
            self._json(405, {"ok": False, "error": "method not allowed"})

        do_DELETE = do_PATCH = do_PUT

    return Handler


def create_server(app: ConsoleApp, port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    return server


# ---------------------------------------------------------------- window management (Windows)
def find_console_windows() -> list[int]:
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if WINDOW_TITLE in buf.value:
                found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found


def focus_existing_window() -> bool:
    wins = find_console_windows()
    if not wins:
        return False
    user32 = ctypes.windll.user32
    user32.ShowWindow(wins[0], 9)  # SW_RESTORE
    user32.SetForegroundWindow(wins[0])
    return True


def close_stale_windows(timeout: float = 4.0) -> None:
    wins = find_console_windows()
    if not wins:
        return
    for hwnd in wins:
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    deadline = time.time() + timeout
    while time.time() < deadline and find_console_windows():
        time.sleep(0.15)


def open_app_window(url: str, width: int, height: int) -> bool:
    browser = paths.find_chromium()
    if browser is None:
        import webbrowser

        webbrowser.open(url)
        return False
    user32 = ctypes.windll.user32
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    profile_dir = paths.data_dir() / "console-browser-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [
            str(browser),
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            f"--window-size={width},{height}",
            f"--window-position={max(20, (sw - width) // 2)},{max(20, (sh - height) // 2)}",
            "--disable-extensions",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msImplicitSignIn,msEdgeSidebarV2,Translate",
        ],
        creationflags=CREATE_NO_WINDOW,
    )
    return True


def watchdog(app: ConsoleApp, server: ThreadingHTTPServer) -> None:
    """Stay alive while the console window exists (minimised is fine); exit soon after it closes."""
    started, saw, missing_since = time.time(), False, None
    while True:
        time.sleep(1.5)
        now = time.time()
        if find_console_windows():
            saw, missing_since = True, None
            continue
        if app.bye_at is not None and now - app.bye_at >= 2.0:
            break
        if saw:
            missing_since = missing_since or now
            if now - missing_since >= 5.0 and now - app.last_seen >= 5.0:
                break
        elif now - started >= 45.0 and now - app.last_seen >= 30.0:
            break
    try:
        if app._state().solo != "all":
            app.set_solo("all")
    finally:
        server.shutdown()


def build_app() -> ConsoleApp:
    cfg = config_mod.load_config()
    profiles = config_mod.load_profiles(cfg)
    m = cfg.matrix
    return ConsoleApp(
        cfg,
        profiles,
        audio_endpoints.CoreAudioBackend(),
        vban.VbanTextClient(m.vban_host, m.vban_port, m.vban_stream),
        vban.MatrixProbe(m.process_name),
        volume_sync.state_path(),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="launch_console.py", description="MultiSpeakerMixer web console")
    ap.add_argument("--no-browser", action="store_true", help="only start the API server and print its URL")
    ap.add_argument("--port", type=int, default=0, help="fixed port (default: random free port)")
    args = ap.parse_args(argv)

    app = build_app()
    lock = paths.SingleInstance(app.cfg.console.lock_port)
    if not lock.acquire():
        focus_existing_window()
        return 0
    close_stale_windows()
    server = create_server(app, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    if args.no_browser:
        print(f"MultiSpeakerMixer console: {url}  (token is embedded in the page)")
    elif open_app_window(url, app.cfg.console.window_width, app.cfg.console.window_height):
        threading.Thread(target=watchdog, args=(app, server), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
