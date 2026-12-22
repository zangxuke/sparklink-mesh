#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "请使用 sudo: sudo slb-network-recover" >&2; exit 2; }
DEV="${1:-eth0}"
echo "[1/5] 停止 SLB Mesh，避免恢复期间重新写 $DEV"
systemctl stop slb-mesh.service >/dev/null 2>&1 || true

echo "[2/5] 让 NetworkManager 重新管理 $DEV"
nmcli device set "$DEV" managed yes || true

echo "[3/5] 删除本工程的 172.20.x 点到点地址（不清空其他地址）"
for cidr in $(ip -4 -o addr show dev "$DEV" 2>/dev/null | awk '{print $4}' | grep '^172\.20\.' || true); do
  ip addr del "$cidr" dev "$DEV" 2>/dev/null || true
done

echo "[4/5] 重新加载 NetworkManager；不会删除已有连接配置"
systemctl restart NetworkManager
sleep 3

CON="$(nmcli -t -f NAME,TYPE,DEVICE connection show | awk -F: -v d="$DEV" '$2=="802-3-ethernet" && ($3==d || $3==""){print $1; exit}')"
if [[ -n "$CON" ]]; then
  echo "[5/5] 尝试激活: $CON"
  nmcli connection up "$CON" ifname "$DEV" || true
else
  echo "[5/5] 未找到现成有线 profile；等待 NetworkManager 自动连接"
fi
sleep 5
ip -br addr show "$DEV" || true
ip route || true
echo "恢复完成。确认 SSH 正常后，再按需要 systemctl enable --now slb-mesh.service。"
