"""Small desktop client. Network and authorization calls stay off the UI thread."""

import queue
import threading
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk
from typing import Tuple

from .config import Config, Problem
from .network import PHASES, Network, manual, module_name, run
from .policy import View

BG = "#f3f6fa"
INK = "#142f43"
MUTED = "#536779"
ACCENT = "#08695a"
WARN = "#a24234"
WHITE = "#ffffff"


@dataclass(frozen=True)
class State:
    devices: Tuple[str, ...]
    view: View
    module: str
    running: bool
    config: Config


def toggle(enable):
    if (
        enable
        and run(
            ["/usr/bin/systemctl", "is-active", "--quiet", "agx-wifi-recover.service"]
        ).returncode
        == 0
    ):
        raise Problem("原有 AGX 恢复服务正在运行，请先在终端完成迁移。")
    action = "enable" if enable else "disable"
    result = run(
        ["/usr/bin/pkexec", "/usr/bin/systemctl", action, "--now", "wifi-recover.service"],
        timeout=100,
    )
    if result.returncode:
        raise Problem("服务设置没有生效，请检查管理员授权和 systemctl status wifi-recover。")


def query(requested, operation, uuid):
    from .__main__ import read_config, service_state

    config = read_config()
    message = ""
    if operation in ("enable", "disable"):
        toggle(operation == "enable")
        message = (
            "已开启自动恢复和开机自启。" if operation == "enable" else "已关闭自动恢复和开机自启。"
        )
    with Network() as net:
        devices = tuple(net.devices())
        iface = requested or config.interface
        if operation in ("connect", "reconnect", "disconnect"):
            message = manual(net, operation, iface, uuid)
        if iface == "auto" and len(devices) > 1:
            return devices, "有多张无线网卡，请先在下方选择。"
        view = net.snapshot(iface, details=True)
    return State(devices, view, module_name(view.interface), service_state(), config), message


