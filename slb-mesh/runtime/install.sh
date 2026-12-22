#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOPOLOGY="$ROOT_DIR/config/topology.json"
NODE_ARG="${1:-}"
REBOOT=0
if [[ "${2:-}" == "--reboot" || "${1:-}" == "--reboot" ]]; then REBOOT=1; fi

if [[ $EUID -ne 0 ]]; then
  echo "请使用 sudo: sudo ./install.sh <Tt|G1|T1|G2|T2|G3|T3|Tr|auto> [--reboot]" >&2
  exit 2
fi
if [[ ! -f /data/load_gt.sh || ! -f /data/uspd ]]; then
  echo "ERROR: /data 星闪运行包不完整" >&2; exit 3
fi

if [[ -z "$NODE_ARG" || "$NODE_ARG" == "--reboot" ]]; then
  echo "Usage: sudo ./install.sh <Tt|G1|T1|G2|T2|G3|T3|Tr|auto> [--reboot]" >&2
  exit 2
fi

if [[ "$NODE_ARG" == "auto" ]]; then
  ETH_MAC="$(cat /sys/class/net/eth0/address 2>/dev/null | tr 'A-F' 'a-f' || true)"
  NODE_ARG="$(python3 - "$TOPOLOGY" "$ETH_MAC" <<'PY'
import json,sys
p=json.load(open(sys.argv[1],encoding='utf-8'))
print(p.get('hardware_aliases',{}).get(sys.argv[2].lower(),''))
PY
)"
  if [[ -z "$NODE_ARG" ]]; then echo "ERROR: 当前 eth0 MAC 未登记，老板卡请显式传 node_id" >&2; exit 4; fi
fi

python3 - "$TOPOLOGY" "$NODE_ARG" <<'PY'
import json,sys
p=json.load(open(sys.argv[1],encoding='utf-8'))
if sys.argv[2] not in p.get('nodes',{}):
    raise SystemExit('unknown node_id: '+sys.argv[2])
print('Installing node:',sys.argv[2])
PY

STAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP="/var/backups/slb-mesh/$STAMP"
mkdir -p "$BACKUP"
for p in /opt/slb-mesh /etc/slb-mesh; do
  [[ -e "$p" ]] && cp -a "$p" "$BACKUP/" || true
done
cp -a /etc/systemd/system/slb-*.service "$BACKUP/" 2>/dev/null || true
cp -a /usr/local/sbin/slb-* "$BACKUP/" 2>/dev/null || true
[[ -e /data/load_gt_unified.sh ]] && cp -a /data/load_gt_unified.sh "$BACKUP/" || true
[[ -e /data/load_gt_gext.sh ]] && cp -a /data/load_gt_gext.sh "$BACKUP/" || true
rm -f /data/load_gt_unified.sh

# Stop the current unified service first, then every legacy service that could
# race the replacement daemon.  This makes upgrades deterministic.
systemctl disable --now slb-mesh.service >/dev/null 2>&1 || true

for unit in slb-agent.service slb-relay.service slb-route-trace.service slb-routing.service \
            slb-route-watch.service slb-g1-route-watch.service slb-g2-route-watch.service; do
  systemctl disable --now "$unit" >/dev/null 2>&1 || true
done

rm -rf /opt/slb-mesh
mkdir -p /opt/slb-mesh /etc/slb-mesh /var/lib/slb-mesh /var/log/slb-mesh
cp -a "$ROOT_DIR/app" /opt/slb-mesh/
cp -a "$ROOT_DIR/tools" /opt/slb-mesh/
cp -a "$ROOT_DIR/docs" /opt/slb-mesh/
cp -a "$ROOT_DIR/vendor" /opt/slb-mesh/
cp -a "$ROOT_DIR/VERSION" /opt/slb-mesh/
cp -a "$TOPOLOGY" /etc/slb-mesh/topology.json
printf '%s\n' "$NODE_ARG" > /etc/slb-mesh/node_id
chmod 644 /etc/slb-mesh/topology.json /etc/slb-mesh/node_id

# Normalize the five vendor-critical files against the known-good baseline.
# Mismatches are backed up and repaired atomically before radio can start.
mkdir -p "$BACKUP/vendor-data"
MANIFEST="$ROOT_DIR/vendor/vendor_manifest.json"
python3 - "$MANIFEST" "$ROOT_DIR/vendor/reference" "$BACKUP/vendor-data" <<'VENDORPY'
import hashlib,json,os,shutil,sys
manifest=json.load(open(sys.argv[1],encoding='utf-8')); refdir=sys.argv[2]; backup=sys.argv[3]; os.makedirs(backup,exist_ok=True)
for name,spec in manifest['files'].items():
    target=spec['path']; ref=os.path.join(refdir,name); expected=spec['sha256']; size=int(spec['size'])
    data=open(ref,'rb').read()
    if len(data)!=size or hashlib.sha256(data).hexdigest()!=expected: raise SystemExit('packaged reference corrupt: '+name)
    actual_ok=False
    if os.path.isfile(target):
        cur=open(target,'rb').read(); actual_ok=(len(cur)==size and hashlib.sha256(cur).hexdigest()==expected); shutil.copy2(target,os.path.join(backup,name+'.before'))
    if actual_ok:
        print('[vendor] OK',name); continue
    print('[vendor] REPAIR',name)
    tmp=target+'.slbtmp'
    with open(tmp,'wb') as h: h.write(data); h.flush(); os.fsync(h.fileno())
    os.chmod(tmp,0o755 if name=='uspd' else 0o644); os.replace(tmp,target)
    final=open(target,'rb').read()
    if len(final)!=size or hashlib.sha256(final).hexdigest()!=expected: raise SystemExit('repair verification failed: '+name)
