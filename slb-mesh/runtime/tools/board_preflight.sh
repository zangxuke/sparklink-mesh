#!/usr/bin/env bash
set -u
echo "===== TIME ====="; date
echo "===== HOST ====="; hostname; uname -a
echo "===== USB ====="; lsusb | grep -E '12d1:1443|Huawei' || true
echo "===== DATA ====="; ls -l /data/load_gt.sh /data/load_gt_gext.sh /data/uspd /data/gt_gf61.ko /data/plat_gf61.ko /data/node_cfg 2>&1
echo "===== NODE ID ====="; cat /etc/slb-mesh/node_id 2>/dev/null || true
echo "===== NODE CFG ====="; cat /data/node_cfg 2>/dev/null || true
echo "===== IP ====="; ip -br addr
echo "===== VAP0 MAC ====="; cat /sys/class/net/vap0/address 2>/dev/null || true
echo "===== IWCONFIG ====="; iwconfig vap0 2>&1 || true
echo "===== IWPRIV CAPABILITIES ====="; iwpriv vap0 2>&1 || true
echo "===== SERVICE ====="; systemctl --no-pager --full status slb-mesh.service 2>&1 | head -50
echo "===== SLB STATUS ====="; slbctl status 2>&1 || true
echo "===== RSSI RAW ====="; iwpriv vap0 cfg "get_rssi" 2>&1 || true
echo "===== USERS ====="; iwpriv vap0 cfg "view_users" 2>&1 || true
echo "===== PROCESSES ====="; pgrep -af 'uspd|slb_meshd' || true

echo "===== VENDOR INTEGRITY ====="
if [[ -x /opt/slb-mesh/tools/vendor_integrity.sh ]]; then /opt/slb-mesh/tools/vendor_integrity.sh || true; fi
