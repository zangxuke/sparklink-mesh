#!/usr/bin/env bash
set -euo pipefail
MANIFEST="/opt/slb-mesh/vendor/vendor_manifest.json"
[[ -f "$MANIFEST" ]] || { echo "manifest missing: $MANIFEST" >&2; exit 2; }
python3 - "$MANIFEST" <<'CHECKPY'
import hashlib,json,os,sys
m=json.load(open(sys.argv[1],encoding='utf-8')); fail=False
for name,spec in m['files'].items():
    path=spec['path']; expected=spec['sha256']; expected_size=int(spec['size'])
    if not os.path.isfile(path): print('FAIL',name,'missing',path); fail=True; continue
    h=hashlib.sha256(); size=0
    with open(path,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): size+=len(chunk); h.update(chunk)
    actual=h.hexdigest(); ok=(size==expected_size and actual==expected)
    print(('OK  ' if ok else 'FAIL'),name,'size=%d/%d'%(size,expected_size),'sha256='+actual); fail=fail or not ok
raise SystemExit(1 if fail else 0)
CHECKPY
