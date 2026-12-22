import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from wifi_recover.driver import Driver

MODULE = "example_pci"
IFACE = "wlp3s0"
SLOT = "0000:03:00.0"


class DriverTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.module = self.root / "sys/module" / MODULE
        self.module.mkdir(parents=True)
        self.reply = {}
        self.ops = []

        def fake(args, timeout=10):
            cmd = Path(args[0]).name
            self.ops.append(cmd)
            if cmd == "modinfo":
                output = str(self.root / "example.ko") if "-n" in args else "example-kernel SMP"
                return SimpleNamespace(returncode=0, stdout=output)
            self.assertEqual(args[1:], [MODULE])
            if not self.reply.get(cmd, 0):
                if cmd == "rmmod":
                    self.module.rmdir()
                else:
                    self.module.mkdir(exist_ok=True)
            return SimpleNamespace(returncode=self.reply.get(cmd, 0))

        self.driver = Driver(self.root, self.root / "sys", self.root / "proc", fake)
        self.timer = patch("wifi_recover.driver.time", monotonic=lambda: 1000, sleep=lambda s: None)
        self.timer.start()
        self.addCleanup(self.timer.stop)
        self.match = patch.object(
            self.driver, "_matches", side_effect=lambda *a: self.module.exists()
        )
        self.match.start()
        self.addCleanup(self.match.stop)
        self.preflight = patch.object(self.driver, "preflight", return_value=SLOT)
        self.preflight.start()
        self.addCleanup(self.preflight.stop)
        self.nic = self.root / "sys/class/net" / IFACE
        self.nic.mkdir(parents=True)
        (self.nic / "operstate").write_text("down")

    def reload(self, check=lambda: True):
        return self.driver.reload(IFACE, MODULE, check)

    def test_driver_unloaded_and_loaded_once(self):
        self.assertTrue(self.reload())
        self.assertEqual(self.ops, ["rmmod", "modprobe"])
        self.assertFalse(self.driver.pending.exists())
        self.assertFalse(self.reload())
        self.assertEqual(self.ops, ["rmmod", "modprobe"])

    def test_no_removal_if_preflight_fails(self):
        self.driver.preflight.return_value = ""
        self.assertFalse(self.reload())
        self.assertEqual(self.ops, [])

    def test_busy_driver_not_forced(self):
        self.reply["rmmod"] = 1
        self.assertFalse(self.reload())
        self.assertEqual(self.ops, ["rmmod"])
        self.assertFalse(self.driver.pending.exists())

    def test_interrupted_load_retries_without_new_removal(self):
        self.reply["modprobe"] = 1
        self.assertFalse(self.reload())
        self.assertTrue(self.driver.pending.exists())
        self.reply.clear()
        self.assertTrue(self.driver.finish())
        self.assertEqual(self.ops, ["rmmod", "modprobe", "modprobe"])
        self.assertFalse(self.driver.pending.exists())

    def test_timeout_after_remove_still_reloads(self):
        execute = self.driver.execute

        def timeout(args, **kwargs):
            result = execute(args, **kwargs)
            if args[0].endswith("rmmod"):
                raise subprocess.TimeoutExpired(args, 18)
            return result

        self.driver.execute = timeout
        with self.assertRaises(subprocess.TimeoutExpired):
            self.reload()
        self.assertTrue(self.module.exists())
        self.assertFalse(self.driver.pending.exists())

    def test_refuse_injection_through_corrupt_pending(self):
        self.driver.pending.write_text(
            json.dumps({"interface": IFACE, "module": "--force", "slot": SLOT})
        )
        self.assertFalse(self.driver.finish())
        self.assertFalse(self.ops)

    def test_noop_stop_hook(self):
        self.assertTrue(self.driver.finish())
        self.assertEqual(self.ops, [])

    def test_race_with_recovery(self):
        self.assertFalse(self.reload(lambda: False))
        (self.nic / "operstate").write_text("up")
        self.assertFalse(self.reload())
        self.assertEqual(self.ops, [])

    def test_interface_changed_before_removal(self):
        self.driver._matches.side_effect = None
        self.driver._matches.return_value = False
        self.assertFalse(self.reload())
        self.assertFalse(self.ops)

    @unittest.skipUnless(os.name == "posix", "Linux sysfs symlinks")
    def test_live_layout_dedicated_pci_only(self):
        self.preflight.stop()
        self.match.stop()
        sys = self.driver.sys
        card = sys / "devices" / SLOT
        driver = sys / "bus/pci/drivers/example"
        for d in [
            card / "net" / IFACE,
            driver,
            sys / "bus/pci/devices",
            self.module / "drivers",
            self.driver.proc / "sys/kernel",
        ]:
            d.mkdir(parents=True)
        (self.nic / "device").symlink_to(card)
        (sys / "bus/pci/devices" / SLOT).symlink_to(card)
        (card / "driver").symlink_to(driver)
        (driver / SLOT).symlink_to(card)
        (driver / "module").symlink_to(self.module)
        (self.module / "drivers/pci:example").symlink_to(driver)
        (self.module / "refcnt").write_text("0")
        (self.root / "example.ko").touch()
        (self.driver.proc / "sys/kernel/osrelease").write_text("example-kernel")
        (self.driver.proc / "sys/kernel/modules_disabled").write_text("0")
        check = self.driver.preflight
        self.assertEqual(check(IFACE, MODULE), SLOT)
        self.assertFalse(check(IFACE, "wrong_module"))
        extra = driver / "0000:04:00.0"
        extra.symlink_to(card)
        self.assertFalse(check(IFACE, MODULE))
        extra.unlink()
        extra_nic = card / "net/wlp3s1"
        extra_nic.mkdir()
        self.assertFalse(check(IFACE, MODULE))
        extra_nic.rmdir()
        (self.module / "refcnt").write_text("1")
        self.assertFalse(check(IFACE, MODULE))
        (self.module / "refcnt").write_text("0")
        (self.driver.proc / "sys/kernel/osrelease").write_text("different")
        self.assertFalse(check(IFACE, MODULE))
        (self.driver.proc / "sys/kernel/modules_disabled").write_text("1")
        self.assertFalse(check(IFACE, MODULE))
        self.assertFalse(set(self.ops) - {"modinfo"})