class App:
    def __init__(self, root, requested=None, backend=query):
        self.root = root
        self.backend = backend
        self.requested = requested
        self.results = queue.Queue()
        self.busy = False
        self.state = None
        self.choices = []
        root.title("Wi-Fi 恢复助手")
        root.configure(bg=BG)
        root.minsize(570, 460)
        root.columnconfigure(0, weight=1)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TCombobox", padding=7, arrowsize=14, bordercolor="#d2dde5")
        style.map(
            "TCombobox", fieldbackground=[("readonly", WHITE)], foreground=[("readonly", INK)]
        )

        header = tk.Frame(root, bg=INK, padx=24, pady=19)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        self.label(header, "Wi-Fi 恢复助手", 17, WHITE, True).grid(row=0, column=0, sticky="w")
        self.label(header, "Ubuntu   /   NetworkManager", 10, "#a7c6d3").grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        self.indicator = self.label(header, "正在读取…", 11, "#93f0dd", True)
        self.indicator.grid(row=0, column=1, rowspan=2, sticky="e")

        card = tk.Frame(root, bg=WHITE, padx=21, pady=17)
        card.grid(row=1, column=0, padx=20, pady=(18, 12), sticky="ew")
        card.columnconfigure(1, weight=1)
        self.label(card, "无线网卡").grid(row=0, column=0, padx=(0, 16), sticky="w")
        self.device = ttk.Combobox(card, width=29, state="readonly")
        self.device.grid(row=0, column=1, sticky="ew")
        self.device.bind("<<ComboboxSelected>>", self.select_device)
        self.refresh = self.button(card, "刷新", self.start, "#e6eef4", INK)
        self.refresh.grid(row=0, column=2, sticky="ew", padx=(10, 0))
        self.label(card, "已保存连接").grid(row=1, column=0, padx=(0, 16), sticky="w", pady=12)
        self.profile = ttk.Combobox(card, width=31, state="readonly")
        self.profile.grid(row=1, column=1, columnspan=2, sticky="ew")
        self.details = self.label(card, "读取无线网卡状态…", 10, MUTED)
        self.details.grid(row=2, column=0, columnspan=3, sticky="w", pady=(0, 16))

        actions = tk.Frame(card, bg=WHITE)
        actions.grid(row=3, column=0, columnspan=3, sticky="ew")
        for col in range(3):
            actions.columnconfigure(col, weight=1, uniform="action")
        self.buttons = {}
        for pos, (key, title, bg, fg) in enumerate(
            (
                ("connect", "连接", "#e0f2ed", ACCENT),
                ("disconnect", "断开", "#f9ebe7", WARN),
                ("reconnect", "重新连接", ACCENT, WHITE),
            )
        ):
            button = self.button(actions, title, lambda k=key: self.operate(k), bg, fg)
            button.grid(row=0, column=pos, sticky="ew", padx=(0, 9 if pos < 2 else 0))
            self.buttons[key] = button

        service = tk.Frame(root, bg=WHITE, padx=21, pady=15)
        service.grid(row=2, column=0, padx=20, sticky="ew")
        service.columnconfigure(0, weight=1)
        self.service_title = self.label(service, "后台自动恢复", 11, INK, True)
        self.service_title.grid(row=0, column=0, sticky="w")
        self.service_info = self.label(service, "读取服务状态…", 10, MUTED)
        self.service_info.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.switch = self.button(service, "设置", self.change_service, "#e6eef4", INK)
        self.switch.grid(row=0, column=1, rowspan=2, padx=(10, 0), sticky="e")
        self.notice = self.label(root, "手动断开后，自动恢复会暂停。", 10, MUTED)
        self.notice.configure(wraplength=520, justify="left")
        self.notice.grid(row=3, column=0, padx=23, pady=13, sticky="w")

        self.start()
        self.poll_id = self.root.after(75, self.poll)
        self.refresh_id = self.root.after(10000, self.periodic)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        self.root.after_cancel(self.poll_id)
        self.root.after_cancel(self.refresh_id)
        self.root.destroy()

    @staticmethod
    def label(parent, text, size=11, color=INK, bold=False):
        return tk.Label(
            parent,
            text=text,
            anchor="w",
            bg=parent.cget("bg"),
            fg=color,
            font=("sans-serif", size, "bold" if bold else "normal"),
            padx=0,
            pady=0,
        )

    @staticmethod
    def button(parent, text, command, bg, fg):
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            relief="flat",
            activebackground="#c5e6df",
            activeforeground=INK,
            borderwidth=0,
            cursor="hand2",
            padx=14,
            pady=7,
            font=("sans-serif", 10, "bold"),
        )

    def select_device(self, event):
        self.requested = self.device.get()
        self.choices = []
        self.start()

    def selected(self):
        idx = self.profile.current()
        return self.choices[idx].uuid if 0 <= idx < len(self.choices) else ""

    def operate(self, action):
        if action == "disconnect" and not messagebox.askyesno(
            "断开 Wi-Fi", "断开后自动恢复会暂停，远程桌面可能离线。确认断开吗？", parent=self.root
        ):
            return
        self.start(action, "" if action == "disconnect" else self.selected())

    def change_service(self):
        if not self.state:
            return
        if not self.state.running:
            iface = self.state.config.interface
            if (iface == "auto" and len(self.state.devices) != 1) or (
                iface != "auto" and iface != self.state.view.interface
            ):
                self.notice.configure(
                    text="请先在 /etc/wifi-recover.conf 指定要监控的网卡。", fg=WARN
                )
                return
        self.start("disable" if self.state.running else "enable")

    def controls(self):
        enabled = not self.busy and self.state is not None
        self.refresh.configure(state="disabled" if self.busy else "normal")
        self.device.configure(state="disabled" if self.busy else "readonly")
        self.profile.configure(state="readonly" if enabled else "disabled")
        self.switch.configure(state="normal" if enabled else "disabled")
        for key, button in self.buttons.items():
            allowed = enabled and self.state.view.phase in ("online", "down", "paused", "auth")
            if key == "disconnect":
                allowed = allowed and self.state.view.phase in ("online", "auth")
            button.configure(state="normal" if allowed else "disabled")

    def start(self, operation="refresh", uuid=""):
        if self.busy:
            return
        self.busy = True
        self.controls()
        requested = self.requested
        if operation != "refresh" and self.state:
            requested = self.state.view.interface
        if operation != "refresh":
            self.notice.configure(text="正在操作，请稍候…", fg=MUTED)

        def work():
            try:
                self.results.put(self.backend(requested, operation, uuid))
            except Problem as exc:
                self.results.put((None, str(exc)))
            except Exception as exc:
                self.results.put((None, "操作失败，请检查系统服务和权限。" + type(exc).__name__))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            state, message = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if isinstance(state, State):
                self.render(state)
            else:
                self.state = None
                self.indicator.configure(text="等待选择" if state else "暂不可用", fg="#ffcbac")
                if state:
                    self.device.configure(values=state)
                self.profile.set("")
                self.details.configure(text="请选择网卡或刷新状态。")
                self.service_title.configure(text="后台自动恢复")
                self.service_info.configure(text="等待刷新")
            if message:
                self.notice.configure(text=message, fg=ACCENT if self.state else WARN)
            self.controls()
        self.poll_id = self.root.after(75, self.poll)

    def render(self, state):
        view = state.view
        previous = self.selected()
        if not self.state or self.state.view.current != view.current:
            previous = view.current
        self.state = state
        self.device.configure(values=state.devices)
        self.device.set(view.interface)
        self.indicator.configure(
            text="●  " + PHASES[view.phase], fg="#93f0dd" if view.phase == "online" else "#ffcbac"
        )
        self.choices = list(view.profiles)
        self.profile.configure(values=[p.name for p in self.choices])
        preferred = previous or view.current or view.best(False)
        index = next((i for i, p in enumerate(self.choices) if p.uuid == preferred), None)
        if index is None:
            self.profile.set("自动选择可用连接")
        else:
            self.profile.current(index)
        current = next((p.name for p in view.profiles if p.uuid == view.current), "—")
        self.details.configure(
            text=f"当前连接  {current[:28]}     ·     驱动  {state.module or '—'}"
        )
        status = "运行中" if state.running else "已关闭"
        self.service_title.configure(text="后台自动恢复  ·  " + status)
        cfg = state.config
        driver = "关闭" if cfg.reload_module == "off" else cfg.reload_module
        self.service_info.configure(
            text=f"网卡 {cfg.interface}    重载 {driver}    ToDesk {'开' if cfg.todesk_restart else '关'}"
        )
        self.switch.configure(text="关闭服务" if state.running else "开启服务")

    def periodic(self):
        if (
            not self.busy
            and not self.device.instate(["pressed"])
            and not self.profile.instate(["pressed"])
        ):
            self.start()
        self.refresh_id = self.root.after(10000, self.periodic)


def launch(requested=None):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise Problem("没有可用图形桌面。使用 wifi-recover status 查看状态。") from exc
    App(root, requested)
    root.mainloop()
    return 0
