"""Read a small root-managed INI file, without executing shell code."""

import re
from configparser import ConfigParser
from dataclasses import dataclass
from pathlib import Path

CONFIG = Path("/etc/wifi-recover.conf")
RUNTIME = Path("/run/wifi-recover")
IFNAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}")
MODULE = re.compile(r"[a-zA-Z0-9_]{1,63}")


class Problem(Exception):
    """A clear error suitable for the CLI, GUI or system journal."""


@dataclass(frozen=True)
class Config:
    interface: str = "auto"
    reload_module: str = "off"
    todesk_restart: bool = False

    @classmethod
    def read(cls, path=CONFIG):
        parser = ConfigParser(interpolation=None)
        with path.open(encoding="utf-8") as stream:
            parser.read_file(stream)
        if parser.sections() != ["wifi"] or parser.defaults():
            raise Problem("配置文件需要一个 [wifi] 段。")
        values = parser["wifi"]
        if set(values) - {"interface", "reload_module", "todesk_restart"}:
            raise Problem("配置文件中存在未知选项，请检查 /etc/wifi-recover.conf。")
        iface = values.get("interface", "auto")
        module = values.get("reload_module", "off")
        if not IFNAME.fullmatch(iface) or not MODULE.fullmatch(module):
            raise Problem("请检查网卡名和内核模块名。")
        if module != "off" and iface == "auto":
            raise Problem("重载驱动需要在配置中明确指定一张无线网卡。")
        return cls(iface, module, values.getboolean("todesk_restart", fallback=False))
