# Wi-Fi 恢复助手 · Ubuntu Wi-Fi Recover

给 Ubuntu 桌面、Jetson 和无人值守的 Linux 设备用的 Wi-Fi 小工具。桌面窗口可以选择网卡、断开、连接或重新连接。后台服务在 Wi-Fi 意外掉线后重试，反复出现 WPA 握手失败时，还可以重载指定的独立 PCI 无线网卡驱动。

[下载安装包](https://github.com/Doribelove/ubuntu-wifi-recover/releases/latest) · [自动恢复条件](#什么时候会自动恢复) · [AGX 实测](#在-jetson-agx-orin-上遇到的问题) · [源码与测试](#从源码构建)

![Wi-Fi 恢复助手的 Ubuntu 窗口，展示示例网络 Studio、网卡、断开和重新连接按钮以及后台恢复状态](docs/preview.png)

## 安装与使用

适用于使用 NetworkManager 和 systemd 的 Ubuntu，推荐 22.04 或 24.04。软件包使用系统 Python 3，架构为 `all`，可在 amd64 和 arm64 上安装。先在系统网络设置里成功连接一次目标 Wi-Fi，并为它打开自动连接。

从 [Releases](https://github.com/Doribelove/ubuntu-wifi-recover/releases/latest) 下载 `wifi-recover_1.0.0_all.deb`，在下载目录打开终端执行下面两行。

```bash
sudo apt install ./wifi-recover_1.0.0_all.deb
wifi-recover gui
```

也可以从应用菜单打开 **Wi-Fi 恢复助手**。安装后不会主动切换网络。需要后台值守时，在窗口里点击 **开启服务**，按系统提示完成管理员授权。关闭窗口后服务继续运行。

| 你想做什么 | 窗口操作 | 终端命令 |
| --- | --- | --- |
| 看网卡、已保存连接、驱动、服务状态 | 刷新 | `wifi-recover status` |
| 主动断开并保持离线 | 断开 | `wifi-recover disconnect` |
| 连回可用的已保存网络 | 连接 | `wifi-recover connect` |
| 让当前 Wi-Fi 重新认证 | 重新连接 | `wifi-recover reconnect` |
| 开启掉线恢复和开机自启 | 开启服务 | `sudo systemctl enable --now wifi-recover` |
| 停止后台恢复并取消自启 | 关闭服务 | `sudo systemctl disable --now wifi-recover` |

**通过 SSH 或 ToDesk 操作时，请优先用 `reconnect`。** 它把原配置的重新激活请求一次性交给 NetworkManager，远程窗口可能短暂中断。`disconnect` 会暂停设备自动连接，如果远程访问只靠这张网卡，断开后需要在本机或通过备用链路连接回来。

在无桌面的设备上可以执行 `sudo apt install --no-install-recommends ./wifi-recover_1.0.0_all.deb`，使用命令行和 systemd。图形界面需要 `python3-tk`，从窗口管理服务需要 `pkexec` 和桌面授权代理。

### 多张无线网卡

用 `nmcli device status` 确认网卡名。有多张网卡时，手动操作需要指定一张。后台服务的网卡单独写入配置文件。

```bash
wifi-recover -i wlp2s0 status
wifi-recover -i wlp2s0 reconnect
# 将下面的 UUID 换成 status 显示的某个已保存连接的 UUID
wifi-recover -i wlp2s0 connect --uuid 11111111-2222-4333-8444-555555555555
```

### 什么时候会自动恢复

后台每 15 秒检查一次无线连接。它读取 NetworkManager 的设备状态，Wi-Fi 仍然连接时，外网或 DNS 暂时不可用不会触发驱动重载。

1. **先等 45 秒。** 给 NetworkManager 留出自行恢复的时间。手动断开、关闭无线开关、热点模式和未托管的设备都会暂停处理。
2. **尝试已保存的网络。** 只选最近 90 秒扫描到、曾成功连接且允许自动连接的配置。优先级相同时选最近成功的配置。没有合适的热点时只请求扫描。普通重试至少间隔 45 秒，连续尝试两次后延长到 120 秒。
3. **可选的驱动重载。** 持续离线至少 120 秒，已经执行过普通重连，并在本次故障最近 5 分钟内记录到同一接口至少两次四次握手失败，才进入驱动检查。两次重载至少间隔 10 分钟。记录来自 `wpa_supplicant.service` 的本次启动日志。
4. **可选的 ToDesk 联动。** 长时间掉线恢复后，等连接稳定 15 秒，再向运行中的 `todeskd.service` 发送一次重启请求。如果已有 `todesk-network-watch.service` 在运行，就交给它处理。此项不会安装 ToDesk，也不会启动用户主动停止的服务。

重新连接使用系统已保存的配置 UUID。程序不请求 Wi-Fi 密码，不改动全局无线开关，不重启 NetworkManager。

### 开启驱动重载或 ToDesk 联动

先运行 `wifi-recover status` 核对网卡名和模块名，再执行 `sudoedit /etc/wifi-recover.conf`。默认配置如下。

```ini
[wifi]
interface = auto
reload_module = off
todesk_restart = no
```

例如，网卡为 `wlan0`、驱动为 `rtl8822ce` 的设备可以使用下面的设置。其他设备请使用自己系统显示的名称。只需要普通重连时保留 `reload_module = off`。

```ini
[wifi]
interface = wlan0
reload_module = rtl8822ce
todesk_restart = yes
```

```bash
sudo systemctl enable --now wifi-recover
sudo systemctl restart wifi-recover
systemctl status wifi-recover --no-pager
journalctl -u wifi-recover -b -n 50 --no-pager
```

重载要求显式绑定网卡和模块。程序检查 PCI 设备、驱动占用、模块文件及当前内核版本，确认模块只绑定这一张卡、该卡只有一个接口，且链路没有恢复。模块正忙、由多设备共用、内建于内核或属于 USB 网卡时跳过重载。重载前会在 `/run/wifi-recover` 记录待恢复的模块，服务被中断时会尝试补回。

如果设备已有旧版 `agx-wifi-recover.service`，可以只安装桌面工具并沿用旧服务。决定切换时，在备用连接可用的情况下先执行 `sudo systemctl disable --now agx-wifi-recover`，再启动新服务，避免两套逻辑同时接管网卡。

## 在 Jetson AGX Orin 上遇到的问题

AGX 还开着机，ToDesk 却一直离线。接上网线查看日志，能看到热点，连接时却反复出现这一行。

```text
WPA: 4-Way Handshake failed
```

在这块使用 `rtl8822ce` 的板子上，普通重连没有恢复，重新加载无线驱动后就能用原来的配置连上。这段经历决定了程序的处理顺序，先试普通重连，拿到重复握手失败的证据再考虑动驱动。

下面是原版 AGX 恢复脚本与板上 ToDesk 监控服务的一次实机测试。通过临时丢弃本机无线认证报文复现故障，网线只用于观察。短断线那一轮约 10 秒恢复，网卡驱动保持加载。持续故障那一轮记录到以下时间点。

| 从断线开始 | 观察到的事件 |
| --- | --- |
| 0 秒 | 无线断开，随后连续出现握手失败 |
| 51 秒 | 普通重连仍然失败 |
| 2 分 26 秒 | 后台服务卸载无线驱动 |
| 2 分 28 秒 | 驱动重新加载，网卡接口编号从 9 变成 10 |
| 3 分 17 秒 | Wi-Fi 连接成功，重新取得 IP |
| 3 分 41 秒 | ToDesk 通过服务器认证，后续心跳正常 |
| 3 分 56 秒 | ToDesk 图形界面恢复 |

过程中没有手动重连，备用恢复脚本也没有触发。ToDesk 重新上线后，原来的控制窗口可能需要再点一次连接。

## 从源码构建

```bash
git clone https://github.com/Doribelove/ubuntu-wifi-recover.git
cd ubuntu-wifi-recover
sudo apt install python3 python3-tk python3-dbus python3-systemd dpkg-dev xvfb xauth
xvfb-run -a /usr/bin/python3 -B -m unittest discover -v
sh packaging/build-deb.sh
sudo apt install ./dist/wifi-recover_1.0.0_all.deb
```

测试使用模拟设备、临时 sysfs 目录和虚拟桌面，不操作真实网卡。恢复决策在 [policy.py](wifi_recover/policy.py)，NetworkManager 交互在 [network.py](wifi_recover/network.py)，驱动检查在 [driver.py](wifi_recover/driver.py)，界面在 [gui.py](wifi_recover/gui.py)。

### 卸载

执行 `sudo apt remove wifi-recover` 停止服务并卸载程序。需要一并删除程序配置时执行 `sudo apt purge wifi-recover`。系统中原先保存的 Wi-Fi 配置保持不变。

### 相关接口

- [NetworkManager 设备状态与自动连接](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Device.html)
- [nmcli 连接和断开命令](https://networkmanager.dev/docs/api/latest/nmcli.html)
- [Wi-Fi 扫描与时间戳](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Device.Wireless.html) 和 [热点最近可见时间](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.AccessPoint.html)
- [读取已保存的非机密连接设置](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Settings.Connection.html)
