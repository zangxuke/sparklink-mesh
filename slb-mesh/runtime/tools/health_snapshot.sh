#!/usr/bin/env bash
set -u
STAMP="$(date +%Y%m%d_%H%M%S)"
NODE="$(cat /etc/slb-mesh/node_id 2>/dev/null || echo unknown)"
OUT="${1:-/var/log/slb-mesh/doctor_${NODE}_${STAMP}.txt}"
mkdir -p "$(dirname "$OUT")" 2>/dev/null || true
{
  echo "===== SLB DOCTOR ====="; date; echo "node=$NODE"
  echo "===== VERSION ====="; cat /opt/slb-mesh/VERSION 2>&1 || true
  echo "===== VENDOR ====="; slb-vendor-check 2>&1 || true
  echo "===== SERVICE ====="; systemctl status slb-mesh.service --no-pager -l 2>&1 || true
  echo "===== STATUS ====="; slbctl status-json 2>&1 || true
  echo "===== ADDR ====="; ip -br addr 2>&1 || true
  echo "===== ROUTE ====="; ip route 2>&1 || true
  echo "===== NEIGH ====="; ip neigh show dev vap0 2>&1 || true
  echo "===== IWPRIV ====="; iwpriv vap0 2>&1 || true
  echo "===== USERS ====="; iwpriv vap0 cfg "view_users" 2>&1 || true
  echo "===== RSSI ====="; iwpriv vap0 cfg "get_rssi" 2>&1 || true
  echo "===== MCS ====="; iwpriv vap0 alg "view_mcs" 2>&1 || true
  echo "===== IWCONFIG ====="; iwconfig vap0 2>&1 || true
  echo "===== PROCESSES ====="; pgrep -af 'uspd|slb_meshd' 2>&1 || true
  echo "===== USB POWER ====="
  for d in /sys/bus/usb/devices/*; do
    [[ -f "$d/idVendor" && -f "$d/idProduct" ]] || continue
    [[ "$(cat "$d/idVendor" 2>/dev/null)" == "12d1" && "$(cat "$d/idProduct" 2>/dev/null)" == "1443" ]] || continue
    echo "$d control=$(cat "$d/power/control" 2>/dev/null) autosuspend_delay_ms=$(cat "$d/power/autosuspend_delay_ms" 2>/dev/null)"
  done
  echo "===== RECENT EVENTS ====="; tail -n 120 /var/log/slb-mesh/events.jsonl 2>&1 || true
  echo "===== DMESG ====="; dmesg | grep -Ei 'gf61|vap0|GT0|hipriv|uspd|hisi|firmware|usb' | tail -n 300 || true
} | tee "$OUT"
echo "SLB doctor saved: $OUT"
