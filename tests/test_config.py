# -*- coding: utf-8 -*-
import json
import pathlib
import shutil
import tempfile
import unittest

import support

from app import config, paths


class ConfigLoadTests(unittest.TestCase):
    def test_example_config_is_valid_and_grouped(self):
        cfg = config.load_config(support.EXAMPLE_CONFIG)
        self.assertEqual([d.id for d in cfg.devices], ["left", "right", "desk"])
        strips = cfg.strips()
        self.assertEqual([s.id for s in strips], ["pair", "desk"])
        self.assertEqual(strips[0].label, "Stereo pair (L + R)")
        self.assertEqual([d.id for d in strips[0].devices], ["left", "right"])
        self.assertIsNotNone(cfg.device("left").volume_lut)
        self.assertIsNone(cfg.device("desk").volume_lut)

    def test_defaults_fill_optional_sections(self):
        cfg = config.parse_config(support.minimal_data())
        self.assertEqual(cfg.matrix.vban_port, 6980)
        self.assertEqual(cfg.master.min_db, -60.0)
        self.assertEqual(cfg.devices[0].routes, ((1, 1), (2, 2)))

    def test_validation_errors_carry_json_path(self):
        cases = {
            "$.devices": {"devices": []},
            "$.devices[0].id": {"devices": [{"id": "Bad Id!", "match": "x"}]},
            "$.devices[0].match": {"devices": [{"id": "a", "match": "([unclosed"}]},
            "$.devices[0].matrix_slot": {"devices": [{"id": "a", "match": "x", "matrix_slot": "WIN1;Command.Restart"}]},
            "$.devices[0].routes[0]": {"devices": [{"id": "a", "match": "x", "routes": [[0, 1]]}]},
            "$.devices[0].volume_lut": {"devices": [{"id": "a", "match": "x", "volume_lut": [[0, 0], [50, -10]]}]},
            "$.devices[0].gain_offset_db": {"devices": [{"id": "a", "match": "x", "gain_offset_db": 99}]},
            "$.matrix.vban_host": {"matrix": {"vban_host": "203.0.113.7"}, "devices": [{"id": "a", "match": "x"}]},
            "$.schema_version": {"schema_version": 9, "devices": [{"id": "a", "match": "x"}]},
        }
        for where, data in cases.items():
            with self.subTest(where=where):
                with self.assertRaises(config.ConfigError) as cm:
                    config.parse_config(data)
                self.assertTrue(str(cm.exception).startswith(where), str(cm.exception))

    def test_duplicate_ids_slots_and_group_collisions_rejected(self):
        dup_id = support.minimal_data(devices=[{"id": "a", "match": "x"}, {"id": "a", "match": "y"}])
        dup_slot = support.minimal_data(devices=[{"id": "a", "match": "x", "matrix_slot": "WIN1"},
                                                 {"id": "b", "match": "y", "matrix_slot": "WIN1"}])
        collide = support.minimal_data(devices=[{"id": "a", "match": "x"}, {"id": "b", "match": "y", "group": "a"}])
        for data in (dup_id, dup_slot, collide):
            with self.assertRaises(config.ConfigError):
                config.parse_config(data)

    def test_overlong_regex_rejected(self):
        with self.assertRaises(config.ConfigError):
            config.parse_config(support.minimal_data(devices=[{"id": "a", "match": "a" * 500}]))


class ConfigPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="msm-cfg-"))
        shutil.copy(support.EXAMPLE_CONFIG, self.dir / paths.EXAMPLE_CONFIG_NAME)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_user_file_takes_precedence_over_example(self):
        self.assertEqual(config.default_config_path(self.dir).name, paths.EXAMPLE_CONFIG_NAME)
        config.save_user_config(support.minimal_data(), config_dir=self.dir)
        self.assertEqual(config.default_config_path(self.dir).name, paths.USER_CONFIG_NAME)
        self.assertEqual([d.id for d in config.load_config(config_dir=self.dir).devices], ["a"])

    def test_invalid_config_never_reaches_disk(self):
        with self.assertRaises(config.ConfigError):
            config.save_user_config({"devices": [{"id": "x", "match": "("}]}, config_dir=self.dir)
        self.assertFalse((self.dir / paths.USER_CONFIG_NAME).exists())

    def test_update_device_fields_whitelist(self):
        config.update_device_fields("desk", {"delay_ms": 12.5}, config_dir=self.dir)
        saved = json.loads((self.dir / paths.USER_CONFIG_NAME).read_text(encoding="utf-8"))
        self.assertEqual(next(d for d in saved["devices"] if d["id"] == "desk")["delay_ms"], 12.5)
        with self.assertRaises(config.ConfigError):
            config.update_device_fields("desk", {"matrix_slot": "WIN9"}, config_dir=self.dir)
        with self.assertRaises(config.ConfigError):
            config.update_device_fields("nope", {"delay_ms": 1}, config_dir=self.dir)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="msm-prof-"))
        (self.dir / "profiles").mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _parse(self, xml, devices=None):
        data = {"profiles": [{"id": "p", "xml": xml, "devices": devices or []}]}
        return config.parse_profiles(data, {"left", "right"}, self.dir / "profiles")

    def test_profile_path_resolves_inside_profiles_dir(self):
        prof = self._parse("sub/all.xml", ["left"])[0]
        self.assertEqual(prof.xml_path, (self.dir / "profiles" / "sub" / "all.xml").resolve())
        self.assertEqual(prof.devices, ("left",))

    def test_profile_path_traversal_rejected(self):
        for evil in ("../devices.xml", "..\\..\\win.xml", "C:/Windows/evil.xml", "/etc/x.xml",
                     "\\\\server\\share\\x.xml", "a/../../x.xml", "x.xml:stream.xml", "CON.xml", "x.txt"):
            with self.subTest(evil=evil), self.assertRaises(config.ConfigError):
                self._parse(evil)

    def test_profile_unknown_device_rejected(self):
        with self.assertRaises(config.ConfigError):
            self._parse("a.xml", ["ghost"])


class SafeChildTests(unittest.TestCase):
    def test_safe_child_accepts_nested_and_rejects_escapes(self):
        base = pathlib.Path(tempfile.mkdtemp(prefix="msm-safe-"))
        try:
            self.assertEqual(paths.safe_child(base, "a/b.json"), (base / "a" / "b.json").resolve())
            for bad in ("", "   ", "..", "a/../..", "a\x00b", "D:x", "//host/share", "nul", "lpt1.txt", "dir./x"):
                with self.subTest(bad=bad), self.assertRaises(paths.UnsafePathError):
                    paths.safe_child(base, bad)
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
