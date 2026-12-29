# -*- coding: utf-8 -*-
"""Win11 Fluent "Option B" volume OSD + volume-key takeover daemon.

Rendering: 32-bit premultiplied-alpha layered window (``UpdateLayeredWindow``) fed with a
4x supersampled, LANCZOS-downscaled RGBA frame -> razor-sharp, fully anti-aliased hollow
thin-line speaker glyph, rounded card and capsule fader thumb on any DPI. The window is
click-through, never takes focus and fades in/out smoothly. No tkinter anywhere.

Daemon: a low-level keyboard hook swallows Volume Up/Down/Mute *only while the default
render endpoint is the Matrix virtual input* and turns them into master-gain steps on every
Matrix crosspoint (see ``volume_sync``), then shows the OSD.

    python -m app.fluent_volume_osd --daemon
    python -m app.fluent_volume_osd --preview 72 [--muted] [--save osd.png] [--render-only]
    python -m app.fluent_volume_osd --set-default     # make the Matrix virtual input default
    python -m app.fluent_volume_osd --check

Pillow is the only third-party dependency (rendering only); geometry is pure Python.
"""
from __future__ import annotations

import argparse
import ctypes
import math
import os
import queue
import sys
import threading
import time
from ctypes import POINTER, byref, c_int, c_ubyte, c_void_p
from dataclasses import dataclass

# ------------------------------------------------------------------ design tokens
CARD_W, CARD_H = 340, 64
PAD_X, PAD_TOP, PAD_BOTTOM = 26, 16, 32  # room for the soft drop shadow
CARD_RADIUS = 16
ICON_SIZE = 23.0
ICON_LEFT = 22.0
ICON_STROKE = 2.15
TRACK_LEFT, TRACK_RIGHT_INSET, TRACK_H = 62, 72, 6.0
THUMB_W, THUMB_H = 22.0, 11.0
VALUE_RIGHT_INSET = 20
SUPERSAMPLE = 4

COLOR_BODY = (32, 39, 52, 238)
COLOR_RIM = (255, 255, 255, 34)
COLOR_TRACK = (255, 255, 255, 44)
COLOR_ACCENT = (96, 205, 255, 255)
COLOR_ACCENT_MUTED = (100, 116, 139, 255)
COLOR_ICON = (226, 232, 240, 255)
COLOR_DANGER = (248, 113, 113, 255)
COLOR_THUMB = (244, 248, 252, 255)
COLOR_TEXT = (244, 248, 252, 255)


@dataclass(frozen=True)
class Rect:
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def w(self) -> float:
        return self.x2 - self.x1

    @property
    def h(self) -> float:
        return self.y2 - self.y1

    @property
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2.0

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2.0

    def scaled(self, k: float) -> "Rect":
        return Rect(self.x1 * k, self.y1 * k, self.x2 * k, self.y2 * k)


@dataclass(frozen=True)
class OsdLayout:
    """Every coordinate the renderer draws, in output pixels (1.0 = 96 DPI)."""

    scale: float
    canvas_w: int
    canvas_h: int
    card: Rect
    radius: float
    icon: Rect
    icon_stroke: float
    waves: int  # 0 = muted cross, 1 = one arc, 2 = two arcs
    track: Rect
    fill: Rect | None
    thumb: Rect
    accent: tuple[int, int, int, int]
    icon_color: tuple[int, int, int, int]
    text: str
    text_color: tuple[int, int, int, int]
    text_right: float


def clamp_pct(pct: float) -> float:
    try:
        p = float(pct)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(p):
        return 0.0
    return max(0.0, min(100.0, p))


