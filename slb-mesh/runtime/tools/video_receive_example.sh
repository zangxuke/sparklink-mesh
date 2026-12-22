#!/usr/bin/env bash
set -euo pipefail
command -v ffplay >/dev/null || { echo "需要 ffplay"; exit 2; }
# Tr's Mesh egress is 127.0.0.1:7000.  LubanCat Ubuntu images used in the
# field may not ship rockchip_dri.so, so force X11/software rendering instead
# of making the demo depend on Mesa/Rockchip GL acceleration.
export SDL_VIDEODRIVER="${SDL_VIDEODRIVER:-x11}"
export SDL_RENDER_DRIVER="${SDL_RENDER_DRIVER:-software}"
export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
exec ffplay -hide_banner -fflags nobuffer -flags low_delay -framedrop \
  -probesize 500000 -analyzeduration 1000000 \
  -window_title "SparkLink Mesh Live Video" \
  "udp://127.0.0.1:7000?fifo_size=1000000&overrun_nonfatal=1"
