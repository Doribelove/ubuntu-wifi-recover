import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wifi_recover.config import Config, Problem
from wifi_recover.network import (
    WIFI,
    Network,
    manual,
    phase_of,
    profile_from,
    select_interface,
)
from wifi_recover.service import Watcher, count_failures, recover_todesk

from .test_policy import AP, DOWN, ONLINE


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.net = Mock()
        self.net.snapshot.return_value = ONLINE

    def test_disconnect_is_explicit_and_device_only(self):
        manual(self.net, "disconnect", "auto")
        self.net.disconnect.assert_called_once_with("wlp2s0")
        self.net.connect.assert_not_called()

    def test_reconnect_reactivates_current_uuid_in_one_operation(self):
        manual(self.net, "reconnect", "auto")
        self.net.connect.assert_called_once_with("wlp2s0", AP.uuid)
        self.net.disconnect.assert_not_called()

    def test_reconnect_while_offline(self):
        self.net.snapshot.return_value = replace(DOWN, phase="paused")
        manual(self.net, "connect", "auto")
        self.net.connect.assert_called_once_with("wlp2s0", AP.uuid)

    def test_connect_while_online_is_idempotent(self):
        manual(self.net, "connect", "auto")
        self.net.connect.assert_not_called()

    def test_unknown_uuid_never_disconnects(self):
        with self.assertRaises(Problem):
            manual(self.net, "reconnect", "auto", "bad")
        self.net.disconnect.assert_not_called()
        self.net.connect.assert_not_called()

    def test_missing_saved_profile(self):
        self.net.snapshot.return_value = replace(DOWN, profiles=())
        with self.assertRaises(Problem):
            manual(self.net, "connect", "auto")
        self.net.connect.assert_not_called()

    def test_non_station_modes_are_refused(self):
        for phase in ("not-station", "unmanaged", "disabled", "blocked", "busy", "unavailable"):
            self.net.snapshot.return_value = replace(ONLINE, phase=phase)
            with self.assertRaises(Problem):
                manual(self.net, "disconnect", "auto")
        self.net.disconnect.assert_not_called()

    def test_no_ambiguous_device(self):
        for devices in ([], ["wlp1s0", "wlp2s0"]):
            with self.assertRaises(Problem):
                select_interface(devices, "auto")
        self.assertEqual(select_interface(["wlp1s0", "wlp2s0"], "wlp2s0"), "wlp2s0")
        with self.assertRaises(Problem):
            select_interface(["wlp1s0"], "eth0")

    def test_exact_command_does_not_pass_credentials(self):
        net = object.__new__(Network)
        with patch("wifi_recover.network.run", return_value=SimpleNamespace(returncode=0)) as run:
            net.connect("wlp2s0", "example-uuid")
            self.assertEqual(
                run.call_args.args[0],
                [
                    "/usr/bin/nmcli",
                    "-w",
                    "25",
                    "connection",
                    "up",
                    "uuid",
                    "example-uuid",
                    "ifname",
                    "wlp2s0",
                ],
            )
            net.disconnect("wlp2s0")
            self.assertEqual(run.call_args.args[0][-3:], ["device", "disconnect", "wlp2s0"])

    def test_device_states(self):
        root = {"NetworkingEnabled": True, "WirelessEnabled": True, "WirelessHardwareEnabled": True}
        device = {"Managed": True, "State": 30, "Autoconnect": True, "StateReason": (30, 0)}
        self.assertEqual(phase_of(root, device, 2), "down")
        for key, value, expected in (
            ("Autoconnect", False, "paused"),
            ("StateReason", (30, 39), "paused"),
            ("State", 100, "online"),
            ("State", 60, "auth"),
            ("State", 70, "busy"),
            ("State", 20, "unavailable"),
            ("Managed", False, "unmanaged"),
        ):
            self.assertEqual(phase_of(root, {**device, key: value}, 2), expected)
        self.assertEqual(phase_of(root, device, 3), "not-station")
        self.assertEqual(phase_of({**root, "WirelessEnabled": False}, device, 2), "disabled")

    def test_profile_mode_and_interface(self):
        main = {"id": "Lab", "uuid": "id", "type": WIFI, "timestamp": 99}
        settings = {"connection": main, WIFI: {"ssid": b"Lab"}}
        self.assertTrue(profile_from(settings, "wlp2s0", {b"Lab"}).visible)
        self.assertFalse(profile_from(settings, "wlp2s0", {b"Other"}).visible)
        main["interface-name"] = "wlp3s0"
        self.assertIsNone(profile_from(settings, "wlp2s0", {b"Lab"}))
        settings[WIFI]["mode"] = "ap"
        self.assertIsNone(profile_from(settings, "wlp3s0", {b"Lab"}))

    def test_snapshot_uses_boottime_and_filters_stale_scans(self):
        net = object.__new__(Network)
        net.dbus = SimpleNamespace(DBusException=ValueError)
        profile = {
            "connection": {"type": WIFI, "id": "Lab", "uuid": "id", "timestamp": 99},
            WIFI: {"ssid": b"Lab"},
        }
        net.proxy = Mock()
        net.proxy.return_value.GetSettings.return_value = profile
        props = {
            "Managed": True,
            "Autoconnect": True,
            "State": 30,
            "StateReason": (30, 0),
            "ActiveConnection": "/",
            "AvailableConnections": ["/profile"],
        }
        net.devices = lambda: {"wlp2s0": ("/dev", props)}
        wireless = {"Mode": 2, "LastScan": 970000, "AccessPoints": ["/ap"]}
        root = {"NetworkingEnabled": True, "WirelessEnabled": True, "WirelessHardwareEnabled": True}
        ap = {"LastSeen": 940, "Ssid": b"Lab"}
        net.properties = lambda path, suffix: {"/dev": wireless, "/ap": ap}.get(path, root)
        with patch("wifi_recover.network.time", clock_gettime=lambda _: 1000):
            self.assertEqual(net.snapshot("auto").scan_age, 30)
            self.assertEqual(net.snapshot("auto").best(), "id")
            ap["LastSeen"] = 890
            self.assertEqual(net.snapshot("auto").best(), "")


