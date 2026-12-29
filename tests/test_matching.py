# -*- coding: utf-8 -*-
import unittest

import support

from app import audio_endpoints, config


def _cfg(devices):
    return config.parse_config(support.minimal_data(devices=devices))


class DeviceMatchingTests(unittest.TestCase):
    ENDPOINTS = [
        ("ep-1", "Speakers (USB Audio Device)"),
        ("ep-2", "Smart Speaker A (L)"),
        ("ep-3", "Smart Speaker B (R)"),
        ("ep-4", "VBMatrix In 1 (VB-Audio Matrix)"),
    ]

    def test_regex_match_is_case_insensitive(self):
        cfg = _cfg([{"id": "desk", "match": "usb audio"}])
        self.assertEqual(audio_endpoints.match_devices(cfg.devices, self.ENDPOINTS)["desk"], self.ENDPOINTS[0])

    def test_each_endpoint_claimed_once_in_config_order(self):
        cfg = _cfg([
            {"id": "left", "match": r"smart speaker.*\(L\)"},
            {"id": "any", "match": "smart speaker"},
            {"id": "other", "match": "smart speaker"},
        ])
        m = audio_endpoints.match_devices(cfg.devices, self.ENDPOINTS)
        self.assertEqual(m["left"][0], "ep-2")
        self.assertEqual(m["any"][0], "ep-3")
        self.assertIsNone(m["other"])

    def test_missing_device_maps_to_none(self):
        cfg = _cfg([{"id": "ghost", "match": "does-not-exist"}])
        self.assertIsNone(audio_endpoints.match_devices(cfg.devices, self.ENDPOINTS)["ghost"])

    def test_scalar_conversions_clamp(self):
        self.assertEqual(audio_endpoints.scalar_to_pct(1.7), 100.0)
        self.assertEqual(audio_endpoints.scalar_to_pct(-1), 0.0)
        self.assertEqual(audio_endpoints.pct_to_scalar(55), 0.55)
        self.assertEqual(audio_endpoints.pct_to_scalar(400), 1.0)


if __name__ == "__main__":
    unittest.main()
