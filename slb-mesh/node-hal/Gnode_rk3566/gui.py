#!/usr/bin/env python3
"""简洁版 G 节点：轨迹、运行信息和流畅交互。"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from common.dashboard import (
    BG, GREEN, MUTED, PANEL, PANEL_2, RED, TEXT,
    TRACK_COLORS, InfoGrid, TrackCanvas, button, card, compact_item_value, label,
)
from common.gb46750_protocol import encode_packet, frame_service_indication, get_item_name
from common.gui_runtime import prepare_display, validate_device_interface
from Gnode_rk3566.cobs import cobs_encode
from Gnode_rk3566.main import (
    DEFAULT_SYSFS, PATH_CIRCLE, PATH_FIGURE8, PATH_MODE_NAMES, PATH_STRAIGHT,
    _move_along_heading, create_drone, main as run_headless, write_sysfs,
)
from Tnode_rk3566.main import fmt_data_item


PATHS = (("直线", PATH_STRAIGHT), ("环形", PATH_CIRCLE), ("8 字", PATH_FIGURE8))


def _bearing(lat1, lon1, lat2, lon2):
    y = math.sin(math.radians(lon2 - lon1)) * math.cos(math.radians(lat2))
    x = (math.cos(math.radians(lat1)) * math.sin(math.radians(lat2)) -
         math.sin(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.cos(math.radians(lon2 - lon1)))
    return math.degrees(math.atan2(y, x)) % 360.0


def _distance_m(lat1, lon1, lat2, lon2):
    mean_lat = math.radians((lat1 + lat2) / 2.0)
    north = (lat2 - lat1) * 111_320.0
    east = (lon2 - lon1) * 111_320.0 * math.cos(mean_lat)
    return math.hypot(east, north)


class GNodeDashboard:
    TICK_MS = 50

    def __init__(self, root: tk.Tk, args):
        self.root = root
        self.args = args
        self.drone = create_drone(args.drone_id)
        # 与 T 节点三列固定颜色一一对应：G-01 / G-02 / G-03。
        self.node_index = args.drone_id % len(TRACK_COLORS)
        self.node_color = TRACK_COLORS[self.node_index]
        self.node_key = f"g{self.node_index + 1}"
        self.node_label = f"G-{self.node_index + 1:02d}"
        self.mode = "auto"
        self.paused = False
        self.target = None
        self.keys = set()
        self.frames = self.success = self.failures = 0
        self.last_send = 0.0
        self.last_tick = time.monotonic()
        self.last_table_update = 0.0
        self.path_buttons = {}
        self._build()
        self._bind_keys()
        self.set_auto_path(self.drone.flight_path.mode)
        self.root.after(self.TICK_MS, self._tick)

    def _build(self):
        self.root.title(f"{self.node_label} · 飞行轨迹与运行识别")
        self.root.geometry("1320x820")
        self.root.minsize(1080, 700)
        self.root.configure(bg=BG)

        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=22, pady=(18, 10))
        label(header, f"{self.node_label} 飞行轨迹", 19, self.node_color,
              "bold", bg=BG).pack(side="left")
        self.link = label(header, "●  演示链路", 9, GREEN, "bold", bg=BG)
        self.link.pack(side="right", pady=7)

        controls = card(self.root)
        controls.pack(fill="x", padx=22, pady=(0, 12))
        inner = tk.Frame(controls, bg=PANEL)
        inner.pack(fill="x", padx=12, pady=10)
        label(inner, "自动轨迹", 9, MUTED, "bold").pack(side="left", padx=(2, 8))
        for title, mode in PATHS:
            b = button(inner, title, lambda m=mode: self.set_auto_path(m), width=6)
            b.pack(side="left", padx=3)
            self.path_buttons[mode] = b
        self.manual_button = button(inner, "手动操控", self.enter_manual, width=8)
        self.manual_button.pack(side="left", padx=(12, 3))
        self.pause_button = button(inner, "暂停", self.toggle_pause, width=5)
        self.pause_button.pack(side="left", padx=3)
        button(inner, "清除轨迹", self.clear_track, width=7).pack(side="left", padx=3)
        self.mode_label = label(inner, "", 9, self.node_color, "bold")
        self.mode_label.pack(side="right", padx=4)

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=(0, 10))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, minsize=400)

        self.map = TrackCanvas(body, title="实时坐标轨迹", on_target=self.set_mouse_target)
        self.map.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        info = card(body, width=400)
        info.grid(row=0, column=1, sticky="nsew")
        info.grid_propagate(False)
        info_head = tk.Frame(info, bg=PANEL)
        info_head.pack(fill="x", padx=16, pady=(14, 9))
        label(info_head, "运行识别信息", 13, TEXT, "bold").pack(side="left")
        self.summary = label(info_head, "-- m  ·  -- m/s", 9, self.node_color, "bold")
        self.summary.pack(side="right", pady=3)
        self.info_grid = InfoGrid(info, get_item_name)
        self.info_grid.pack(fill="both", expand=True, padx=10, pady=(0, 8))

        label(
            self.root,
            "键盘 W/S 调速 · A/D 或方向键转向 · Q/E 升降 · 空格暂停；在坐标图中点击或拖动可设定飞行方向",
            9, MUTED, bg=BG,
        ).pack(anchor="w", padx=24, pady=(0, 15))

    def _bind_keys(self):
        self.root.bind_all("<KeyPress>", self._key_down)
        self.root.bind_all("<KeyRelease>", self._key_up)

    def _key_down(self, event):
        key = event.keysym.lower()
        if key == "space" and key not in self.keys:
            self.toggle_pause()
        elif key in {"w", "s", "a", "d", "q", "e", "up", "down", "left", "right"}:
            self.enter_manual(clear_target=key not in {"w", "s", "q", "e", "up", "down"})
        self.keys.add(key)

    def _key_up(self, event):
        self.keys.discard(event.keysym.lower())

    def _set_button_state(self, selected=None):
        for mode, b in self.path_buttons.items():
            active = mode == selected
            b.configure(bg="#e0f1f5" if active else PANEL_2,
                        fg=self.node_color if active else TEXT)
        manual = selected is None and self.mode == "manual"
        self.manual_button.configure(bg="#e0f1f5" if manual else PANEL_2,
                                     fg=self.node_color if manual else TEXT)

    def set_auto_path(self, mode):
        """从当前点和当前航向开始新路径，不重置位置或高度。"""
        path = self.drone.flight_path
        path.mode = mode
        path.alt_m = self.drone._alt if self.drone._alt > 0.1 else path.alt_m
        path.speed_ms = self.drone._speed if self.drone._speed > 1.0 else 15.0
        path_period = getattr(self.args, "path_period", None)
        path.period_s = path_period
        if path_period:
            path.radius_m = max(40.0, path.speed_ms * path_period / (2.0 * math.pi))
        else:
            path.radius_m = 55.0
        path.reset(self.drone._lat, self.drone._lon, self.drone._heading)
        self.drone.phase = self.drone.PHASE_CRUISE
        self.drone._phase_elapsed = 0.0
        self.mode = "auto"
        self.target = None
        self.paused = False
        self.pause_button.configure(text="暂停")
        self._set_button_state(mode)
        self.mode_label.configure(text=f"自动 · {PATH_MODE_NAMES[mode]}",
                                  fg=self.node_color)

    def enter_manual(self, clear_target=True):
        self.mode = "manual"
        self.drone.phase = self.drone.PHASE_CRUISE
        self.drone._phase_elapsed = 0.0
        if clear_target:
            self.target = None
        self._set_button_state(None)
        self.mode_label.configure(text="手动操控", fg=self.node_color)

    def set_mouse_target(self, lat, lon):
        self.enter_manual(clear_target=False)
        self.target = (lat, lon)
        if self.drone._speed < 1.0:
            self.drone._speed = 12.0
        self.paused = False
        self.pause_button.configure(text="暂停")
        self.drone._heading = _bearing(self.drone._lat, self.drone._lon, lat, lon)

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_button.configure(text="继续" if self.paused else "暂停")
        if self.paused:
            self.mode_label.configure(text="已暂停", fg=RED)
        else:
            text = "手动操控" if self.mode == "manual" else f"自动 · {PATH_MODE_NAMES[self.drone.flight_path.mode]}"
            self.mode_label.configure(text=text, fg=self.node_color)

    def clear_track(self):
        self.map.clear(self.node_key)
        self.map.set_point(self.node_key, self.drone._lat, self.drone._lon,
                           heading=self.drone._heading, color=self.node_color,
                           label_text=self.node_label)

    def _manual_update(self, dt):
        if "w" in self.keys or "up" in self.keys:
            self.drone._speed = min(35.0, self.drone._speed + 10.0 * dt)
        if "s" in self.keys or "down" in self.keys:
            self.drone._speed = max(0.0, self.drone._speed - 10.0 * dt)
        if "a" in self.keys or "left" in self.keys:
            self.drone._heading = (self.drone._heading - 65.0 * dt) % 360.0
            self.target = None
        if "d" in self.keys or "right" in self.keys:
            self.drone._heading = (self.drone._heading + 65.0 * dt) % 360.0
            self.target = None
        vertical = 10.0 if "q" in self.keys else -10.0 if "e" in self.keys else 0.0
        self.drone._alt = max(0.0, min(500.0, self.drone._alt + vertical * dt))
        self.drone._vs = vertical
        if self.target:
            if _distance_m(self.drone._lat, self.drone._lon, *self.target) < 2.0:
                self.target = None
            else:
                desired = _bearing(self.drone._lat, self.drone._lon, *self.target)
                delta = (desired - self.drone._heading + 180.0) % 360.0 - 180.0
                self.drone._heading = (self.drone._heading +
                                       max(-90.0 * dt, min(90.0 * dt, delta))) % 360.0
        self.drone._lat, self.drone._lon = _move_along_heading(
            self.drone._lat, self.drone._lon,
            self.drone._heading, self.drone._speed * dt)

    def _broadcast(self, state):
        items = self.drone.get_data_items(state)
        packet = encode_packet(items, version=config.PROTOCOL_VERSION)
        frame = frame_service_indication(
            packet, msg_type=config.SLB_SERVICE_INDICATION_MSG_TYPE,
            service_uuid=config.SLB_SERVICE_UUID)
        tx = cobs_encode(frame) if self.args.cobs else frame
        self.frames += 1
        demo = self.args.demo
        ok = True if demo else write_sysfs(self.args.sysfs, tx)
        self.success += int(ok)
        self.failures += int(not ok)
        self.link.configure(
            text=(f"●  {'演示链路' if demo else '星闪广播'} · TX {self.frames:04d}" if ok
                  else f"●  写入失败 · {self.failures}"),
            fg=GREEN if ok else RED)

    def _update_table(self, state):
        items = self.drone.get_data_items(state)
        for i in range(1, 22):
            seq = f"{i:03d}"
            value = items.get(seq)
            self.info_grid.set_value(
                seq, compact_item_value(seq, value, fmt_data_item(seq, value)))
        self.summary.configure(text=f"{state.geodetic_altitude:.1f} m  ·  {state.ground_speed:.1f} m/s")

    def _tick(self):
        now = time.monotonic()
        dt = min(now - self.last_tick, 0.15)
        self.last_tick = now
        if not self.paused:
            if self.mode == "manual":
                self._manual_update(dt)
            else:
                self.drone.update(dt)
        state = self.drone.get_state()
        self.map.set_point(self.node_key, state.latitude, state.longitude,
                           heading=state.track_angle, color=self.node_color,
                           label_text=self.node_label)
        if now - self.last_table_update >= 0.2:
            self._update_table(state)
            self.last_table_update = now
        if now - self.last_send >= self.args.interval:
            self._broadcast(state)
            self.last_send = now
        self.root.after(self.TICK_MS, self._tick)


def main():
    parser = argparse.ArgumentParser(description="G 节点简洁可视化")
    parser.add_argument("--drone-id", type=int, default=0)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--sysfs", default=DEFAULT_SYSFS)
    parser.add_argument("--cobs", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-gui", action="store_true",
                        help="不创建图形窗口，改为在终端输出广播状态")
    parser.add_argument("--path-period", type=float, default=50.0,
                        help="环形/8字完整周期秒数，默认 50 秒")
    parser.add_argument("--display", help="图形显示目标，例如开发板外接屏通常为 :0")
    parser.add_argument("--xauthority", help="桌面用户的 .Xauthority 文件路径")
    args = parser.parse_args()
    if args.no_gui:
        if args.demo:
            parser.error("--no-gui 不支持 --demo；无界面模式需要真实发送接口")
        headless_argv = [
            "--drone-id", str(args.drone_id),
            "--interval", str(args.interval),
            "--sysfs", args.sysfs,
        ]
        if args.cobs:
            headless_argv.append("--cobs")
        run_headless(headless_argv)
        return
    try:
        prepare_display(args.display, args.xauthority)
        validate_device_interface(args.sysfs, demo=args.demo, writable=True)
        root = tk.Tk()
    except (RuntimeError, tk.TclError) as exc:
        parser.error(str(exc))
    GNodeDashboard(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
