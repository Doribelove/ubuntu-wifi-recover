"""Service loop. The decision engine lives in policy.py and needs no root access."""

import os
import subprocess
import time

from .config import RUNTIME, Config, Problem
from .driver import Driver
from .network import Network, run
from .policy import TICK, Recovery


def count_failures(messages, iface):
    """Only count actual four-way failures for this interface since its last success."""
    total = 0
    for msg in messages:
        if not msg.startswith(iface + ": "):
            continue
        if "CTRL-EVENT-CONNECTED" in msg or "Key negotiation completed" in msg:
            total = 0
        elif "4-Way Handshake failed" in msg:
            total += 1
    return total


def failures(iface, since):
    from systemd import journal

    with journal.Reader() as reader:
        reader.this_boot()
        reader.add_match(_SYSTEMD_UNIT="wpa_supplicant.service")
        reader.seek_monotonic(float(since))
        return count_failures((str(e.get("MESSAGE", "")) for e in reader), iface)


def recover_todesk(execute=run):
    ctl = "/usr/bin/systemctl"
    if execute([ctl, "is-active", "--quiet", "todesk-network-watch.service"]).returncode == 0:
        return "ToDesk has a separate network watcher. Skipped."
    if execute([ctl, "is-active", "--quiet", "todeskd.service"]).returncode != 0:
        return "ToDesk is absent or stopped. Skipped."
    result = execute([ctl, "--no-block", "try-restart", "todeskd.service"])
    return "ToDesk restart queued" if result.returncode == 0 else "ToDesk restart failed"


class Watcher:
    def __init__(self, config, driver):
        self.config = config
        self.driver = driver
        self.engine = Recovery()
        self.interface = ""

    def tick(self, net, now):
        view = net.snapshot(self.config.interface)
        if self.interface != view.interface:
            self.interface = view.interface
            self.engine = Recovery()
        iface = self.interface
        engine = self.engine
        reload_enabled = self.config.reload_module != "off"
        count = 0
        if view.phase == "auth" or (reload_enabled and view.phase == "down"):
            try:
                count = failures(iface, engine.evidence_since(now))
            except (OSError, ValueError):
                count = 0  # Missing evidence never authorizes a reload.
        action = engine.decide(view, now, count, reload_enabled, self.driver.last_reload())

        def still_needed():
            return net.snapshot(iface).accepts(action.uuid, count)

        if action.kind == "scan":
            net.scan(view.path)
            return f"{iface}: scanning for a saved network"
        if action.kind == "reload":
            if self.driver.reload(iface, self.config.reload_module, still_needed):
                engine.reloaded(time.monotonic())
                return f"{iface}: driver reloaded, waiting for NetworkManager"
            return f"{iface}: driver reload skipped or incomplete"
        if action.kind == "connect" and still_needed():
            engine.attempted(now)
            if net.connect(iface, action.uuid):
                return f"{iface}: saved profile activated"
            return f"{iface}: activation incomplete, waiting before retry"
        if action.kind == "restored" and self.config.todesk_restart:
            if net.snapshot(iface).phase == "online":
                return recover_todesk()
        return f"{iface}: {view.phase}"


def watch():
    from systemd import daemon

    if os.geteuid() != 0 or not RUNTIME.is_dir():
        raise Problem("请通过 systemctl start wifi-recover 启动守护服务。")
    driver = Driver()
    watcher = Watcher(Config.read(), driver)
    previous = None
    daemon.notify("READY=1\nSTATUS=Waiting for NetworkManager")
    while True:
        daemon.notify("WATCHDOG=1")
        try:
            if driver.finish():
                with Network() as net:
                    status = watcher.tick(net, time.monotonic())
            else:
                status = "Waiting for the module to return"
        except Problem as exc:
            status = str(exc)
        except (OSError, subprocess.TimeoutExpired, KeyError, RuntimeError) as exc:
            status = "Check deferred: " + type(exc).__name__
        except Exception as exc:
            # A D-Bus service can vanish or restart between two reads.
            if not type(exc).__module__.startswith("dbus"):
                raise
            status = "D-Bus unavailable, retrying"
        if status != previous:
            daemon.notify("STATUS=" + status)
            print(status, flush=True)
            previous = status
        time.sleep(TICK)
