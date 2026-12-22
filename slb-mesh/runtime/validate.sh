#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
python3 -m py_compile "$ROOT"/app/*.py "$ROOT"/tools/*.py
python3 "$ROOT/app/slb_meshd.py" --topology "$ROOT/config/topology.json" --node-id-file /dev/null --check-config
python3 -m unittest discover -s "$ROOT/tests" -v
python3 - "$ROOT/vendor/vendor_manifest.json" "$ROOT/vendor/reference" <<'BASELINEPY'
import hashlib,json,os,sys
m=json.load(open(sys.argv[1],encoding='utf-8'))
for n,s in m['files'].items():
    d=open(os.path.join(sys.argv[2],n),'rb').read(); assert len(d)==s['size']; assert hashlib.sha256(d).hexdigest()==s['sha256']
print('PACKAGED VENDOR BASELINE OK')
BASELINEPY
bash -n "$ROOT/vendor/load_gt_gext.sh"
bash -n "$ROOT/install.sh" "$ROOT/uninstall.sh" "$ROOT/tools/video_send_example.sh" "$ROOT/tools/video_receive_example.sh" "$ROOT/tools/network_recovery.sh" "$ROOT/tools/radio_recovery.sh" "$ROOT/tools/vendor_integrity.sh" "$ROOT/tools/board_preflight.sh" "$ROOT/tools/health_snapshot.sh"
echo "VALIDATION OK"
