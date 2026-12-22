#!/usr/bin/env bash
set -euo pipefail

APP=/opt/slb-mesh/app/slb_meshd.py
CFG=/etc/slb-mesh/topology.json
NODE_FILE=/etc/slb-mesh/node_id
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAMP="$(date +%Y%m%d_%H%M%S)"

[[ ${EUID:-$(id -u)} -eq 0 ]] || { echo 'ERROR: run with sudo' >&2; exit 1; }
for path in "$APP" "$CFG" "$NODE_FILE"; do
  [[ -f "$path" ]] || { echo "ERROR: missing $path" >&2; exit 2; }
done
[[ "$(tr -d '[:space:]' < "$NODE_FILE")" == Tt ]] || { echo 'ERROR: Tt only' >&2; exit 3; }
[[ "$(pgrep -xc uspd || true)" == 1 ]] || { echo 'ERROR: install requires exactly one uspd' >&2; exit 4; }
systemctl is-active --quiet slb-mesh.service || { echo 'ERROR: slb-mesh.service must be active' >&2; exit 5; }
STATUS="$(timeout 3 slbctl status 2>/dev/null || true)"
printf '%s\n' "$STATUS" | grep -Eq '(^|[[:space:]])active_g=G1([[:space:]]|$)' || {
  echo 'ERROR: install only from the initial Tt->G1 connected state' >&2; exit 6;
}
USERS="$(timeout 2 iwpriv vap0 cfg 'view_users' 2>/dev/null || true)"
printf '%s\n' "$USERS" | grep -q '\[SUCC\]' &&
  printf '%s\n' "$USERS" | grep -q 'user_num\[1\]' || {
  echo 'ERROR: Tt does not have exactly one current radio user' >&2; exit 7;
}
grep -q 'TT_G1_TO_G2_SCAN_INDEX_V10' "$APP" && { echo 'ERROR: v10 already installed' >&2; exit 8; }

APP_BAK="${APP}.bak_tt_g2_v10_${STAMP}"
CFG_BAK="${CFG}.bak_tt_g2_v10_${STAMP}"
cp -a "$APP" "$APP_BAK"
cp -a "$CFG" "$CFG_BAK"

restore_backup() {
  trap - ERR
  cp -a "$APP_BAK" "$APP"
  cp -a "$CFG_BAK" "$CFG"
}
trap 'echo "ERROR: installation failed; restoring exact pre-v10 files" >&2; restore_backup' ERR

python3 "$ROOT_DIR/patch_runtime.py" "$APP" "$CFG"
python3 -m py_compile "$APP"
python3 -m json.tool "$CFG" >/dev/null
grep -q 'TT_G1_TO_G2_SCAN_INDEX_V10' "$APP"
grep -q '"tt_g1_to_g2_scan_index_v10"' "$CFG"

ROLLBACK=/usr/local/sbin/rollback-tt-g2-v10
cat > "$ROLLBACK" <<EOF
#!/usr/bin/env bash
set -euo pipefail
[[ "\$(tr -d '[:space:]' < '$NODE_FILE')" == Tt ]] || { echo 'ERROR: Tt only' >&2; exit 2; }
python3 -m py_compile '$APP_BAK'
python3 -m json.tool '$CFG_BAK' >/dev/null
grep -q 'TT_BIDIRECTIONAL_FAILOVER_V3' '$APP_BAK'
! grep -q 'TT_G1_TO_G2_SCAN_INDEX_V10' '$APP_BAK'
stamp="\$(date +%Y%m%d_%H%M%S)"
cp -a '$APP' "${APP}.failed_v10_\${stamp}"
cp -a '$CFG' "${CFG}.failed_v10_\${stamp}"
cp -a '$APP_BAK' "${APP}.restore_tmp"
cp -a '$CFG_BAK' "${CFG}.restore_tmp"
mv -f "${APP}.restore_tmp" '$APP'
mv -f "${CFG}.restore_tmp" '$CFG'
python3 -m py_compile '$APP'
python3 -m json.tool '$CFG' >/dev/null
echo 'PASS: exact pre-v10 files restored; reboot Tt once.'
EOF
chmod 0755 "$ROLLBACK"
trap - ERR

echo 'PASS: Tt G1->G2 v10 installed on disk.'
echo "Backup app: $APP_BAK"
echo "Backup cfg: $CFG_BAK"
echo 'Activation requires one Tt reboot; no other node is touched.'
