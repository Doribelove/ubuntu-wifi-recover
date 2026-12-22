"""Optional recovery of one dedicated, loadable PCI Wi-Fi module."""

import json
import re
import time
from pathlib import Path

from .config import IFNAME, MODULE, RUNTIME
from .network import run
from .policy import COOLDOWN

PCI_SLOT = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")


def save(path, value):
    temp = path.with_suffix(".new")
    temp.write_text(value + "\n", encoding="ascii")
    temp.replace(path)


class Driver:
    def __init__(self, runtime=RUNTIME, sys=Path("/sys"), proc=Path("/proc"), execute=run):
        self.sys = sys
        self.proc = proc
        self.stamp = runtime / "last-reload"
        self.pending = runtime / "reload-pending"
        self.execute = execute

    def last_reload(self):
        try:
            return float(self.stamp.read_text(encoding="ascii"))
        except FileNotFoundError:
            return -COOLDOWN

    def _matches(self, iface, module, slot):
        device = self.sys / "class/net" / iface / "device"
        pci = self.sys / "bus/pci/devices" / slot
        driver = self.sys / "module" / module
        return (
            pci.is_dir()
            and driver.is_dir()
            and device.resolve() == pci.resolve()
            and (device / "driver/module").resolve() == driver.resolve()
        )

    def preflight(self, iface, module):
        if (
            not IFNAME.fullmatch(iface)
            or not MODULE.fullmatch(module)
            or iface == "auto"
            or module == "off"
        ):
            return ""
        nic = self.sys / "class/net" / iface
        card = (nic / "device").resolve()
        slot = card.name
        if not PCI_SLOT.fullmatch(slot) or not self._matches(iface, module, slot):
            return ""
        if (nic / "operstate").read_text().strip() == "up":
            return ""
        driver = self.sys / "module" / module
        if (driver / "refcnt").read_text().strip() != "0":
            return ""
        if (self.proc / "sys/kernel/modules_disabled").read_text().strip() != "0":
            return ""
        drivers = list((driver / "drivers").iterdir())
        if len(drivers) != 1 or not drivers[0].name.startswith("pci:"):
            return ""
        bindings = [p for p in drivers[0].iterdir() if PCI_SLOT.fullmatch(p.name)]
        if len(bindings) != 1 or bindings[0].resolve() != card:
            return ""
        if [p.name for p in (card / "net").iterdir()] != [iface]:
            return ""
        file = self.execute(["/usr/sbin/modinfo", "-n", module])
        version = self.execute(["/usr/sbin/modinfo", "-F", "vermagic", module])
        kernel = (self.proc / "sys/kernel/osrelease").read_text().strip()
        if (
            file.returncode
            or version.returncode
            or not Path(file.stdout.strip()).is_file()
            or not version.stdout.startswith(kernel + " ")
        ):
            return ""
        return slot

    def finish(self):
        """Recover after a timeout or service stop, even if the config changed."""
        if not self.pending.is_file():
            return True
        data = json.loads(self.pending.read_text(encoding="ascii"))
        iface, module, slot = data["interface"], data["module"], data["slot"]
        if (
            not IFNAME.fullmatch(iface)
            or not MODULE.fullmatch(module)
            or not PCI_SLOT.fullmatch(slot)
        ):
            return False
        if not (self.sys / "module" / module).is_dir():
            if self.execute(["/usr/sbin/modprobe", module], timeout=20).returncode:
                return False
        for _ in range(14):
            if self._matches(iface, module, slot):
                self.pending.unlink()
                return True
            time.sleep(0.5)
        return False

    def reload(self, iface, module, still_needed):
        slot = self.preflight(iface, module)
        if not slot or not still_needed():
            return False
        if not self._matches(iface, module, slot):
            return False
        if (self.sys / "class/net" / iface / "operstate").read_text().strip() == "up":
            return False
        now = time.monotonic()
        if now - self.last_reload() < COOLDOWN:
            return False
        save(self.stamp, str(now))
        save(self.pending, json.dumps({"interface": iface, "module": module, "slot": slot}))
        print(f"{iface}: repeated WPA failures, reloading {module}", flush=True)
        try:
            # Never force removal, never remove dependencies.
            result = self.execute(["/usr/sbin/rmmod", module], timeout=18)
            if result.returncode:
                return False
            time.sleep(2)
        finally:
            ready = self.finish()
        return ready
