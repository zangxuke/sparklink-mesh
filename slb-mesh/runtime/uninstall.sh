#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "use sudo"; exit 2; }

# Stop the daemon before touching its runtime network state.
systemctl disable --now slb-mesh.service >/dev/null 2>&1 || true

# If this boot classified eth0 as P2P, return it to NetworkManager control.
if command -v nmcli >/dev/null 2>&1; then
  nmcli device set eth0 managed yes >/dev/null 2>&1 || true
fi

# Remove only the exact SLB point-to-point addresses; never flush DHCP/management.
for cidr in $(ip -4 -o addr show dev eth0 2>/dev/null | awk '{print $4}' | grep '^172\.20\.' || true); do
  ip addr del "$cidr" dev eth0 2>/dev/null || true
done

rm -f /etc/systemd/system/slb-mesh.service \
      /usr/local/bin/slbctl \
      /usr/local/bin/slb-topology-viewer \
      /usr/local/bin/slb-preflight \
      /usr/local/bin/slb-network-recover \
      /usr/local/bin/slb-radio-recover \
      /usr/local/bin/slb-vendor-check \
      /usr/local/bin/slb-doctor
rm -f /etc/NetworkManager/conf.d/90-slb-vap0-unmanaged.conf /etc/sysctl.d/90-slb-mesh.conf \
      /etc/udev/rules.d/90-slb-gf61-power.rules
systemctl daemon-reload
printf '统一工程已卸载；管理 eth0 地址未被清空；/var/backups/slb-mesh 下保留旧工程备份。\n'
