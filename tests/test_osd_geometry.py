# -*- coding: utf-8 -*-
"""Geometry contract of the Fluent "Option B" OSD (renderer-independent, no display needed)."""
import importlib.util
import unittest

import support  # noqa: F401

from app import fluent_volume_osd as osd


class OsdGeometryTests(unittest.TestCase):
    def test_card_proportions_at_96_dpi(self):
        L = osd.osd_layout(60, False, 1.0)
        self.assertEqual((L.canvas_w, L.canvas_h), (392, 112))
        self.assertEqual((L.card.w, L.card.h), (340, 64))
        self.assertEqual(L.radius, 16)
        self.assertAlmostEqual(L.radius / L.card.h, 0.25)
        self.assertEqual((L.card.x1, L.card.y1), (26, 16))
        # more room below the card than above: the drop shadow falls downwards
        self.assertGreater(L.canvas_h - L.card.y2, L.card.y1)

    def test_icon_is_thin_hollow_23px_glyph_vertically_centred(self):
        L = osd.osd_layout(60, False, 1.0)
        self.assertEqual((L.icon.w, L.icon.h), (23.0, 23.0))
        self.assertAlmostEqual(L.icon.cy, L.card.cy)
        self.assertLess(L.icon_stroke / L.icon.w, 0.1)  # thin line, not a filled blob
        self.assertLess(L.icon.x2, L.track.x1)

    def test_track_thumb_and_value_never_overlap(self):
        for pct in (0, 0.2, 1, 37, 50, 99.6, 100):
            L = osd.osd_layout(pct, False, 1.0)
            with self.subTest(pct=pct):
                self.assertGreaterEqual(L.thumb.x1, L.track.x1 - 1e-9)
                self.assertLessEqual(L.thumb.x2, L.track.x2 + 1e-9)
                self.assertLess(L.track.x2, L.text_right)
                self.assertLessEqual(L.text_right, L.card.x2)
                self.assertAlmostEqual(L.thumb.cy, L.track.cy)

    def test_thumb_is_horizontal_capsule(self):
        L = osd.osd_layout(50, False, 1.0)
        self.assertEqual((L.thumb.w, L.thumb.h), (22.0, 11.0))
        self.assertAlmostEqual(L.thumb.w / L.thumb.h, 2.0)
        self.assertGreater(L.thumb.h, L.track.h)

    def test_thumb_position_is_monotonic_and_fill_follows(self):
        xs = [osd.osd_layout(p, False).thumb.cx for p in range(0, 101, 5)]
        self.assertEqual(xs, sorted(xs))
        self.assertIsNone(osd.osd_layout(0, False).fill)
        L = osd.osd_layout(70, False)
        self.assertAlmostEqual(L.fill.x2, L.thumb.cx)

    def test_wave_count_and_mute_semantics(self):
        self.assertEqual(osd.osd_layout(30, False).waves, 1)
        self.assertEqual(osd.osd_layout(50, False).waves, 2)
        self.assertEqual(osd.osd_layout(0, False).waves, 0)
        m = osd.osd_layout(80, True)
        self.assertEqual((m.waves, m.text), (0, "MUTE"))
        self.assertEqual(m.icon_color, osd.COLOR_DANGER)
        self.assertEqual(m.accent, osd.COLOR_ACCENT_MUTED)
        self.assertEqual(osd.osd_layout(72.4, False).text, "72")

    def test_dpi_scaling_is_linear(self):
        a, b = osd.osd_layout(42, False, 1.0), osd.osd_layout(42, False, 1.5)
        self.assertEqual((b.canvas_w, b.canvas_h), (588, 168))
        self.assertAlmostEqual(b.thumb.x1, a.thumb.x1 * 1.5)
        self.assertAlmostEqual(b.radius, 24.0)

    def test_garbage_percent_is_clamped(self):
        for bad, want in ((-5, "0"), (500, "100"), (float("nan"), "0"), ("x", "0")):
            self.assertEqual(osd.osd_layout(bad, False).text, want)

    def test_fade_timeline_reaches_targets(self):
        a, steps = 0, 0
        while a != 255:
            a = osd.next_alpha(a, 255)
            steps += 1
        self.assertLessEqual(steps, 6)  # ~100 ms at 60 fps
        while a != 0:
            a = osd.next_alpha(a, 0)
            steps += 1
        self.assertEqual(osd.next_alpha(0, 0), 0)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed (optional runtime dependency)")
    def test_renderer_produces_antialiased_rgba_frame(self):
        img = osd.render_osd_rgba(64, False, 1.0)
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.size, (392, 112))
        hist = img.getchannel("A").histogram()
        self.assertGreater(hist[0], 0)  # transparent margin around the card
        self.assertGreater(sum(hist[1:255]), 0)  # soft edges = anti-aliasing
        data = osd.premultiplied_bgra(img)
        self.assertEqual(len(data), 392 * 112 * 4)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed (optional runtime dependency)")
    def test_card_inner_border_has_no_transparent_groove(self):
        img = osd.render_osd_rgba(64, False, 1.0)
        L = osd.osd_layout(64, False, 1.0)
        alpha = img.getchannel("A")
        mid_x, mid_y = int(round(L.card.cx)), int(round(L.card.cy))
        x1, y1, x2, y2 = int(round(L.card.x1)), int(round(L.card.y1)), int(round(L.card.x2)), int(round(L.card.y2))
        samples = (
            [(x, mid_y) for x in range(x1, x1 + 6)]
            + [(x, mid_y) for x in range(x2 - 5, x2)]
            + [(mid_x, y) for y in range(y1, y1 + 6)]
            + [(mid_x, y) for y in range(y2 - 5, y2)]
        )
        for px, py in samples:
            with self.subTest(px=px, py=py):
                self.assertGreaterEqual(alpha.getpixel((px, py)), 200)


if __name__ == "__main__":
    unittest.main()
