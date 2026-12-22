#!/bin/bash
# Isolated integration test. Only run on a disposable VM with no real radios.
set -euo pipefail
[[ ${WIFI_RECOVER_DISPOSABLE_VM:-} == yes && $EUID -eq 0 ]] || exit 2
if [[ -e /sys/module/mac80211_hwsim ]] || [[ -n $(iw dev) ]]; then
  echo "Refusing to modify an existing wireless configuration."
  exit 2
fi
export LC_ALL=C.UTF-8
work=$(mktemp -d)
cleanup() {
  if [[ -s "$work/pid" ]]; then kill "$(cat "$work/pid")" 2>/dev/null || true; fi
  nmcli connection delete wifi-recover-fixture >/dev/null 2>&1 || true
  modprobe -r mac80211_hwsim || true
  rm -f -- "$work/pid" "$work/ap.conf" "$work/ap.log"
  rmdir -- "$work" || true
}
trap cleanup EXIT
modprobe mac80211_hwsim radios=2
udevadm settle
mapfile -t nics < <(iw dev | awk '$1=="Interface"{print $2}')
[[ ${#nics[@]} == 2 ]]
ap=${nics[0]}
sta=${nics[1]}
for name in "$ap" "$sta"; do
  [[ "$(readlink -f "/sys/class/net/$name/device/driver/module")" == /sys/module/mac80211_hwsim ]]
done
echo "Simulated access point $ap / station $sta"
nmcli radio wifi on
nmcli device set "$ap" managed no
nmcli device set "$sta" managed yes
cat > "$work/ap.conf" <<EOF
interface=$ap
driver=nl80211
ssid=WiFiRecoverFixture
hw_mode=g
channel=1
EOF
hostapd -B -f "$work/ap.log" -P "$work/pid" "$work/ap.conf"
nmcli connection add type wifi con-name wifi-recover-fixture ifname "$sta" \
  ssid WiFiRecoverFixture ipv4.method manual ipv4.addresses 192.0.2.12/24 \
  ipv4.never-default yes ipv6.method disabled connection.autoconnect yes
for _ in {1..20}; do
  nmcli -t -f SSID device wifi list ifname "$sta" --rescan yes | grep -qx WiFiRecoverFixture && break
  sleep 1
done
nmcli -w 20 connection up wifi-recover-fixture ifname "$sta"
status() { wifi-recover -i "$sta" status; }
active() { nmcli -g GENERAL.CON-PATH device show "$sta"; }
assert_online() {
  status
  [[ "$(nmcli -g GENERAL.CONNECTION device show "$sta")" == wifi-recover-fixture ]]
  iw dev "$sta" link | grep -q 'SSID: WiFiRecoverFixture'
}
assert_online
initial=$(active)
wifi-recover -i "$sta" reconnect
assert_online
test "$(active)" != "$initial"
echo "Reactivation created a new active connection."
wifi-recover -i "$sta" disconnect
status
[[ -z $(active) || "$(active)" == -- ]]
wifi-recover -i "$sta" connect
assert_online
echo "Disconnect, connect and reconnect passed on $sta."
