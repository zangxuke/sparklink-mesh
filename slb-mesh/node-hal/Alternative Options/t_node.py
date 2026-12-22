#!/usr/bin/env python3
"""Socket 备选方案 T 节点：生成运行识别信息并发送给 G 节点。"""

from __future__ import annotations

import argparse
import os
import sys
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import config
from common.dashboard import CYAN, GREEN, RED
from common.gb46750_protocol import encode_packet, frame_service_indication
from common.gui_runtime import prepare_display
from Gnode_rk3566.gui import GNodeDashboard
from Gnode_rk3566.main import create_drone
from socket_transport import SocketFrameSender


def build_service_frame(drone, state) -> bytes:
    """把无人机状态编码为一条完整的 Service Indication 帧。"""
    items = drone.get_data_items(state)
    packet = encode_packet(items, version=config.PROTOCOL_VERSION)
    return frame_service_indication(
        packet,
        msg_type=config.SLB_SERVICE_INDICATION_MSG_TYPE,
        service_uuid=config.SLB_SERVICE_UUID,
    )


def run_headless(args):
    """无界面运行：仅生成并发送运行识别信息，不创建任何窗口。"""
    drone = create_drone(args.node_id)

    # 与可视化版本保持一致：直接进入巡航（速度 15 m/s、半径 55 m）。
    path = drone.flight_path
    path.alt_m = drone._alt if drone._alt > 0.1 else path.alt_m
    path.speed_ms = drone._speed if drone._speed > 1.0 else 15.0
    path.radius_m = 55.0
    path.reset(drone._lat, drone._lon, drone._heading)
    drone.phase = drone.PHASE_CRUISE
    drone._phase_elapsed = 0.0

    transport = SocketFrameSender(args.host, args.port)
    print("无人机 · 无界面运行识别发送")
    print(f"  识别号 {drone.drone_id} · 目标 {args.host}:{args.port} · 周期 {args.interval}s · Ctrl+C 停止")

    last_tick = time.monotonic()
    last_send = time.monotonic()
    frames = 0
    try:
        while True:
            now = time.monotonic()
            drone.update(min(now - last_tick, 0.15))
            last_tick = now
            if now - last_send >= args.interval:
                state = drone.get_state()
                transport.send(build_service_frame(drone, state))
                frames += 1
                last_send = now
                link = "已连接" if transport.connected else "未连接"
                print(f"  #{frames:04d} [{link}] "
                      f"纬度 {state.latitude:.6f} · 经度 {state.longitude:.6f} · "
                      f"高度 {state.geodetic_altitude:.1f}m · "
                      f"速度 {state.ground_speed:.1f}m/s", flush=True)
            time.sleep(GNodeDashboard.TICK_MS / 1000.0)
    except KeyboardInterrupt:
        pass
    finally:
        transport.close()
    print(f"  已停止 · 共发送 {frames} 帧")


class TNodeSocketDashboard(GNodeDashboard):
    """复用现有单机交互界面，仅将广播出口替换为异步 Socket。"""

    def __init__(self, root: tk.Tk, args):
        self.node_label = "无人机"
        self.transport = SocketFrameSender(args.host, args.port)
        args.drone_id = args.node_id
        # 父类接口需要这些参数；Socket 版本不会使用 sysfs/COBS。
        args.sysfs = ""
        args.cobs = False
        args.demo = False
        args.path_period = None  # 备选方案保持当前演示速度
        super().__init__(root, args)
        self.root.title(f"{self.node_label} · 运行识别发送")
        self.map.title = f"{self.node_label} 实时坐标轨迹"
        self._replace_role_text(self.root)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    def _replace_role_text(self, widget):
        try:
            text = widget.cget("text")
            if isinstance(text, str):
                text = text.replace("G 节点飞行轨迹", f"{self.node_label} 飞行轨迹")
                text = text.replace("演示链路", "正在广播运行识别信息")
                widget.configure(text=text)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            self._replace_role_text(child)

    def clear_track(self):
        self.map.clear("g1")
        self.map.set_point(
            "g1", self.drone._lat, self.drone._lon,
            heading=self.drone._heading, color=CYAN,
            label_text=self.node_label)

    def _broadcast(self, state):
        self.transport.send(build_service_frame(self.drone, state))
        self.frames += 1
        self.link.configure(
            text=f"●  正在广播运行识别信息 · TX {self.frames:04d}", fg=GREEN)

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
        self.map.set_point(
            "g1", state.latitude, state.longitude,
            heading=state.track_angle, color=CYAN,
            label_text=self.node_label)
        if now - self.last_table_update >= 0.2:
            self._update_table(state)
            self.last_table_update = now
        if now - self.last_send >= self.args.interval:
            self._broadcast(state)
            self.last_send = now
        self.root.after(self.TICK_MS, self._tick)

    def _close(self):
        self.transport.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Socket 备选方案 T 节点：交互飞行 + 运行识别发送")
    parser.add_argument("--node-id", type=int, choices=(0, 1, 2), default=0,
                        help="T 节点编号：0、1 或 2")
    parser.add_argument("--host", default="127.0.0.1",
                        help="G 节点 IP 地址")
    parser.add_argument("--port", type=int, default=8890,
                        help="G 节点 TCP 监听端口")
    parser.add_argument("--interval", type=float, default=1.0,
                        help="运行识别发送周期，默认 1 秒")
    parser.add_argument("--no-gui", action="store_true",
                        help="只发送运行识别数据，不创建可视化窗口")
    parser.add_argument("--display", help="开发板外接显示器，例如 :0")
    parser.add_argument("--xauthority", help="桌面用户的 .Xauthority 文件路径")
    args = parser.parse_args()
    if args.no_gui:
        run_headless(args)
        return
    try:
        prepare_display(args.display, args.xauthority)
        root = tk.Tk()
    except (RuntimeError, tk.TclError) as exc:
        parser.error(str(exc))
    TNodeSocketDashboard(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
