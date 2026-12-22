# -*- coding: utf-8 -*-
"""
星闪 SLE Mesh 五板 · 实时演示看板（服务端）

作用：
  1. 同时读取 Tt / B1 / B2 / B3 / Tr 五块板的串口日志；
  2. 提供 http://127.0.0.1:8766/ 实时看板页面（拓扑路径、收包统计、切换记录、原始事件）；
  3. 现场两个故障场景全部为真实物理操作：遮挡 B1↔B3（RSSI 低 → B1 改走 B2 备份）、拔掉 B1（监督超时 → Tt 改连 B2）；
     页面只保留“开始/停止发流”“清空”。

用法：
  python mesh_dashboard.py
  python mesh_dashboard.py --tt COM20 --b1 COM11 --b2 COM14 --b3 COM5 --tr COM21 --port 8766
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import serial

ROLES = ["Tt", "B1", "B2", "B3", "Tr"]
DEFAULT_PORTS = {"Tt": "COM20", "B1": "COM11", "B2": "COM14", "B3": "COM5", "Tr": "COM21"}


# ---------- 串口自动识别（插拔后 COM 号会变，按板子自己的日志认人） ----------
def list_serial_candidates():
    """列出所有疑似 CH340 USB 串口的设备名"""
    out = []
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            desc = (p.description or "") + " " + (p.hwid or "")
            if ("CH340" in desc) or ("USB-SERIAL" in desc) or ("1A86" in desc):
                out.append(p.device)
    except Exception:
        pass
    return out


def sniff_role(dev, dur=2.6):
    """短听一段时间串口日志，识别这块板是谁：Tt / B1 / B2 / B3；静默的 Tr 返回 None
    优先用 [PORT] stat nX 判身份；等不到就用 [RSSI] 行里读到的对端尾巴区分：
      Tt: "[RSSI] conn:" 格式；B1: 同时读 ...63 和 ...64；B2: 只读 ...64；B3: 只读 ...65"""
    role = None
    tails = set()
    try:
        s = serial.Serial(dev, 115200, timeout=0.1)
    except Exception:
        return None
    buf = ""
    end = time.time() + dur
    try:
        while time.time() < end:
            n = s.in_waiting
            if n:
                buf += s.read(n).decode("utf-8", "ignore")
                if "[PORT] stat n1:" in buf:
                    role = "B1"
                    break
                if "[PORT] stat n2:" in buf:
                    role = "B2"
                    break
                if "[PORT] stat n3:" in buf:
                    role = "B3"
                    break
                if "[RSSI] conn:" in buf:
                    role = "Tt"
                    break
                for m in re.finditer(r"\[RSSI\][^\r\n]*?\.\.\.([0-9a-fA-F]{2})", buf):
                    tails.add(m.group(1).lower())
            else:
                time.sleep(0.03)
    except Exception:
        pass
    finally:
        try:
            s.close()
        except Exception:
            pass
    if role is None and tails:
        if "65" in tails:
            role = "B3"
        elif "63" in tails:
            role = "B1"
        elif "64" in tails:
            role = "B2"
    return role


def autodetect_ports(known=None):
    """识别当前在线的板子。known 里已有明确映射的角色不参与；剩余的静默口作为 Tr。"""
    known = dict(known or {})
    cands = [d for d in list_serial_candidates() if d not in known.values()]
    found = dict(known)
    for dev in cands:
        r = sniff_role(dev)
        if r in ("Tt", "B1", "B2", "B3") and r not in found:
            found[r] = dev
    left = [d for d in cands if d not in found.values()]
    if "Tr" not in found and "Tr" not in known and len(left) == 1:
        found["Tr"] = left[0]
    return found, left

SEND_PERIOD = 0.10          # 10 包/秒
RX_RE = re.compile(r"recv \d+ bytes from client: S(\d{3})")
FWD_BACKUP_RE = re.compile(r"\[FWD\] in=([0-9a-fA-F]{2}) primary down, use backup ([0-9a-fA-F]{2})")
FWD_OUT_RE = re.compile(r"\[FWD\] in=([0-9a-fA-F]{2}) out=([0-9a-fA-F]{2})")

PATH_INFO = {
    "unknown": {"title": "等待数据…", "nodes": []},
    "primary": {"title": "正常两跳 · 主路径", "nodes": ["Tt", "B1", "B3", "Tr"]},
    "mid": {"title": "B1→B3 中继失效 · 经 B2 绕行", "nodes": ["Tt", "B1", "B2", "B3", "Tr"]},
    "b1down": {"title": "B1 整机消失 · Tt 直连 B2", "nodes": ["Tt", "B2", "B3", "Tr"]},
}


class State(object):
    def __init__(self, ports, auto_mode=False):
        self.lock = threading.RLock()
        self.auto_mode = auto_mode
        self._ev_cd = {}
        self.t0 = time.time()
        self.ports = {r: ports.get(r) for r in ROLES}
        self.ser = {}
        self.open = {r: False for r in ROLES}
        self.lines = {r: 0 for r in ROLES}
        self.last_seen = {r: 0.0 for r in ROLES}

        # 发流
        self.stream_on = False
        self.sent = 0
        self.seq = 0
        self.stream_started = 0.0

        # Tr 收包
        self.recv = 0
        self.lost = 0
        self.arrivals = deque(maxlen=500)      # (seq, t)
        self.gaps = deque(maxlen=600)          # (t, gap_s, missing)
        self._last_arr = None

        # 路径
        self.path = "unknown"
        self.path_t = 0.0

        # 事件 / 原始日志
        self.events = deque(maxlen=300)        # dict(t, role, text, kind)

        # 切换卡片
        self.card = None
        self.last_disc_t = 0.0
        self._mid_armed_t = None      # 遮挡导致改走 B2 时打点，等下一个 Tr 包算业务中断
        self._last_mid_t = 0.0        # 最近一次进入中继失效绕行的时间
        self._dead64_t = 0.0

    # ---------- 工具 ----------
    def ts(self, t=None):
        t = time.time() if t is None else t
        lt = time.localtime(t)
        return "%02d:%02d:%02d.%03d" % (lt.tm_hour, lt.tm_min, lt.tm_sec, int((t % 1) * 1000))

    def add_event(self, role, text, kind="info", t=None):
        t = time.time() if t is None else t
        text = text.strip()
        if len(text) > 150:
            text = text[:150] + "…"
        # 连续重复的丢包日志限流，避免刷屏把切换记录挤掉
        if ("[FWD] drop" in text) or ("no in-port" in text) or ("[FWD] no exit" in text):
            key = (role, "drop")
            if t - self._ev_cd.get(key, 0.0) < 1.5:
                return
            self._ev_cd[key] = t
        self.events.append({"t": self.ts(t), "traw": t, "role": role, "text": text, "kind": kind})

    def set_path(self, key, t=None):
        """更新当前路径，返回是否发生了变化"""
        if key not in PATH_INFO:
            return False
        with self.lock:
            if self.path != key:
                self.path = key
                self.path_t = time.time() if t is None else t
                return True
            return False

    # ---------- 串口 ----------
    def open_ports(self):
        for r in ROLES:
            p = self.ports[r]
            if not p:
                print("[WARN] %s 尚未分配串口（后台自动识别中）" % r, flush=True)
                continue
            try:
                s = serial.Serial(p, 115200, timeout=0.05)
                self.ser[r] = s
                with self.lock:
                    self.open[r] = True
                print("[OK] %s 打开 %s" % (r, p), flush=True)
            except Exception as e:
                print("[WARN] %s 打开 %s 失败: %s（后台每 3 秒重试）" % (r, p, e), flush=True)
        for r in ROLES:
            threading.Thread(target=self._reader_loop, args=(r,), daemon=True).start()
        threading.Thread(target=self._sender_loop, daemon=True).start()
        if self.auto_mode:
            threading.Thread(target=self._hotplug_loop, daemon=True).start()

    def _hotplug_loop(self):
        """某个角色的串口掉线且原 COM 口消失时，在剩余 CH340 口里按日志重新认领"""
        while True:
            time.sleep(2.5)
            try:
                closed = [r for r in ROLES if not self.open.get(r)]
                if not closed:
                    continue
                cands = list_serial_candidates()
                used = {self.ports[r] for r in ROLES if self.open.get(r) and self.ports.get(r)}
                free = [d for d in cands if d not in used]
                if not free:
                    continue
                for role in closed:
                    cur = self.ports.get(role)
                    for dev in list(free):
                        if dev == cur:
                            continue
                        r = sniff_role(dev, 1.8)
                        if role == "Tr":
                            if r is None and len([x for x in ROLES if not self.open.get(x)]) == 1:
                                self.ports["Tr"] = dev
                                print("[AUTO] Tr -> %s" % dev, flush=True)
                                free.remove(dev)
                                break
                        elif r == role:
                            self.ports[role] = dev
                            print("[AUTO] %s -> %s" % (role, dev), flush=True)
                            free.remove(dev)
                            break
            except Exception:
                pass

    def _on_role_lost(self, role, t):
        self.add_event(role, "[看板] %s 串口掉线（板卡被拔出或断电）" % role, "disc", t)
        if role == "B1":
            self.set_path("b1down", t)
            if self.stream_on:
                self.card = {"at": self.ts(t), "traw": t,
                             "title": "B1 整机消失 · Tt 改走 B2",
                             "detail": "等待 Tr 侧收包统计…", "kind": "b1down"}

    def _reader_loop(self, role):
        while True:
            s = self.ser.get(role)
            if s is None:
                time.sleep(3.0)
                p = self.ports.get(role)
                if not p:
                    continue
                try:
                    s = serial.Serial(p, 115200, timeout=0.05)
                    self.ser[role] = s
                    was_closed = not self.open.get(role)
                    with self.lock:
                        self.open[role] = True
                    print("[OK] %s 重新打开 %s" % (role, p), flush=True)
                    if was_closed and self.lines.get(role, 0) > 0:
                        self.add_event(role, "[看板] %s 串口恢复（%s）" % (role, p), "info", time.time())
                except Exception:
                    continue
            try:
                raw = s.readline()
            except Exception:
                with self.lock:
                    self.open[role] = False
                try:
                    s.close()
                except Exception:
                    pass
                self.ser[role] = None
                print("[WARN] %s 串口断开，重试中" % role, flush=True)
                try:
                    self._on_role_lost(role, time.time())
                except Exception:
                    pass
                time.sleep(2.0)
                continue
            if not raw:
                continue
            line = raw.decode("utf-8", "ignore").rstrip("\r\n")
            if not line:
                continue
            with self.lock:
                self.lines[role] += 1
                self.last_seen[role] = time.time()
            try:
                self._feed(role, line, time.time())
            except Exception:
                pass

    def _sender_loop(self):
        next_t = time.time()
        while True:
            now = time.time()
            if not self.stream_on:
                next_t = now + SEND_PERIOD
                time.sleep(0.01)
                continue
            if now >= next_t:
                next_t += SEND_PERIOD
                if now - next_t > 0.5:
                    next_t = now + SEND_PERIOD
                s = self.ser.get("Tt")
                if s is not None:
                    payload = ("0S%03d" % (self.seq % 1000)).encode()
                    try:
                        s.write(payload)
                        with self.lock:
                            self.seq += 1
                            self.sent += 1
                    except Exception:
                        pass
            time.sleep(0.005)

    # ---------- 日志解析 ----------
    def _feed(self, role, line, t):
        with self.lock:
            if role == "Tr":
                m = RX_RE.search(line)
                if m:
                    self._on_rx(int(m.group(1)), t)
                    return

            if "[RSSI]" in line or "SYS INFO" in line or "write cfm" in line:
                return

            short = re.sub(r"\s+", " ", line).strip()

            m = FWD_BACKUP_RE.search(line)
            if m:
                in_tail, bk = m.group(1).lower(), m.group(2).lower()
                if role == "B1" and in_tail == "61" and bk == "63":
                    was = self.path
                    if self.set_path("mid", t):
                        self.add_event(role, short, "cut", t)
                        if was == "primary":
                            self._on_mid_cut(t)
                elif role == "B2" and in_tail == "62":
                    was = self.path
                    if self.set_path("mid", t):
                        self.add_event(role, short, "cut", t)
                        if was == "primary":
                            self._on_mid_cut(t)
                return

            m = FWD_OUT_RE.search(line)
            if m:
                in_tail, out_tail = m.group(1).lower(), m.group(2).lower()
                key = None
                if role == "B1" and in_tail == "61":
                    if out_tail == "64":
                        key = "primary"
                    elif out_tail == "63":
                        key = "mid"
                elif role == "B2" and in_tail == "61":
                    key = "b1down"      # Tt 直接发给 B2
                elif role == "B2" and in_tail == "62":
                    key = "mid"         # B1 把包转给 B2
                was = self.path
                if key and self.set_path(key, t):
                    if key == "primary":
                        self.add_event(role, short, "info", t)
                    else:
                        self.add_event(role, short, "cut", t)
                        if key == "mid" and was == "primary":
                            self._on_mid_cut(t)
                return

            if "[TEST]" in line:
                self.add_event(role, short, "info", t)
                return

            if "disc_reason" in line and "conn_state:0x2" in line:
                self.add_event(role, short, "disc", t)
                if role == "Tt":
                    self.last_disc_t = t
                return

            if "[FAST]" in line:
                self.add_event(role, short, "warn", t)
                if role == "B1" and "...64" in line and "dead" in line:
                    self._dead64_t = t
                return

            if "[PORT] down" in line or " server up " in line or " client up " in line:
                self.add_event(role, short, "warn" if "down" in line else "info", t)
                return

            if "no in-port" in line or ("[FWD] drop" in line):
                self.add_event(role, short, "warn", t)
                return

    def _on_rx(self, seq, t):
        self.recv += 1
        prev = self._last_arr
        self._last_arr = (seq, t)
        self.arrivals.append((seq, t))
        if prev is not None:
            pseq, pt = prev
            gap = t - pt
            missing = (seq - pseq - 1) % 1000
            if seq == pseq:
                missing = 0
            self.gaps.append((t, gap, missing))
            if missing > 0:
                self.lost += missing
            # 业务中断（有丢包或间隔超过 300ms）→ 切换卡片
            if missing >= 1 or gap > 0.30:
                b1_gone = (t - self.last_disc_t) < 3.0 or self.path == "b1down"
                if b1_gone:
                    title = "B1 整机消失 · Tt 改走 B2"
                elif self.path == "mid" or (t - self._last_mid_t) < 6.0:
                    title = "中继失效 · B1→B3 链路受阻"
                else:
                    title = "业务中断事件"
                self.card = {
                    "at": self.ts(t), "traw": t,
                    "title": title,
                    "detail": "业务中断 %.0f ms · 丢 %d 包" % (gap * 1000, missing),
                    "kind": "b1down" if b1_gone else "gap",
                }
            # 遮挡中继后的第一个到达包：用这一跳的真实间隔作为业务中断时间
            if self._mid_armed_t is not None and t >= self._mid_armed_t:
                gap_ms = gap * 1000
                detail = ("业务中断 %.0f ms · 丢 %d 包" % (gap_ms, missing)) if missing > 0 \
                    else ("业务中断 %.0f ms · 零丢包" % gap_ms)
                self.card = {
                    "at": self.ts(t), "traw": t,
                    "title": "中继失效 · B1→B3 链路受阻",
                    "detail": detail,
                    "kind": "mid",
                }
                self._mid_armed_t = None

    def _on_mid_cut(self, t):
        """B1 因 B1→B3 链路受阻改走 B2 备份：先占位，等下一个 Tr 包补齐中断毫秒数"""
        if self._mid_armed_t is not None:
            return
        self._mid_armed_t = t
        self._last_mid_t = t
        self.card = {"at": self.ts(t), "traw": t,
                     "title": "中继失效 · B1→B3 链路受阻",
                     "detail": "已改走备份 B2，等待业务流统计…",
                     "kind": "mid"}

    # ---------- 对外操作 ----------
    def start_stream(self):
        with self.lock:
            self.stream_on = True
            self.seq = 0
            self.sent = 0
            self.recv = 0
            self.lost = 0
            self.arrivals.clear()
            self.gaps.clear()
            self._last_arr = None
            self.stream_started = time.time()

    def stop_stream(self):
        with self.lock:
            self.stream_on = False

    def reset(self):
        with self.lock:
            if self.stream_on:
                self.start_stream()
            else:
                self.arrivals.clear()
                self.gaps.clear()
                self._last_arr = None
                self.sent = 0
                self.recv = 0
                self.lost = 0
            self.events.clear()
            self.card = None
            self._mid_armed_t = None
            self._last_mid_t = 0.0

    # ---------- 状态快照 ----------
    def snapshot(self):
        now = time.time()
        with self.lock:
            # 最近 60 秒最大间隔
            max60 = 0.0
            for (gt, ggap, gmiss) in self.gaps:
                if now - gt <= 60.0 and ggap > max60:
                    max60 = ggap
            # 最近 100 包的到达间隔（seq, gap_ms, 缺失包数）
            arrs = list(self.arrivals)
            chart = []
            prev = None
            for (sq, at) in arrs[-110:]:
                if prev is not None:
                    miss = (sq - prev[0] - 1) % 1000
                    chart.append({"seq": sq, "gap": round((at - prev[1]) * 1000, 1), "miss": miss})
                prev = (sq, at)

            evs = list(self.events)[-60:]
            for e in evs:
                e.pop("traw", None)
            card = dict(self.card) if self.card else None
            if card:
                card.pop("traw", None)
            dur = (now - self.stream_started) if self.stream_on else 0.0
            return {
                "now": self.ts(now),
                "ports": {r: {"port": self.ports[r] or "-", "open": self.open[r],
                              "age": round(now - self.last_seen[r], 1) if self.last_seen[r] else None}
                          for r in ROLES},
                "stream": {"on": self.stream_on, "sent": self.sent, "recv": self.recv,
                           "lost": self.lost, "dur": round(dur, 1)},
                "path": {"key": self.path, "title": PATH_INFO[self.path]["title"],
                         "nodes": PATH_INFO[self.path]["nodes"]},
                "gaps": {"max60": round(max60 * 1000)},
                "chart": chart,
                "card": card,
                "events": evs,
            }


STATE = None
HTML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            try:
                with open(HTML_FILE, "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except Exception as e:
                self._send(500, "dashboard.html missing: %s" % e, "text/plain; charset=utf-8")
            return
        if u.path == "/api/state":
            self._send(200, json.dumps(STATE.snapshot(), ensure_ascii=False))
            return
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/stream":
            on = (q.get("on", ["1"])[0] == "1")
            if on:
                STATE.start_stream()
            else:
                STATE.stop_stream()
            self._send(200, json.dumps({"ok": True, "on": on}))
            return
        if u.path == "/api/reset":
            STATE.reset()
            self._send(200, json.dumps({"ok": True}))
            return
        self._send(404, "not found", "text/plain; charset=utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tt", default=None)
    ap.add_argument("--b1", default=None)
    ap.add_argument("--b2", default=None)
    ap.add_argument("--b3", default=None)
    ap.add_argument("--tr", default=None)
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    ap.add_argument("--fixed", action="store_true", help="不自动识别，直接用默认/传入的 COM 号")
    args = ap.parse_args()

    explicit = {"Tt": args.tt, "B1": args.b1, "B2": args.b2, "B3": args.b3, "Tr": args.tr}
    if args.fixed:
        ports = {r: (explicit[r] or DEFAULT_PORTS[r]) for r in ROLES}
        auto_mode = False
    else:
        known = {r: explicit[r] for r in ROLES if explicit[r]}
        print("[AUTO] 正在识别串口（约 3 秒）...", flush=True)
        found, left = autodetect_ports(known)
        ports = {r: found.get(r) for r in ROLES}
        auto_mode = True
        print("[AUTO] 识别结果: " + ", ".join("%s=%s" % (r, ports[r] or "未找到") for r in ROLES), flush=True)

    global STATE
    STATE = State(ports, auto_mode=auto_mode)
    STATE.open_ports()

    url = "http://127.0.0.1:%d/" % args.port
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("=" * 56)
    print(" 星闪 SLE Mesh 五板演示看板")
    print(" 打开浏览器访问: " + url)
    print(" 串口: " + ", ".join("%s=%s" % (r, ports[r] or "自动") for r in ROLES))
    print(" 关闭本窗口即停止服务 (Ctrl+C)")
    print("=" * 56, flush=True)
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()