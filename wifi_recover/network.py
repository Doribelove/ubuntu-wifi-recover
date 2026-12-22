"""NetworkManager D-Bus snapshots and explicit, per-device nmcli operations."""

import subprocess
import time
from pathlib import Path

from .config import IFNAME, Problem
from .policy import SCAN_AGE, Profile, View

NM = "org.freedesktop.NetworkManager"
BASE = "/org/freedesktop/NetworkManager"
WIFI = "802-11-wireless"
WIFI_TYPE = 2
NEED_AUTH, ACTIVATED, USER_REQUESTED = 60, 100, 39
DISCONNECTED, FAILED = 30, 120
STATION = (0, 2)
PHASES = {
    "online": "已连接",
    "down": "已断开",
    "auth": "等待认证",
    "disabled": "无线或网络开关已关闭",
    "blocked": "无线硬件开关已关闭",
    "unmanaged": "未由 NetworkManager 管理",
    "paused": "已手动断开或暂停自动连接",
    "not-station": "热点、Ad-Hoc 或其他非客户端模式",
    "unavailable": "网卡暂不可用",
    "busy": "正在建立或切换连接",
}


def run(args, timeout=10):
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def select_interface(names, requested):
    if requested != "auto":
        if requested not in names or not IFNAME.fullmatch(requested):
            raise Problem("找不到指定的 Wi-Fi 网卡。请用 nmcli device status 查看网卡名。")
        return requested
    if not names:
        raise Problem("未检测到 Wi-Fi 网卡，请检查无线开关和 NetworkManager。")
    if len(names) != 1:
        raise Problem("检测到多张 Wi-Fi 网卡，请用 -i 指定其中一张：" + "、".join(names))
    return names[0]


def phase_of(root, device, mode):
    if not root["NetworkingEnabled"] or not root["WirelessEnabled"]:
        return "disabled"
    if not root["WirelessHardwareEnabled"]:
        return "blocked"
    if not device["Managed"]:
        return "unmanaged"
    if mode not in STATION:
        return "not-station"
    state = int(device["State"])
    if state == ACTIVATED:
        return "online"
    if state in (0, 10, 20):
        return "unavailable"
    if not device["Autoconnect"] or int(device["StateReason"][1]) == USER_REQUESTED:
        return "paused"
    if state == NEED_AUTH:
        return "auth"
    if state in (DISCONNECTED, FAILED):
        return "down"
    return "busy"


def profile_from(settings, iface, seen):
    main = settings["connection"]
    wifi = settings.get(WIFI, {})
    if (
        main["type"] != WIFI
        or main.get("interface-name", iface) != iface
        or wifi.get("mode", "infrastructure") != "infrastructure"
    ):
        return None
    ssid = bytes(wifi.get("ssid", []))
    return Profile(
        str(main["uuid"]),
        str(main["id"]),
        int(main.get("autoconnect-priority", 0)),
        int(main.get("timestamp", 0)),
        bool(main.get("autoconnect", True)),
        bool(ssid) and ssid in seen,
    )


class Network:
    def __init__(self):
        try:
            import dbus
        except ImportError as exc:
            raise Problem("请使用系统 Python 3 并安装 python3-dbus。") from exc
        self.dbus = dbus
        self.bus = dbus.SystemBus(private=True)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.bus.close()

    def proxy(self, path, suffix):
        obj = self.bus.get_object(NM, path, introspect=False)
        return self.dbus.Interface(obj, NM + suffix)

    def properties(self, path, suffix):
        obj = self.bus.get_object(NM, path, introspect=False)
        props = self.dbus.Interface(obj, "org.freedesktop.DBus.Properties")
        return props.GetAll(NM + suffix, signature="s", timeout=4)

    def devices(self):
        devices = {}
        for path in self.proxy(BASE, "").GetDevices(timeout=4):
            props = self.properties(path, ".Device")
            name = str(props["Interface"])
            if int(props["DeviceType"]) == WIFI_TYPE and IFNAME.fullmatch(name):
                devices[name] = (str(path), props)
        return devices

    def snapshot(self, requested, details=False):
        root = self.properties(BASE, "")
        devices = self.devices()
        iface = select_interface(list(devices), requested)
        path, device = devices[iface]
        wireless = self.properties(path, ".Device.Wireless")
        phase = phase_of(root, device, int(wireless["Mode"]))
        if not details and phase not in ("down", "auth"):
            return View(iface, phase, path=path)
        current = ""
        if str(device["ActiveConnection"]) != "/":
            current = str(self.properties(device["ActiveConnection"], ".Connection.Active")["Uuid"])
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        scanned = int(wireless["LastScan"])
        age = now - scanned / 1000 if scanned >= 0 else float("inf")
        seen = set()
        for ap_path in wireless["AccessPoints"]:
            try:
                ap = self.properties(ap_path, ".AccessPoint")
            except self.dbus.DBusException:
                continue  # A BSS can disappear while reading scan results.
            if int(ap["LastSeen"]) >= 0 and 0 <= now - int(ap["LastSeen"]) <= SCAN_AGE:
                seen.add(bytes(ap["Ssid"]))
        choices = []
        for item in device["AvailableConnections"]:
            # GetSettings excludes secrets. Never request GetSecrets.
            try:
                settings = self.proxy(item, ".Settings.Connection").GetSettings(timeout=4)
            except self.dbus.DBusException:
                continue
            profile = profile_from(settings, iface, seen)
            if profile:
                choices.append(profile)
        return View(iface, phase, current, tuple(choices), age, path)

    def scan(self, path):
        self.proxy(path, ".Device.Wireless").RequestScan({}, signature="a{sv}", timeout=6)

    def connect(self, iface, uuid):
        return (
            run(
                ["/usr/bin/nmcli", "-w", "25", "connection", "up", "uuid", uuid, "ifname", iface],
                timeout=32,
            ).returncode
            == 0
        )

    def disconnect(self, iface):
        return (
            run(
                ["/usr/bin/nmcli", "-w", "10", "device", "disconnect", iface], timeout=16
            ).returncode
            == 0
        )


def manual(net, command, requested, uuid=""):
    """Resolve the target before touching the connection. No global radio changes."""
    view = net.snapshot(requested, details=True)
    if view.phase not in ("online", "down", "auth", "paused"):
        raise Problem(PHASES[view.phase] + "，本次没有切换网络。")
    if command == "disconnect":
        if not net.disconnect(view.interface):
            raise Problem("断开失败，请检查网卡状态和当前用户的网络管理权限。")
        return "已断开，点击连接或运行 wifi-recover connect 可恢复。"
    if command not in ("connect", "reconnect"):
        raise Problem("未知操作。")
    if command == "connect" and view.phase == "online" and uuid in ("", view.current):
        return "当前已经连接。如需重新认证，请选择重新连接。"
    if uuid and uuid not in {p.uuid for p in view.profiles}:
        raise Problem("所选的已保存连接当前不可用。")
    target = uuid or (view.current if view.phase == "online" else "") or view.best(automatic=False)
    if not target:
        raise Problem("找不到可用的已保存 Wi-Fi。请先在系统设置中完成首次连接。")
    # One NetworkManager activation request survives a dropped SSH terminal.
    # A separate 'device disconnect' here could strand a headless machine.
    if not net.connect(view.interface, target):
        raise Problem("连接未完成，请检查信号、系统保存的密码和网络管理权限。")
    return "已重新连接。" if command == "reconnect" else "已连接。"


def module_name(iface, sys=Path("/sys")):
    link = sys / "class/net" / iface / "device/driver/module"
    return link.resolve().name if link.is_symlink() and link.exists() else ""
