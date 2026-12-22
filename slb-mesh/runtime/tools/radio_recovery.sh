#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "请使用 sudo slb-radio-recover" >&2; exit 2; fi
echo "[1/4] stopping unified daemon"
systemctl stop slb-mesh.service 2>/dev/null || true
echo "[2/4] checking vendor data"
/opt/slb-mesh/tools/vendor_integrity.sh || { echo "Vendor data corrupt. Re-run the current r8 installer to restore the known-good baseline." >&2; exit 3; }
echo "[3/4] syncing disks"
sync
echo "[4/4] rebooting for a clean GF61 initialization; the stable runtime never performs runtime rmmod/insmod recovery"
sleep 2
reboot
