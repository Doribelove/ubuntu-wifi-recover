"""wifi-recover command line."""

import argparse
import configparser
import os
import subprocess
import sys

from . import __version__
from .config import CONFIG, Config, Problem
from .network import PHASES, Network, manual, module_name, run


def service_state():
    return (
        run(["/usr/bin/systemctl", "is-active", "wifi-recover.service"], timeout=5).returncode == 0
    )


def description(view):
    return next((p.name for p in view.profiles if p.uuid == view.current), "—")


def read_config():
    return Config.read() if CONFIG.exists() else Config()


def show_status(view, config):
    print(f"网卡       {view.interface}")
    print(f"状态       {PHASES[view.phase]}")
    print(f"当前连接   {description(view)}")
    print(f"驱动模块   {module_name(view.interface) or '未识别'}")
    print(f"后台服务   {'运行中' if service_state() else '未运行'}")
    print(f"监控网卡   {config.interface}")
    print(f"重载模块   {config.reload_module}")
    print(f"ToDesk     {'已配置恢复' if config.todesk_restart else '未开启联动'}")
    if view.profiles:
        print("\n当前可用的已保存连接（UUID  /  名称）")
        for item in view.profiles:
            print(f"{item.uuid}  {item.name}")


def cli(args):
    if args.command == "gui":
        from .gui import launch

        return launch(args.interface)
    if args.command in ("watch", "finish"):
        if os.geteuid() != 0:
            raise Problem("后台命令由 systemd 管理。")
        if args.command == "watch":
            from .service import watch

            watch()
        else:
            from .driver import Driver

            return 0 if Driver().finish() else 1
        return 0
    config = read_config()
    iface = args.interface or config.interface
    with Network() as net:
        if args.command == "status":
            show_status(net.snapshot(iface, details=True), config)
        else:
            if args.uuid and args.command == "disconnect":
                raise Problem("disconnect 只接受网卡名，无需指定 UUID。")
            print(manual(net, args.command, iface, args.uuid))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ubuntu Wi-Fi 恢复助手 · NetworkManager")
    parser.add_argument("-V", "--version", action="version", version=__version__)
    parser.add_argument("-i", "--interface", help="无线网卡名，例如 wlp2s0")
    parser.add_argument("--uuid", default="", help="连接指定的已保存 Wi-Fi 配置")
    parser.add_argument(
        "command",
        nargs="?",
        default="status",
        choices=("status", "gui", "connect", "disconnect", "reconnect", "watch", "finish"),
        help="默认查看状态，watch 和 finish 供 systemd 使用",
    )
    args = parser.parse_args(argv)
    try:
        return cli(args)
    except (Problem, configparser.Error, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    except subprocess.TimeoutExpired:
        print("网络操作超时，请检查当前连接状态。", file=sys.stderr)
    except (ImportError, OSError) as exc:
        print("请检查安装依赖和系统服务：" + str(exc), file=sys.stderr)
    except Exception as exc:
        if not type(exc).__module__.startswith("dbus"):
            raise
        print("无法读取 NetworkManager，请检查系统 D-Bus 和 NetworkManager 服务。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