def osd_layout(pct: float, muted: bool, scale: float = 1.0) -> OsdLayout:
    """Pure geometry contract of the Fluent B OSD (unit-tested, renderer-independent)."""
    scale = max(0.5, float(scale))
    p = clamp_pct(pct)
    silent = bool(muted) or p <= 0.1
    card = Rect(PAD_X, PAD_TOP, PAD_X + CARD_W, PAD_TOP + CARD_H)
    mid = card.cy
    icon = Rect(card.x1 + ICON_LEFT, mid - ICON_SIZE / 2, card.x1 + ICON_LEFT + ICON_SIZE, mid + ICON_SIZE / 2)
    track = Rect(card.x1 + TRACK_LEFT, mid - TRACK_H / 2, card.x2 - TRACK_RIGHT_INSET, mid + TRACK_H / 2)
    ratio = p / 100.0
    knob_cx = track.x1 + THUMB_W / 2 + max(0.0, track.w - THUMB_W) * ratio
    thumb = Rect(knob_cx - THUMB_W / 2, mid - THUMB_H / 2, knob_cx + THUMB_W / 2, mid + THUMB_H / 2)
    fill = Rect(track.x1, track.y1, max(track.x1 + TRACK_H, knob_cx), track.y2) if ratio > 0.005 else None
    layout_px = Rect(0, 0, CARD_W + PAD_X * 2, CARD_H + PAD_TOP + PAD_BOTTOM)
    return OsdLayout(
        scale=scale,
        canvas_w=int(round(layout_px.w * scale)),
        canvas_h=int(round(layout_px.h * scale)),
        card=card.scaled(scale),
        radius=CARD_RADIUS * scale,
        icon=icon.scaled(scale),
        icon_stroke=ICON_STROKE * scale,
        waves=0 if silent else (2 if p >= 50 else 1),
        track=track.scaled(scale),
        fill=fill.scaled(scale) if fill else None,
        thumb=thumb.scaled(scale),
        accent=COLOR_ACCENT_MUTED if muted else COLOR_ACCENT,
        icon_color=COLOR_DANGER if silent else COLOR_ICON,
        text="MUTE" if muted else str(int(round(p))),
        text_color=COLOR_DANGER if muted else COLOR_TEXT,
        text_right=(card.x2 - VALUE_RIGHT_INSET) * scale,
    )


# ------------------------------------------------------------------ renderer (Pillow)
def _font(size_px: int, bold_text: bool):
    from PIL import ImageFont

    windir = os.environ.get("WINDIR", r"C:\Windows")
    names = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf") if not bold_text else ("segoeuib.ttf", "seguisb.ttf", "arialbd.ttf")
    for n in names:
        p = os.path.join(windir, "Fonts", n)
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size_px)
            except OSError:
                pass
    return ImageFont.load_default()


def render_osd_rgba(pct: float, muted: bool, scale: float = 1.0):
    """Render one OSD frame -> PIL RGBA image (straight alpha) at ``scale`` x 96 DPI."""
    from PIL import Image, ImageDraw, ImageFilter

    L = osd_layout(pct, muted, scale)
    S = SUPERSAMPLE
    W, H = L.canvas_w * S, L.canvas_h * S
    card = L.card.scaled(S)
    rad = L.radius * S
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    def layer():
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        return im, ImageDraw.Draw(im)

    # 1. soft Fluent drop shadow
    sh, sd = layer()
    k = scale * S
    sd.rounded_rectangle([card.x1 + 2 * k, card.y1 + 8 * k, card.x2 - 2 * k, card.y2 + 8 * k], radius=rad, fill=(0, 0, 0, 130))
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=max(1, int(round(11 * k))))))

    # 2. translucent slate body (keep rim/highlight on an independent layer so ImageDraw
    # RGBA outlines never overwrite the solid backing alpha with low-alpha grooves)
    body, bd = layer()
    bd.rounded_rectangle([card.x1, card.y1, card.x2, card.y2], radius=rad, fill=COLOR_BODY)
    canvas.alpha_composite(body)

    # 2b. hairline rim + concentric inner glass highlight (follows the corner radius)
    hair = max(1, int(round(1.1 * k)))
    inset = hair + 1.2 * k
    rim, rd = layer()
    rd.rounded_rectangle([card.x1, card.y1, card.x2, card.y2], radius=rad, outline=COLOR_RIM, width=hair)
    rd.rounded_rectangle([card.x1 + inset, card.y1 + inset, card.x2 - inset, card.y2 - inset],
                         radius=max(1.0, rad - inset), outline=(255, 255, 255, 10), width=hair)
    canvas.alpha_composite(rim)

    fg, d = layer()
    # 3. hollow thin-line speaker glyph (24-unit Lucide grid)
    ic = L.icon.scaled(S)
    u = ic.w / 24.0
    ox, oy = ic.x1, ic.y1
    col = L.icon_color
    sw = max(2, int(round(L.icon_stroke * S)))
    r = sw * 0.48

    def dot(x, y):
        d.ellipse([x - r, y - r, x + r, y + r], fill=col)

    body_pts = [(11, 5), (6, 9), (2, 9), (2, 15), (6, 15), (11, 19), (11, 5)]
    pts = [(ox + x * u, oy + y * u) for x, y in body_pts]
    d.line(pts, fill=col, width=sw, joint="curve")
    for x, y in pts[:-1]:
        dot(x, y)
    if L.waves == 0:
        for (x1, y1), (x2, y2) in (((16, 9), (22, 15)), ((22, 9), (16, 15))):
            a, b = (ox + x1 * u, oy + y1 * u), (ox + x2 * u, oy + y2 * u)
            d.line([a, b], fill=col, width=sw)
            dot(*a)
            dot(*b)
    else:
        ax, ay = ox + 12.2 * u, oy + 12.0 * u
        r1 = 5.0 * u
        d.arc([ax - r1, ay - r1, ax + r1, ay + r1], start=-42, end=42, fill=col, width=sw)
        if L.waves == 2:
            r2 = 9.0 * u
            d.arc([ax - r2, ay - r2, ax + r2, ay + r2], start=-45, end=45, fill=col, width=sw)

    # 4. track, accent fill, capsule thumb (no centre dot)
    tr = L.track.scaled(S)
    tl, tdraw = layer()
    tdraw.rounded_rectangle([tr.x1, tr.y1, tr.x2, tr.y2], radius=tr.h / 2, fill=COLOR_TRACK)
    canvas.alpha_composite(tl)
    if L.fill is not None:
        f = L.fill.scaled(S)
        d.rounded_rectangle([f.x1, f.y1, f.x2, f.y2], radius=f.h / 2, fill=L.accent)
    th = L.thumb.scaled(S)
    ks, ksd = layer()
    ksd.rounded_rectangle([th.x1, th.y1 + 1.6 * k, th.x2, th.y2 + 1.6 * k], radius=th.h / 2, fill=(0, 0, 0, 145))
    canvas.alpha_composite(ks.filter(ImageFilter.GaussianBlur(radius=max(1, int(round(2.5 * k))))))
    d.rounded_rectangle([th.x1, th.y1, th.x2, th.y2], radius=th.h / 2, fill=COLOR_THUMB, outline=L.accent,
                        width=max(2, int(round(1.5 * k))))

    # 5. right-aligned value
    font = _font(int(round((15.5 if muted else 19.5) * k)), bold_text=muted)
    bbox = d.textbbox((0, 0), L.text, font=font)
    tw, tht = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((L.text_right * S - tw, card.cy - tht / 2 - bbox[1]), L.text, font=font, fill=L.text_color)

    canvas.alpha_composite(fg)
    # Downscale in premultiplied RGBa space to avoid dark fringes on anti-aliased edges
    return canvas.convert("RGBa").resize((L.canvas_w, L.canvas_h), Image.Resampling.LANCZOS).convert("RGBA")