VENDORPY

# G nodes use the minimal G extension. T nodes always use original load_gt.sh.
install -m 755 "$ROOT_DIR/vendor/load_gt_gext.sh" /data/load_gt_gext.sh

# Keep vendor vap0 out of NetworkManager. eth0 is intentionally left alone;
# the daemon adds the point-to-point 172.20.x address without deleting DHCP.
mkdir -p /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/90-slb-vap0-unmanaged.conf <<'EOF'
[keyfile]
unmanaged-devices=interface-name:vap0
EOF

cat > /etc/sysctl.d/90-slb-mesh.conf <<'EOF'
net.ipv4.ip_forward=1
net.ipv4.conf.all.rp_filter=0
net.ipv4.conf.default.rp_filter=0
# Match the runtime's 4 MiB UDP socket request and keep bursty video/control
# traffic from being constrained by smaller kernel defaults.
net.core.rmem_max=4194304
net.core.wmem_max=4194304
net.core.netdev_max_backlog=4096
EOF
sysctl --system >/dev/null 2>&1 || true

# Prevent USB runtime autosuspend from silently parking the GF61 transport.
# This is preventive hardening, not a claim about the root cause of the G3 stall.
mkdir -p /etc/udev/rules.d
cat > /etc/udev/rules.d/90-slb-gf61-power.rules <<'EOF'
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="12d1", ATTR{idProduct}=="1443", TEST=="power/control", ATTR{power/control}="on"
EOF
udevadm control --reload-rules >/dev/null 2>&1 || true

# Node identity for vendor tooling; the selected vendor loader rewrites the same value.
PROFILE="$(python3 - "$TOPOLOGY" "$NODE_ARG" <<'PY'
import json,sys
p=json.load(open(sys.argv[1],encoding='utf-8'))
print(p['nodes'][sys.argv[2]]['profile'])
PY
)"
printf '%s\n' "$PROFILE" > /data/node_cfg

cp "$ROOT_DIR/systemd/slb-mesh.service" /etc/systemd/system/slb-mesh.service
chmod 644 /etc/systemd/system/slb-mesh.service
ln -sf /opt/slb-mesh/app/slbctl.py /usr/local/bin/slbctl
ln -sf /opt/slb-mesh/app/slb_topology_viewer.py /usr/local/bin/slb-topology-viewer
ln -sf /opt/slb-mesh/tools/board_preflight.sh /usr/local/bin/slb-preflight
ln -sf /opt/slb-mesh/tools/network_recovery.sh /usr/local/bin/slb-network-recover
ln -sf /opt/slb-mesh/tools/radio_recovery.sh /usr/local/bin/slb-radio-recover
ln -sf /opt/slb-mesh/tools/vendor_integrity.sh /usr/local/bin/slb-vendor-check
ln -sf /opt/slb-mesh/tools/health_snapshot.sh /usr/local/bin/slb-doctor
chmod +x /opt/slb-mesh/app/*.py /opt/slb-mesh/tools/*

# Tr receives a one-click desktop launcher for the real-time topology program.
if [[ "$NODE_ARG" == "Tr" && -d /home/cat/Desktop ]]; then
  cat > /home/cat/Desktop/SLB实时拓扑.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=SLB Mesh 实时拓扑
Comment=实时显示八板当前拓扑、RSSI和切换时延
Exec=/usr/local/bin/slb-topology-viewer
Terminal=true
Icon=utilities-system-monitor
Categories=Utility;
EOF
  chmod +x /home/cat/Desktop/SLB实时拓扑.desktop
  chown cat:cat /home/cat/Desktop/SLB实时拓扑.desktop 2>/dev/null || true
fi

systemctl daemon-reload
systemctl enable slb-mesh.service >/dev/null

# If vap0 belongs to another role, reboot is mandatory because the vendor
# driver has no verified in-place role reset.  If the caller already requested
# --reboot, do NOT briefly start the daemon first: that avoids any unnecessary
# network/radio changes immediately before reboot.
EXPECTED_IP="$(python3 - "$TOPOLOGY" "$NODE_ARG" <<'PY'
import json,sys
p=json.load(open(sys.argv[1],encoding='utf-8'))
print(p['nodes'][sys.argv[2]]['sparklink_ip'])
PY
)"
CURRENT_IP="$(ip -4 -o addr show dev vap0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1 || true)"
if [[ -n "$CURRENT_IP" && "$CURRENT_IP" != "$EXPECTED_IP" ]]; then
  echo "检测到当前 vap0=$CURRENT_IP，而 $NODE_ARG 需要 $EXPECTED_IP；必须重启后切换角色。"
  REBOOT=1
fi

echo "统一工程安装完成: node=$NODE_ARG profile=$PROFILE"
echo "备份目录: $BACKUP"
echo "状态命令: slbctl status"
echo "底层完整性: slb-vendor-check"
echo "现场健康快照: sudo slb-doctor"
echo "管理网恢复命令: sudo slb-network-recover"
if [[ "$NODE_ARG" == "Tr" ]]; then echo "拓扑程序: slb-topology-viewer"; fi

if [[ $REBOOT -eq 1 ]]; then
  echo "服务已启用但不会在重启前临时启动。3 秒后重启..."
  sleep 3
  reboot
else
  systemctl start slb-mesh.service
  echo "slb-mesh.service 已启动。eth0 管理地址保护策略已启用。"
fi
