#!/usr/bin/env python3
"""简洁版 T 节点：三个 G 节点各占一列，独立显示轨迹与信息。"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from typing import Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from common.dashboard import (
    BG, GREEN, MUTED, PANEL, PANEL_2, RED, TEXT,
    TRACK_COLORS, InfoGrid, TrackCanvas, card, compact_item_value, label,
)
from common.gb46750_protocol import (
    decode_packet, encode_packet, frame_service_indication,
    get_item_name, unframe_service_indication,
)
from common.gui_runtime import prepare_display, validate_device_interface
from Gnode_rk3566.main import (
    PATH_CIRCLE, PATH_FIGURE8, PATH_STRAIGHT, create_drone,
)
from Tnode_rk3566.cobs import cobs_decode
from Tnode_rk3566.main import (
    DEFAULT_SYSFS, fmt_data_item, main as run_headless, read_sysfs,
    split_service_indication_frames,
)
from scanner import run_scan


@dataclass
class Target:
    product_id: str
    color: str
    items: dict = field(default_factory=dict)
    last_seen: float = 0.0
    frames: int = 0
    uuid: int = 0
    version: int = 0
    column: int = 0


def resolve_node_index(items: dict) -> Optional[int]:
    """从 G 节点发送的测试产品码或登记标志解析节点编号（0～2）。

    ``create_drone(0/1/2)`` 生成的产品码末 10 位分别为 0000000000、
    0000000001、0000000002；登记标志则是 R0000001、R0000002、R0000003。
    """
    product_id = str(items.get("001", ""))
    serial = product_id[-10:]
    if len(product_id) == 20 and product_id[8:10] == "TS" and serial.isdigit():
        node_index = int(serial)
        if 0 <= node_index < len(TRACK_COLORS):
            return node_index

    registration_id = str(items.get("002", ""))
    if registration_id.startswith("R") and registration_id[1:].isdigit():
        node_index = int(registration_id[1:]) - 1
        if 0 <= node_index < len(TRACK_COLORS):
            return node_index
    return None


class TNodeDashboard:
    TICK_MS = 160

    def __init__(self, root: tk.Tk, args):
        self.root = root
        self.args = args
        self.targets: Dict[str, Target] = {}
        self.last_data = None
        self.raw_buffer = b""
        self.last_scan = 0.0
        self.scan_running = False
        self.rx_frames = 0
        self.parse_errors = 0
        self.signal_timeout = getattr(args, "signal_timeout", 8.0)
        self.last_demo = 0.0
        self.maps = []
        self.info_grids = []
        self.status_labels = []
        self.summary_labels = []
        self.pid_labels = []
        self.demo_drones = [create_drone(i) for i in range(3)]
        for drone, mode, radius in zip(
                self.demo_drones,
                (PATH_FIGURE8, PATH_CIRCLE, PATH_STRAIGHT),
                (55.0, 60.0, 55.0)):
            drone.flight_path.mode = mode
            drone.flight_path.radius_m = radius
            drone.flight_path.speed_ms = 15.0
            drone.phase = drone.PHASE_CRUISE
            drone._phase_elapsed = 0.0
            drone._alt = drone.flight_path.alt_m
            drone._speed = drone.flight_path.speed_ms
            drone.flight_path.reset(
                drone._lat, drone._lon, drone._heading)
        self._build()
        self.root.after(self.TICK_MS, self._tick)

    @property
    def demo_mode(self):
        return self.args.demo

    def _build(self):
        self.root.title("T 节点 · 三节点运行识别")
        self.root.geometry("1500x880")
        self.root.minsize(1200, 820)
        self.root.configure(bg=BG)

        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=22, pady=(18, 12))
        label(header, "T 节点三目标运行识别", 19, TEXT, "bold", bg=BG).pack(side="left")
        self.global_status = label(header, "●  等待广播", 9, MUTED, "bold", bg=BG)
        self.global_status.pack(side="right", pady=7)

        columns = tk.Frame(self.root, bg=BG)
        columns.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        for index in range(3):
            columns.grid_columnconfigure(index, weight=1, uniform="nodes")
        columns.grid_rowconfigure(0, weight=1)
        for index in range(3):
            panel = card(columns)
            panel.grid(row=0, column=index, sticky="nsew", padx=6)
            self._build_node_column(panel, index)

    def _build_node_column(self, parent, index):
        color = TRACK_COLORS[index]
        parent.grid_columnconfigure(0, weight=1)
        # 信息采用紧凑单行布局，释放出的高度全部交给轨迹图。
        parent.grid_rowconfigure(2, weight=1, minsize=300)
        head = tk.Frame(parent, bg=PANEL)
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(13, 7))
        label(head, f"G-{index+1:02d}", 14, color, "bold").pack(side="left")
        status = label(head, "●  未发现", 9, MUTED, "bold")
        status.pack(side="right", pady=3)
        tk.Button(
            head, text="清除轨迹", command=lambda i=index: self.clear_node_track(i),
            relief="flat", bd=0, cursor="hand2", bg=PANEL_2, fg=TEXT,
            activebackground="#e0f1f5", activeforeground=TEXT,
            font=("Microsoft YaHei UI", 8), padx=7, pady=3,
        ).pack(side="right", padx=(0, 8))
        self.status_labels.append(status)
        pid = label(parent, "等待运行识别信息…", 9, MUTED)
        pid.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 7))
        self.pid_labels.append(pid)

        track = TrackCanvas(parent, title=f"G-{index+1:02d} 飞行轨迹",
                            width=360, height=300)
        track.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 7))
        self.maps.append(track)

        summary = label(parent, "高度 -- m   ·   地速 -- m/s   ·   航向 ---°",
                        9, color, "bold", bg=PANEL_2, padx=10, pady=8)
        summary.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 7))
        self.summary_labels.append(summary)

        info_grid = InfoGrid(parent, get_item_name, value_font=8, compact=True)
        info_grid.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 10))
        self.info_grids.append(info_grid)

    def _demo_frames(self, dt):
        for drone in self.demo_drones:
            drone.update(dt)
            state = drone.get_state()
            packet = encode_packet(drone.get_data_items(state), config.PROTOCOL_VERSION)
            frame = frame_service_indication(
                packet, msg_type=config.SLB_SERVICE_INDICATION_MSG_TYPE,
                service_uuid=config.SLB_SERVICE_UUID)
            self._ingest(frame)

    def _poll_sysfs(self):
        data = read_sysfs(self.args.sysfs)
        if not data or data == self.last_data:
            return
        self.last_data = data
        try:
            if self.args.cobs:
                # 每个 COBS 帧以 0x00 结束。最后一个分隔符被驱动去除时，
                # 仍把剩余部分作为一帧处理，以兼容既有 sysfs 行为。
                for encoded_frame in data.split(b"\x00"):
                    if encoded_frame:
                        self._ingest(cobs_decode(encoded_frame + b"\x00"))
            else:
                self.raw_buffer += data
                frames, self.raw_buffer = split_service_indication_frames(
                    self.raw_buffer)
                for frame in frames:
                    self._ingest(frame)
        except (ValueError, struct.error, IndexError):
            self.parse_errors += 1

    def _ingest(self, raw):
        try:
            msg_type, uuid, payload = unframe_service_indication(raw)
            if msg_type != config.SLB_SERVICE_INDICATION_MSG_TYPE:
                raise ValueError("非运行识别消息")
            if uuid != config.SLB_SERVICE_UUID:
                raise ValueError("服务 UUID 不匹配")
            decoded = decode_packet(payload)
            items = decoded.get("items", {})
            product_id = str(items.get("001", ""))
            if not product_id:
                raise ValueError("缺少产品识别码")
            if product_id not in self.targets:
                if len(self.targets) >= 3:
                    return
                # 编号决定固定列与颜色，不再受数据帧到达先后影响。
                column = resolve_node_index(items)
                if column is None:
                    column = self._first_free_column()
                elif self._target_at_column(column) is not None:
                    # 同一个 G 编号已有目标时，拒绝覆盖其轨迹和显示信息。
                    return
                self.targets[product_id] = Target(
                    product_id, TRACK_COLORS[column], column=column)
            target = self.targets[product_id]
            target.items = items
            target.last_seen = time.monotonic()
            target.frames += 1
            target.uuid = uuid
            target.version = decoded.get("version", 0)
            self.rx_frames += 1
            index = target.column
            position = items.get("008")
            if position:
                lon, lat = position
                self.maps[index].set_point(
                    product_id, lat, lon,
                    heading=items.get("009", 0) or 0,
                    color=target.color, label_text=self._target_label(index))
        except (ValueError, struct.error, IndexError, TypeError):
            self.parse_errors += 1

    def _update_columns(self, now):
        self._prune_stale(now)
        by_column = {target.column: target for target in self.targets.values()}
        online = 0
        for index in range(3):
            target = by_column.get(index)
            if target is None:
                self._reset_column(index)
                continue
            is_online = now - target.last_seen < self.signal_timeout
            online += int(is_online)
            self.status_labels[index].configure(
                text="●  在线" if is_online else "●  信号超时",
                fg=GREEN if is_online else RED)
            self.pid_labels[index].configure(text=target.product_id, fg=TEXT)
            alt = target.items.get("013", 0) or 0
            speed = target.items.get("010", 0) or 0
            heading = target.items.get("009", 0) or 0
            self.summary_labels[index].configure(
                text=f"高度 {alt:.1f} m   ·   地速 {speed:.1f} m/s   ·   航向 {heading:03.0f}°")
            info_grid = self.info_grids[index]
            for seq_num in range(1, 22):
                seq = f"{seq_num:03d}"
                value = target.items.get(seq)
                info_grid.set_value(
                    seq, compact_item_value(seq, value, fmt_data_item(seq, value)))
        if online:
            source = "三机演示" if self.demo_mode else "星闪接收"
            self.global_status.configure(
                text=f"●  {source} · 在线 {online}/3 · RX {self.rx_frames:04d}", fg=GREEN)
        else:
            self.global_status.configure(text="●  等待广播", fg=MUTED)

    def _first_free_column(self):
        used = {target.column for target in self.targets.values()}
        for column in range(3):
            if column not in used:
                return column
        return 0

    def _target_at_column(self, column):
        for target in self.targets.values():
            if target.column == column:
                return target
        return None

    def _prune_stale(self, now):
        """移除信号超时的无人机，复位其信息与轨迹，等待后续广播。"""
        for product_id, target in list(self.targets.items()):
            if now - target.last_seen >= self.signal_timeout:
                del self.targets[product_id]
                self.maps[target.column].remove(product_id)

    def _reset_column(self, index):
        """把某列复位为无信号的空状态。"""
        self.status_labels[index].configure(text="●  未发现", fg=MUTED)
        self.pid_labels[index].configure(text="等待运行识别信息…", fg=MUTED)
        self.summary_labels[index].configure(
            text="高度 -- m   ·   地速 -- m/s   ·   航向 ---°",
            fg=TRACK_COLORS[index])
        for seq_num in range(1, 22):
            self.info_grids[index].set_value(f"{seq_num:03d}", "--")

    def _target_label(self, index):
        return f"G-{index+1:02d}"

    def clear_node_track(self, index):
        """仅清除指定目标的历史轨迹，保留当前无人机位置。"""
        self.maps[index].clear()
        target = self._target_at_column(index)
        if target is None:
            return
        position = target.items.get("008")
        if position:
            lon, lat = position
            self.maps[index].set_point(
                target.product_id, lat, lon,
                heading=target.items.get("009", 0) or 0,
                color=target.color, label_text=self._target_label(index))

    def _tick(self):
        now = time.monotonic()
        if (self.args.scan_interval and not self.scan_running and
                now - self.last_scan >= self.args.scan_interval):
            self.last_scan = now
            self.scan_running = True
            threading.Thread(target=self._run_scan, daemon=True).start()
        if self.demo_mode:
            if now - self.last_demo >= self.args.interval:
                self._demo_frames(self.args.interval)
                self.last_demo = now
        else:
            self._poll_sysfs()
        self._update_columns(now)
        self.root.after(self.TICK_MS, self._tick)

    def _run_scan(self):
        """在后台执行扫描，避免扫描命令阻塞 GUI 刷新。"""
        try:
            run_scan(self.args.scan_interface, self.args.scan_request,
                     self.args.scan_timeout)
        except RuntimeError as exc:
            print(f"无线扫描无法执行: {exc}")
        finally:
            self.scan_running = False


def main():
    parser = argparse.ArgumentParser(description="T 节点三列简洁可视化")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--sysfs", default=DEFAULT_SYSFS)
    parser.add_argument("--cobs", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-gui", action="store_true",
                        help="不创建图形窗口，改为在终端输出接收解析结果")
    parser.add_argument("--scan-interval", type=float, default=0.0,
                        help="无线扫描间隔（秒）；0 表示关闭，默认关闭")
    parser.add_argument("--scan-interface", default="vap0",
                        help="执行 iwpriv 的无线接口名，默认 vap0")
    parser.add_argument("--scan-request", default="scan 5.2G 5.4G",
                        help="传给 iwpriv cfg 的完整扫描参数")
    parser.add_argument("--scan-timeout", type=float, default=5.0,
                        help="单次无线扫描超时（秒），默认 5")
    parser.add_argument("--signal-timeout", type=float, default=8.0,
                        help="连续多少秒未收到某无人机广播后判定超时，默认 8 秒")
    parser.add_argument("--display", help="图形显示目标，例如开发板外接屏通常为 :0")
    parser.add_argument("--xauthority", help="桌面用户的 .Xauthority 文件路径")
    args = parser.parse_args()
    if args.scan_interval < 0:
        parser.error("--scan-interval 必须大于或等于 0")
    if args.scan_timeout <= 0:
        parser.error("--scan-timeout 必须大于 0")
    if args.no_gui:
        if args.demo:
            parser.error("--no-gui 不支持 --demo；无界面模式需要真实接收接口")
        headless_argv = ["--interval", str(args.interval), "--sysfs", args.sysfs]
        if args.cobs:
            headless_argv.append("--cobs")
        if args.scan_interval:
            headless_argv.extend([
                "--scan-interval", str(args.scan_interval),
                "--scan-interface", args.scan_interface,
                "--scan-request", args.scan_request,
                "--scan-timeout", str(args.scan_timeout),
            ])
        run_headless(headless_argv)
        return
    try:
        prepare_display(args.display, args.xauthority)
        validate_device_interface(args.sysfs, demo=args.demo, writable=False)
        root = tk.Tk()
    except (RuntimeError, tk.TclError) as exc:
        parser.error(str(exc))
    TNodeDashboard(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