class WatcherTests(unittest.TestCase):
    def test_log_isolation_and_event_pairs(self):
        failure = "wlp2s0: WPA: 4-Way Handshake failed - pre-shared key may be incorrect"
        events = [
            failure,
            "wlp2s0: CTRL-EVENT-CONNECTED",
            failure,
            "wlp2s0: CTRL-EVENT-SSID-TEMP-DISABLED reason=AUTH_FAILED",
            "wlp3s0: WPA: 4-Way Handshake failed",
        ]
        self.assertEqual(count_failures(events, "wlp2s0"), 1)
        self.assertEqual(count_failures(events + [failure], "wlp2s0"), 2)

    def test_no_reconnect_if_already_online_on_recheck(self):
        net = Mock()
        net.snapshot.side_effect = [DOWN, DOWN, ONLINE]
        driver = Mock()
        driver.last_reload.return_value = -600
        watcher = Watcher(Config(), driver)
        watcher.tick(net, 0)
        watcher.tick(net, 45)
        net.connect.assert_not_called()
        self.assertEqual(watcher.engine.tries, 0)

    def test_realistic_outage_without_real_driver(self):
        net = Mock()
        net.snapshot.return_value = DOWN
        net.connect.return_value = False
        driver = Mock()
        driver.last_reload.return_value = -600
        driver.reload.side_effect = lambda name, module, check: check()
        watcher = Watcher(Config("wlp2s0", "rtl8822ce", True), driver)
        with patch("wifi_recover.service.failures", return_value=2), patch(
            "wifi_recover.service.time.monotonic", return_value=137
        ), patch("wifi_recover.service.recover_todesk") as td:
            for sec in (0, 45, 90, 135, 160, 182):
                watcher.tick(net, sec)
            driver.reload.assert_called_once()
            self.assertEqual(net.connect.call_count, 3)
            net.snapshot.return_value = ONLINE
            watcher.tick(net, 187)
            watcher.tick(net, 202)
            watcher.tick(net, 220)
            td.assert_called_once()

    def test_no_todesk_when_external_watcher_or_stopped(self):
        for results in ([0], [3, 3]):
            execute = Mock(side_effect=[SimpleNamespace(returncode=c) for c in results])
            recover_todesk(execute)
            self.assertEqual(execute.call_count, len(results))

    def test_restart_only_active_todesk(self):
        execute = Mock(side_effect=[SimpleNamespace(returncode=c) for c in (3, 0, 0)])
        recover_todesk(execute)
        self.assertEqual(execute.call_args.args[0][-2:], ["try-restart", "todeskd.service"])

    def test_config_default_and_fail_closed(self):
        self.assertEqual(Config.read(Path("packaging/wifi-recover.conf")), Config())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config"
            for invalid in (
                "interface=../bad",
                "reload_module=example",
                "typo=yes",
                "interface=-arg",
                "interface=wlp2s0\nreload_module=--force",
            ):
                path.write_text("[wifi]\n" + invalid)
                with self.assertRaises(Problem):
                    Config.read(path)