def premultiplied_bgra(img) -> bytes:
    """RGBA (straight) -> BGRA premultiplied bytes, as ``AC_SRC_ALPHA`` requires."""
    from PIL import Image

    r, g, b, a = img.convert("RGBa").split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


# ------------------------------------------------------------------ fade timeline (pure)
FADE_IN_STEP, FADE_OUT_STEP, SHOW_FLOOR = 45, 24, 180


def next_alpha(alpha: int, target: int) -> int:
    if alpha < target:
        return min(target, alpha + FADE_IN_STEP)
    if alpha > target:
        return max(target, alpha - FADE_OUT_STEP)
    return alpha


# ------------------------------------------------------------------ Win32 layered window
if sys.platform == "win32":
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", c_ubyte), ("BlendFlags", c_ubyte), ("SourceConstantAlpha", c_ubyte), ("AlphaFormat", c_ubyte)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, c_int, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", c_int),
            ("cbWndExtra", c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HICON), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
        ]

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", c_void_p)]

    # explicit 64-bit-safe signatures
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ShowWindow.argtypes = [wintypes.HWND, c_int]
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, POINTER(POINT), POINTER(SIZE), wintypes.HDC, POINTER(POINT),
        wintypes.COLORREF, POINTER(BLENDFUNCTION), wintypes.DWORD,
    ]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL
    user32.RegisterClassExW.argtypes = [POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, c_int, c_int, c_int, c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, c_void_p,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.PeekMessageW.argtypes = [POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    user32.CallNextHookEx.argtypes = [c_void_p, c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.SetWindowsHookExW.argtypes = [c_int, HOOKPROC, c_void_p, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = c_void_p
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, POINTER(BITMAPINFOHEADER), wintypes.UINT, POINTER(c_void_p),
                                       wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, c_int]

    WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST = 0x00080000, 0x00000020, 0x00000008
    WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_POPUP = 0x08000000, 0x00000080, 0x80000000
    SW_HIDE, SW_SHOWNOACTIVATE, ULW_ALPHA, AC_SRC_ALPHA = 0, 4, 0x02, 0x01

    class FluentLayeredOSD:
        """Click-through, non-activating 32-bit layered OSD window with smooth fades."""

        def __init__(self, hide_after_s: float = 1.45, y_ratio: float = 0.885) -> None:
            self.hide_after_s = hide_after_s
            self.y_ratio = y_ratio
            self._wndproc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
            self._hinst = kernel32.GetModuleHandleW(None)
            self.dpi_scale = self._dpi_scale()
            self._visible, self._alpha, self._target, self._hide_at = False, 0, 0, 0.0
            self._img = None
            self._bgra: bytes | None = None
            self.queue: "queue.Queue[tuple[float, bool]]" = queue.Queue()
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = self._hinst
            wc.lpszClassName = "MultiSpeakerMixerFluentOSD"
            user32.RegisterClassExW(byref(wc))
            self.hwnd = user32.CreateWindowExW(
                WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                wc.lpszClassName, "MultiSpeakerMixer OSD", WS_POPUP, 0, 0, 10, 10, None, None, self._hinst, None,
            )

        @staticmethod
        def _dpi_scale() -> float:
            hdc = user32.GetDC(None)
            try:
                return max(1.0, gdi32.GetDeviceCaps(hdc, 88) / 96.0)  # LOGPIXELSX
            finally:
                user32.ReleaseDC(None, hdc)

        def push_frame(self, img, alpha: int, bgra: bytes | None = None) -> None:
            w, h = img.size
            sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            x, y = (sw - w) // 2, int(sh * self.y_ratio) - h // 2
            data = bgra if bgra is not None else premultiplied_bgra(img)
            hdc_screen = user32.GetDC(None)
            hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
            bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down
            bits = c_void_p()
            hbmp = gdi32.CreateDIBSection(hdc_mem, byref(bmi), 0, byref(bits), None, 0)
            old = gdi32.SelectObject(hdc_mem, hbmp)
            try:
                ctypes.memmove(bits, data, len(data))
                if not self._visible and alpha > 0:
                    user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
                    self._visible = True
                blend = BLENDFUNCTION(0, 0, max(0, min(255, alpha)), AC_SRC_ALPHA)
                user32.UpdateLayeredWindow(self.hwnd, hdc_screen, byref(POINT(x, y)), byref(SIZE(w, h)),
                                           hdc_mem, byref(POINT(0, 0)), 0, byref(blend), ULW_ALPHA)
            finally:
                gdi32.SelectObject(hdc_mem, old)
                gdi32.DeleteObject(hbmp)
                gdi32.DeleteDC(hdc_mem)
                user32.ReleaseDC(None, hdc_screen)
            if alpha <= 0 and self._visible:
                user32.ShowWindow(self.hwnd, SW_HIDE)
                self._visible = False

        def show(self, pct: float, muted: bool) -> None:
            self._img = render_osd_rgba(pct, muted, self.dpi_scale)
            self._bgra = premultiplied_bgra(self._img)
            self._target = 255
            self._hide_at = time.time() + self.hide_after_s
            self._alpha = max(self._alpha, SHOW_FLOOR)
            self.push_frame(self._img, self._alpha, self._bgra)

        def run_forever(self) -> None:
            msg = wintypes.MSG()
            while True:
                while user32.PeekMessageW(byref(msg), None, 0, 0, 1):
                    user32.TranslateMessage(byref(msg))
                    user32.DispatchMessageW(byref(msg))
                latest = None
                try:
                    while True:
                        latest = self.queue.get_nowait()
                except queue.Empty:
                    pass
                if latest is not None:
                    self.show(*latest)
                if self._img is not None:
                    if self._target == 255 and time.time() >= self._hide_at:
                        self._target = 0
                    if self._alpha != self._target:
                        self._alpha = next_alpha(self._alpha, self._target)
                        self.push_frame(self._img, self._alpha, self._bgra)
                time.sleep(0.016 if (self._alpha != self._target or self._visible) else 0.04)


# ------------------------------------------------------------------ daemon
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
KEY_DIRECTION = {VK_VOLUME_UP: 1, VK_VOLUME_DOWN: -1, VK_VOLUME_MUTE: 0}
OSD_LOCK_PORT = 59876


def run_daemon() -> int:  # pragma: no cover - needs a real desktop session
    from app import audio_endpoints, config, paths, vban, volume_sync

    cfg = config.load_config()
    lock = paths.SingleInstance(OSD_LOCK_PORT)
    if not lock.acquire():
        return 0
    log = paths.RotatingLog(paths.data_dir() / "osd.log")
    client = vban.VbanTextClient(cfg.matrix.vban_host, cfg.matrix.vban_port, cfg.matrix.vban_stream)
    probe = vban.MatrixProbe(cfg.matrix.process_name, ttl=5.0)
    takeover_re = config.compile_match(cfg.matrix.virtual_input_match, "matrix.virtual_input_match")
    route = {"takeover": False}
    keys: "queue.Queue[int]" = queue.Queue()
    osd = FluentLayeredOSD(cfg.osd.hide_after_s, cfg.osd.y_ratio)
    sp = volume_sync.state_path()

    def hook(n_code, w_param, l_param):
        if n_code == 0 and w_param in (0x0100, 0x0104) and route["takeover"]:  # WM_KEYDOWN / WM_SYSKEYDOWN
            vk = ctypes.cast(l_param, POINTER(KBDLLHOOKSTRUCT)).contents.vkCode
            if vk in KEY_DIRECTION:
                keys.put(vk)
                return 1  # swallow: Windows' own OSD/volume must not move
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    hook_proc = HOOKPROC(hook)

    def hook_thread():
        if not user32.SetWindowsHookExW(13, hook_proc, None, 0):  # WH_KEYBOARD_LL
            log("keyboard hook install failed")
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(byref(msg))
            user32.DispatchMessageW(byref(msg))

    def worker():
        while True:
            vk = keys.get()
            try:
                if not probe():
                    continue
                c = config.load_config()
                st = volume_sync.nudge_master(volume_sync.read_state(sp, c.master), c.master, KEY_DIRECTION[vk])
                volume_sync.write_state(sp, st)
                devs = volume_sync.active_devices(c, config.load_profiles(c), st.profile)
                client.send_all(volume_sync.plan_gain_commands(c, st, devs))
                if c.osd.enabled:
                    osd.queue.put((volume_sync.db_to_pct(st.master_db, c.master), st.muted))
            except Exception as exc:
                log(f"worker error: {exc}")

    def watcher():
        last = None
        while True:
            try:
                _, name = audio_endpoints.get_default_render()
                route["takeover"] = bool(name and takeover_re.search(name))
                if route["takeover"] != last:
                    last = route["takeover"]
                    log(f"default output -> {name} | takeover={last}")
            except Exception as exc:
                log(f"watcher error: {exc}")
            time.sleep(2.0)

    log("=== OSD daemon start ===")
    for fn in (hook_thread, worker, watcher):
        threading.Thread(target=fn, daemon=True).start()
    osd.run_forever()
    return 0


def _set_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.fluent_volume_osd")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--daemon", action="store_true", help="hook volume keys and show the OSD (default)")
    g.add_argument("--preview", type=float, metavar="PCT", help="show one OSD frame")
    g.add_argument("--set-default", action="store_true", help="make the Matrix virtual input the default output")
    g.add_argument("--check", action="store_true", help="print the current default output")
    ap.add_argument("--muted", action="store_true")
    ap.add_argument("--save", metavar="PNG", help="with --preview: also save the frame as PNG")
    ap.add_argument("--render-only", action="store_true", help="with --preview: do not open a window")
    ap.add_argument("--scale", type=float, default=0.0, help="with --preview: force DPI scale")
    args = ap.parse_args(argv)

    if args.preview is not None:
        scale = args.scale or 1.0
        if not args.render_only and sys.platform == "win32":
            _set_dpi_awareness()
            osd = FluentLayeredOSD()
            scale = args.scale or osd.dpi_scale
        img = render_osd_rgba(args.preview, args.muted, scale)
        if args.save:
            img.save(args.save)
        if not args.render_only and sys.platform == "win32":
            osd.push_frame(img, 255)
            time.sleep(2.0)
            osd.push_frame(img, 0)
        return 0

    from app import audio_endpoints, config

    if args.check:
        print("default output:", audio_endpoints.get_default_render()[1] or "(none)")
        return 0
    if args.set_default:
        cfg = config.load_config()
        rx = config.compile_match(cfg.matrix.virtual_input_match, "matrix.virtual_input_match")
        hit = next(((i, n) for i, n in audio_endpoints.list_active_render_endpoints(max_age=0) if rx.search(n)), None)
        if not hit:
            print("Matrix virtual input endpoint not found", file=sys.stderr)
            return 1
        ok = audio_endpoints.set_default_render(hit[0])
        print(("OK " if ok else "FAIL ") + hit[1])
        return 0 if ok else 1
    _set_dpi_awareness()
    return run_daemon()


if __name__ == "__main__":
    sys.exit(main())
