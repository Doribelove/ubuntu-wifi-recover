#!/bin/sh
# Build in a disposable tree. Run as an ordinary user from any directory.
set -eu
cd "$(dirname "$0")/.."
version=$(/usr/bin/python3 -B -c 'from wifi_recover import __version__; print(__version__)')
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
install -d "$stage/DEBIAN" "$stage/usr/lib/wifi-recover/wifi_recover" \
  "$stage/usr/bin" "$stage/lib/systemd/system" "$stage/etc" \
  "$stage/usr/share/applications" "$stage/usr/share/icons/hicolor/scalable/apps" \
  "$stage/usr/share/doc/wifi-recover" dist
install -m 0644 wifi_recover/*.py "$stage/usr/lib/wifi-recover/wifi_recover/"
install -m 0755 packaging/wifi-recover "$stage/usr/bin/"
install -m 0644 packaging/wifi-recover.service "$stage/lib/systemd/system/"
install -m 0644 packaging/wifi-recover.conf "$stage/etc/"
install -m 0644 packaging/wifi-recover.desktop "$stage/usr/share/applications/"
install -m 0644 packaging/wifi-recover.svg "$stage/usr/share/icons/hicolor/scalable/apps/"
install -m 0644 README.md "$stage/usr/share/doc/wifi-recover/"
for script in postinst prerm postrm; do
    install -m 0755 "packaging/$script" "$stage/DEBIAN/"
done
printf '%s\n' /etc/wifi-recover.conf > "$stage/DEBIAN/conffiles"
cat > "$stage/DEBIAN/control" <<EOF
Package: wifi-recover
Version: $version
Architecture: all
Section: net
Priority: optional
Maintainer: YongQi Li <111175613+Doribelove@users.noreply.github.com>
Homepage: https://github.com/Doribelove/ubuntu-wifi-recover
Depends: python3 (>= 3.8), python3-dbus, python3-systemd, network-manager (>= 1.22), kmod, systemd (>= 245)
Recommends: python3-tk, pkexec | policykit-1
Description: Wi-Fi recovery for Ubuntu desktops and headless machines
 Manage saved NetworkManager connections, retry after unexpected outages,
 and optionally recover a dedicated PCI Wi-Fi driver or ToDesk service.
EOF
chmod 0755 "$stage"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || date +%s)}"
dpkg-deb --root-owner-group -Zxz --build "$stage" "dist/wifi-recover_${version}_all.deb"
(cd dist && sha256sum "wifi-recover_${version}_all.deb" > SHA256SUMS)
