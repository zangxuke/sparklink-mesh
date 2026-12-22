#!/usr/bin/env python3
import importlib.util
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parent
DEFAULT_APP = HERE.parent / "work" / "tt_v10_validation_final" / "slb_meshd.py"


def load_runtime(path: Path):
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("slb_meshd_v10_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class FakeEvent:
    def __init__(self):
        self.waits = []

    def wait(self, seconds):
        self.waits.append(float(seconds))
        return False

    def is_set(self):
        return False


class FakeRuntime:
    def __init__(self, live=None, valid_users=True, peer_mode=None):
        self.node_id = "Tt"
        self.spark_if = "vap0"
        self.cfg = {"candidates": [
            {"g_id": "G1", "bssid": "88:66:55:44:11:00", "ssid": "gnode_070"},
            {"g_id": "G2", "bssid": "88:66:55:44:22:00", "ssid": "gnode_071"},
        ]}
        self.global_cfg = {"tt_g1_to_g2_scan_index_v10": {
            "enabled": True, "hard_loss_samples": 4,
            "hard_loss_spacing_sec": 0.05, "cached_join_verify_sec": 1.0,
            "accepted_join_grace_sec": 1.2,
            "scan_settle_sec": 2.2, "scan_stable_gap_sec": 0.2,
            "fresh_join_verify_sec": 1.2, "retry_interval_sec": 0.8,
            "max_scans_per_round": 2, "scan_retry_interval_sec": 0.8,
            "scan_round_cooldown_sec": 3.0,
        }}
        self.stop_event = FakeEvent()
        self.lock = threading.RLock()
        self._radio_action_lock = threading.RLock()
        self.link_state = "CONNECTED"
        self.last_error = None
        self.last_switch = None
        self.switch_history = []
        self.active_g_id = "G1"
        self.active_bssid = "88:66:55:44:11:00"
        self._dp_peer_failures = {}
        self.events = []
        self.live = live
        self.valid_users = valid_users
        self.peer_mode = peer_mode
        self.view_users_calls = 0
        self.verify_results = [True]

    def event(self, name, **fields):
        self.events.append((name, fields))

    def update_association(self):
        if self.live in ("G1", "G2"):
            return {"candidate": self.cfg["candidates"][0 if self.live == "G1" else 1]}
        return {"candidate": None}

    def view_users(self):
        self.view_users_calls += 1
        if self.live:
            num = 1
        else:
            num = 0
        raw = "vap0 cfg:[SUCC]vap_role[1], vap_state[4], user_num[%d]" % num
        if not self.valid_users:
            raw = "vap0 cfg:[FAIL]"
        return {"command_ok": True, "user_num": num, "users": [], "raw": raw}

    def iw_peer(self):
        if self.peer_mode == "stale_g1":
            return {"command_ok": True, "associated": True,
                    "bssid": "88:66:55:44:11:00", "essid": "gnode_070"}
        if self.peer_mode == "unexpected_g2":
            return {"command_ok": True, "associated": True,
                    "bssid": "88:66:55:44:22:00", "essid": "gnode_071"}
        return {"command_ok": True, "associated": bool(self.live),
                "bssid": None if not self.live else self.active_bssid,
                "essid": None if not self.live else "gnode_070"}

    def read_rssi(self):
        return {"ok": bool(self.live), "rssi_dbm": -50 if self.live else None}

    def _verify_candidate(self, candidate, timeout):
        ok = self.verify_results.pop(0) if self.verify_results else True
        return {"ok": ok, "candidate": candidate, "timeout": timeout}


class CommandHarness:
    def __init__(self, mode="cached", pids=(101,)):
        self.mode = mode
        self.pids = tuple(pids)
        self.commands = []
        self.show_count = 0

    @staticmethod
    def result(stdout="", ok=True):
        return {"ok": ok, "stdout": stdout, "stderr": "",
                "return_code": 0 if ok else 1}

    def __call__(self, command, timeout=0, **kwargs):
        command = list(command)
        self.commands.append(command)
        if command == ["pgrep", "-x", "uspd"]:
            return self.result("\n".join(str(v) for v in self.pids), bool(self.pids))
        if command[-1] == "show_bss":
            self.show_count += 1
            target_visible = self.mode == "cached" or (
                self.mode == "fresh" and self.show_count >= 2)
            if target_visible:
                # Each read intentionally changes RSSI; stable identity/order
                # must still be accepted as a completed table.
                g3_rssi = -44 - self.show_count
                g2_rssi = -49 - self.show_count
                return self.result(
                    "vap0 cfg:[SUCC]\n"
                    "DOMAIN_NAME:gnode_072, CELL_ID:2, CHANNEL:2563, RSSI:%d\n"
                    "DOMAIN_NAME:gnode_071, CELL_ID:2, CHANNEL:375, RSSI:%d\n"
                    "BSS SCANED NUM:2."
                    % (g3_rssi, g2_rssi)
                )
            return self.result("vap0 cfg:[SUCC]BSS SCANED NUM:0.")
        if command[-1] == "scan 5.2G 5.4G 5.8G":
            if self.mode == "scan_rejected":
                return self.result("vap0 cfg:[FAIL]")
            return self.result("vap0 cfg:[SUCC]")
        if command[-1].startswith("start_join "):
            return self.result("vap0 cfg:[SUCC]joined bss")
        raise AssertionError("unexpected command: %r" % (command,))


FORBIDDEN = ("ifconfig", "kill", "pkill", "insmod", "rmmod", "modprobe")


class V10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEFAULT_APP
        cls.m = load_runtime(path)

    def assert_no_destructive_radio_commands(self, commands):
        for command in commands:
            self.assertNotIn(command[0], FORBIDDEN)
            self.assertFalse(any("join_bssid" in part for part in command))
            self.assertFalse(any("load_gt" in part for part in command))

    def test_selector_bypasses_old_v3_and_locks_g2(self):
        r = FakeRuntime()
        target = self.m._tt_g2_v10_select(r, "G1")
        self.assertEqual(target["g_id"], "G2")
        r._tt_g2_v10_target = "G2"
        target = self.m._tt_g2_v10_select(r, None)
        self.assertEqual(target["g_id"], "G2")
        r._tt_g2_v10_target = None
        r._tt_g2_v10_last_live_g = "G1"
        target = self.m._tt_g2_v10_select(r, None)
        self.assertEqual(target["g_id"], "G2")

    def test_cached_index_connects_without_scan_or_uspd_change(self):
        r = FakeRuntime()
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["ok"])
        self.assertEqual(r.active_g_id, "G2")
        self.assertIn(["iwpriv", "vap0", "cfg", "start_join 1"], h.commands)
        self.assertFalse(any(c[-1].startswith("scan ") for c in h.commands))
        self.assert_no_destructive_radio_commands(h.commands)

    def test_cache_miss_waits_for_settled_stable_full_scan(self):
        r = FakeRuntime()
        h = CommandHarness("fresh")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["ok"])
        self.assertIn(["iwpriv", "vap0", "cfg", "scan 5.2G 5.4G 5.8G"], h.commands)
        self.assertIn(["iwpriv", "vap0", "cfg", "start_join 1"], h.commands)
        self.assertTrue(any(v >= 2.19 for v in r.stop_event.waits))
        self.assertTrue(any(0.19 <= v <= 0.21 for v in r.stop_event.waits))
        self.assert_no_destructive_radio_commands(h.commands)

    def test_accepted_cached_join_is_not_collided_by_scan(self):
        r = FakeRuntime()
        r.verify_results = [False]
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["ok"])
        self.assertTrue(result["deferred"])
        self.assertEqual(sum(1 for c in h.commands if c[-1].startswith("scan ")), 0)
        self.assertEqual(sum(1 for c in h.commands if c[-1].startswith("start_join ")), 1)
        self.assert_no_destructive_radio_commands(h.commands)

    def test_cached_join_timeout_gets_fresh_scan_after_grace(self):
        r = FakeRuntime()
        r.verify_results = [False, True]
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            first = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
            self.assertTrue(first["deferred"])
            r._tt_g2_v10_join_accepted_at = self.m.monotonic() - 10.0
            r._tt_g2_v10_last_attempt = 0.0
            second = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(second["ok"])
        self.assertEqual(sum(1 for c in h.commands if c[-1].startswith("scan ")), 1)
        self.assertEqual(sum(1 for c in h.commands if c[-1].startswith("start_join ")), 2)
        self.assert_no_destructive_radio_commands(h.commands)

    def test_stale_old_g1_iwconfig_does_not_add_thirty_seconds(self):
        r = FakeRuntime(peer_mode="stale_g1")
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(r.view_users_calls, 4)
        self.assertTrue(all(item["stale_old_g1"]
                            for item in result["confirmation"]["evidence"]))
        self.assertIn(["iwpriv", "vap0", "cfg", "start_join 1"], h.commands)

    def test_associated_g2_text_with_no_users_is_not_treated_as_stale_g1(self):
        r = FakeRuntime(peer_mode="unexpected_g2")
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["skipped"])
        self.assertEqual(r._tt_g2_v10_target, "G2")
        self.assertFalse(any(c[-1].startswith("start_join ") for c in h.commands))

    def test_rejected_scan_is_retryable_not_permanently_consumed(self):
        r = FakeRuntime()
        h = CommandHarness("scan_rejected")
        with mock.patch.object(self.m, "run", side_effect=h):
            first = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
            self.assertTrue(first["deferred"])
            self.assertFalse(getattr(r, "_tt_g2_v10_scan_done", False))
            r._tt_g2_v10_last_attempt = 0.0
            r._tt_g2_v10_last_scan_at = 0.0
            second = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(second["deferred"])
        self.assertEqual(sum(1 for c in h.commands if c[-1].startswith("scan ")), 2)

    def test_incomplete_table_is_rejected(self):
        show = CommandHarness.result(
            "vap0 cfg:[SUCC]\n"
            "DOMAIN_NAME:, CELL_ID:2, CHANNEL:375, RSSI:-50\n"
            "BSS SCANED NUM:1."
        )
        table = self.m._tt_g2_v10_domain_table(show)
        self.assertFalse(table["complete"])
        self.assertIsNone(table["index"])

    def test_dataplane_thread_is_suppressed(self):
        r = FakeRuntime()
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "data_plane_unreachable", None)
        self.assertTrue(result["deferred"])
        self.assertEqual(h.commands, [])

    def test_low_rssi_race_never_enters_old_slow_path(self):
        r = FakeRuntime(live="G1")
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "rssi_below_threshold", None)
        self.assertTrue(result["skipped"])
        self.assertEqual(h.commands, [])

    def test_live_g1_is_not_disturbed(self):
        r = FakeRuntime(live="G1")
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["skipped"])
        self.assertEqual(h.commands, [])

    def test_invalid_view_users_output_is_unknown_not_hard_loss(self):
        r = FakeRuntime(valid_users=False)
        h = CommandHarness("cached")
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["skipped"])
        self.assertEqual(r._tt_g2_v10_target, "G2")
        self.assertFalse(any(c[-1].startswith("start_join ") for c in h.commands))

    def test_two_uspd_instances_block_without_radio_mutation(self):
        r = FakeRuntime()
        h = CommandHarness("cached", pids=(101, 102))
        with mock.patch.object(self.m, "run", side_effect=h):
            result = self.m._tt_g2_v10_switch(
                r, r.cfg["candidates"][1], "link_lost_or_peer_missing", None)
        self.assertTrue(result["deferred"])
        self.assertEqual(r._tt_g2_v10_target, "G2")
        self.assertEqual(h.commands, [["pgrep", "-x", "uspd"]])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
