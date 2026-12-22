#!/usr/bin/env bash
set -euo pipefail
INPUT="${1:-test.mp4}"
command -v ffmpeg >/dev/null || { echo "需要 ffmpeg"; exit 2; }
# 1316 = 7 * 188 byte MPEG-TS packets; suitable for UDP without IP fragmentation
# under normal MTU 1500.  Local UDP 7001 is the unified Mesh ingress on Tt.
exec ffmpeg -re -i "$INPUT" -an -c:v libx264 -preset ultrafast -tune zerolatency \
  -g 25 -keyint_min 25 -bf 0 -b:v 2M -maxrate 2M -bufsize 1M \
  -f mpegts "udp://127.0.0.1:7001?pkt_size=1316"
