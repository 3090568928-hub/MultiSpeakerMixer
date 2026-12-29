# -*- coding: utf-8 -*-
import unittest

import support

from app import config, delay_tuner, profiles, vban, volume_sync


class VbanPacketTests(unittest.TestCase):
    def test_packet_layout_and_round_trip(self):
        pkt = vban.build_text_packet("Command.Restart;", "Command1", frame=7)
        self.assertEqual(pkt[:4], b"VBAN")
        self.assertEqual(pkt[4], vban.VBAN_PROTOCOL_TEXT)
        self.assertEqual(vban.VBAN_HEADER_SIZE, 28)
        self.assertEqual(vban.parse_text_packet(pkt), ("Command1", 7, "Command.Restart;"))

    def test_packet_rejects_bad_stream_and_oversize(self):
        with self.assertRaises(vban.VbanError):
            vban.build_text_packet("x", "bad stream name!!")
        with self.assertRaises(vban.VbanError):
            vban.build_text_packet("x" * 2000)
        with self.assertRaises(vban.VbanError):
            vban.build_text_packet("")

    def test_command_builders_block_injection(self):
        self.assertEqual(vban.point("VAIO1", 1, "WIN2", 1), "Point(VAIO1.IN[1],WIN2.OUT[1])")
        for bad in (("VAIO1", 1, "WIN2;Command.Restart", 1), ("VAIO1", 0, "WIN2", 1), ("VAIO1", True, "WIN2", 1)):
            with self.subTest(bad=bad), self.assertRaises(vban.VbanError):
                vban.point(*bad)
        with self.assertRaises(vban.VbanError):
            vban.load_profile_command('a.xml"; Command.Restart; "')

    def test_gain_commands_clamp_and_mute(self):
        pt = "Point(VAIO1.IN[1],WIN1.OUT[1])"
        self.assertEqual(vban.point_gain_commands(pt, -99, False), [f"{pt}.Mute = 0;", f"{pt}.dBGain = -60.0;"])
        self.assertEqual(vban.point_gain_commands(pt, -10, True), [f"{pt}.Mute = 1;"])


class DelayTests(unittest.TestCase):
    def test_quantize_clamps_and_snaps(self):
        self.assertEqual(delay_tuner.quantize(12.26), 12.5)
        self.assertEqual(delay_tuner.quantize(-5), 0.0)
        self.assertEqual(delay_tuner.quantize(9999), delay_tuner.MAX_DELAY_MS)
        self.assertEqual(delay_tuner.quantize(float("nan")), 0.0)

    def test_normalize_keeps_relative_alignment(self):
        self.assertEqual(delay_tuner.normalize_delays({"a": 40, "b": 52.5, "c": 45}), {"a": 0.0, "b": 12.5, "c": 5.0})
        self.assertEqual(delay_tuner.normalize_delays({}), {})

    def test_delay_commands_and_xml_parse(self):
        cfg = config.load_config(support.EXAMPLE_CONFIG)
        cmds = delay_tuner.plan_delay_commands(cfg.devices, {"desk": 42.5})
        self.assertIn("Slot(WIN3.OUT).Delay.Enable = 1; Slot(WIN3.OUT).Delay.ms = 42.50;", cmds)
        self.assertIn("Slot(WIN1.OUT).Delay.Enable = 0; Slot(WIN1.OUT).Delay.ms = 0.00;", cmds)
        xml = ("<AMDevice uniq='WIN1.OUT' master='0' name=\"A\" ODelayOn='1' ODelayMs='12.50' ></AMDevice>"
               "<AMDevice uniq='WIN3.OUT' master='0' name=\"B\" ODelayOn='0' ODelayMs='30.00' ></AMDevice>")
        self.assertEqual(delay_tuner.parse_delays_from_xml(xml), {"WIN1": 12.5, "WIN3": 0.0})


class GainEngineTests(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load_config(support.EXAMPLE_CONFIG)

    def test_master_gain_reaches_every_route_with_offsets(self):
        st = volume_sync.MixerState(master_db=-12.0)
        cmds = volume_sync.plan_gain_commands(self.cfg, st, self.cfg.devices)
        self.assertIn("Point(VAIO1.IN[1],WIN1.OUT[1]).dBGain = -12.0;", cmds)
        self.assertIn("Point(VAIO1.IN[2],WIN2.OUT[1]).dBGain = -12.0;", cmds)
        self.assertIn("Point(VAIO1.IN[2],WIN3.OUT[2]).dBGain = -14.0;", cmds)  # desk offset -2 dB
        self.assertEqual(sum(1 for c in cmds if c.endswith("Mute = 0;")), 4)

    def test_solo_mutes_other_strips_only(self):
        st = volume_sync.MixerState(master_db=-6.0, solo="desk")
        cmds = volume_sync.plan_gain_commands(self.cfg, st, self.cfg.devices)
        self.assertIn("Point(VAIO1.IN[1],WIN1.OUT[1]).Mute = 1;", cmds)
        self.assertIn("Point(VAIO1.IN[1],WIN3.OUT[1]).dBGain = -8.0;", cmds)

    def test_volume_keys_step_clamp_and_mute_toggle(self):
        m = self.cfg.master
        st = volume_sync.MixerState(master_db=-0.3, muted=True)
        volume_sync.nudge_master(st, m, +1)
        self.assertEqual((st.master_db, st.muted), (0.0, False))
        st.master_db = m.min_db
        volume_sync.nudge_master(st, m, -1)
        self.assertEqual(st.master_db, m.min_db)
        volume_sync.nudge_master(st, m, 0)
        self.assertTrue(st.muted)
        self.assertEqual(volume_sync.db_to_pct(-30, m), 50.0)
        self.assertEqual(volume_sync.pct_to_db(50, m), -30.0)

    def test_state_file_round_trip_and_corruption_tolerance(self):
        import pathlib
        import tempfile

        p = pathlib.Path(tempfile.mkdtemp()) / "state.json"
        volume_sync.write_state(p, volume_sync.MixerState(master_db=-20.5, muted=True, profile="all", solo="desk"))
        st = volume_sync.read_state(p, self.cfg.master)
        self.assertEqual((st.master_db, st.muted, st.profile, st.solo), (-20.5, True, "all", "desk"))
        p.write_text("{not json", encoding="utf-8")
        self.assertEqual(volume_sync.read_state(p, self.cfg.master).master_db, self.cfg.master.default_db)
        p.write_text('{"master_db": 50}', encoding="utf-8")
        self.assertEqual(volume_sync.read_state(p, self.cfg.master).master_db, 0.0)

    def test_profile_xml_device_name_refresh_escapes(self):
        xml = "<AMDevice uniq='WIN3.OUT' master='0' name=\"old name\" ODelayOn='0' ></AMDevice>"
        out = profiles.sync_device_names(xml, {"WIN3": 'New "USB" & Co', "BAD;X": "ignored"})
        self.assertIn('name="New &quot;USB&quot; &amp; Co"', out)


if __name__ == "__main__":
    unittest.main()
