#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP=/opt/slb-mesh/app/slb_meshd.py
NODE_FILE=/etc/slb-mesh/node_id
HELPER=/usr/local/libexec/slb-mesh/tt-release-g2-session
RETURN_CMD=/usr/local/sbin/tt-return-g1-clean
DROPIN_DIR=/etc/systemd/system/slb-mesh.service.d
DROPIN="$DROPIN_DIR/20-tt-g2-session-release-v12.conf"

[[ ${EUID:-$(id -u)} -eq 0 ]] || { echo 'ERROR: run with sudo' >&2; exit 1; }
[[ -f "$APP" && -f "$NODE_FILE" ]] || { echo 'ERROR: Mesh installation is incomplete' >&2; exit 2; }
[[ "$(tr -d '[:space:]' < "$NODE_FILE")" == Tt ]] || { echo 'ERROR: Tt only' >&2; exit 3; }
grep -q 'TT_G1_TO_G2_SCAN_INDEX_V10' "$APP" || {
  echo 'ERROR: verified v10 base is required' >&2; exit 4;
}
[[ -e /sys/hisys/hipriv_gt ]] || { echo 'ERROR: GF61 hipriv interface is absent' >&2; exit 5; }
[[ "$(pgrep -xc uspd || true)" == 1 ]] || { echo 'ERROR: exactly one uspd is required' >&2; exit 6; }
systemctl is-active --quiet slb-mesh.service || { echo 'ERROR: slb-mesh.service must be active' >&2; exit 7; }

install -d -m 0755 "$(dirname "$HELPER")" "$DROPIN_DIR"
install -m 0755 "$ROOT_DIR/tt-release-g2-session" "$HELPER"
install -m 0755 "$ROOT_DIR/tt-return-g1-clean" "$RETURN_CMD"
rm -f /etc/systemd/system/slb-mesh.service.d/20-tt-g2-session-release-v11.conf

cat >"$DROPIN" <<EOF
[Service]
# On a controlled service stop/restart/reboot, explicitly release a live Tt->G2
# association through down_vap so G2 does not retain the old Tt session.
# A leading '-' keeps shutdown safe even if the radio has already disappeared.
ExecStopPost=-$HELPER
TimeoutStopSec=5
EOF

systemctl daemon-reload
systemd-analyze verify slb-mesh.service >/dev/null

cat >/usr/local/sbin/uninstall-tt-g2-session-release-v12 <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
[[ "$(tr -d '[:space:]' </etc/slb-mesh/node_id 2>/dev/null)" == Tt ]] || { echo 'ERROR: Tt only' >&2; exit 2; }
rm -f /etc/systemd/system/slb-mesh.service.d/20-tt-g2-session-release-v12.conf
rm -f /usr/local/libexec/slb-mesh/tt-release-g2-session
rm -f /usr/local/sbin/tt-return-g1-clean
systemctl daemon-reload
echo 'PASS: v12 session-release add-on removed; v10 remains unchanged.'
EOF
chmod 0755 /usr/local/sbin/uninstall-tt-g2-session-release-v12

echo 'PASS: v12 down_vap G2 session-release protection installed.'
echo 'No reboot was performed and the current radio association was not touched.'
echo 'When Tt is on G2, return safely with: sudo tt-return-g1-clean'
