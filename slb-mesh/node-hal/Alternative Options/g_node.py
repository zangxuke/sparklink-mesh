#!/usr/bin/env python3
"""Socket 备选方案 G 节点：接收三个 T 节点并集中可视化。"""

from __future__ import annotations

import argparse
import os
import sys
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from common.dashboard import GREEN, MUTED
from common.gui_runtime import prepare_display
from Tnode_rk3566.gui import TNodeDashboard
from socket_transport import SocketFrameServer


class GNodeSocketDashboard(TNodeDashboard):
    """复用现有三列接收界面，仅将输入端替换为 TCP 服务端。"""

    def __init__(self, root: tk.Tk, args):
        self.server = SocketFrameServer(args.host, args.port)
        args.interval = 0.1
        args.sysfs = ""
        args.cobs = False
        args.demo = False
        super().__init__(root, args)
        self.root.title("地面识别系统 · 三机运行识别")
        self._replace_role_text(self.root)
        for track in self.maps:
            track.title = "无人机 飞行轨迹"
            track.redraw()
        self.root.protocol("WM_DELETE_WINDOW", self._close)

    @property
    def demo_mode(self):
        return False

    def _replace_role_text(self, widget):
        try:
            text = widget.cget("text")
            if isinstance(text, str):
                text = text.replace("T 节点三目标运行识别", "地面识别系统")
                text = text.replace("未发现", "无广播信号")
                for number in range(1, 4):
                    text = text.replace(f"G-{number:02d}", "无人机")
                widget.configure(text=text)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            self._replace_role_text(child)

    def _poll_sysfs(self):
        for frame in self.server.drain(limit=100):
            self._ingest(frame)

    def _target_label(self, _index):
        return "无人机"

    def _ingest(self, raw):
        super()._ingest(raw)
        # 父类按产品码管理目标；Socket 方案只替换显示角色名称。
        for target in self.targets.values():
            index = target.column
            trail = self.maps[index].trails.get(target.product_id)
            if trail:
                trail.label = "无人机"
                self.maps[index].redraw()

    def _update_columns(self, now):
        super()._update_columns(now)
        online = 0
        by_column = {target.column: target for target in self.targets.values()}
        for index in range(3):
            target = by_column.get(index)
            has_signal = (target is not None and
                          now - target.last_seen < self.signal_timeout)
            online += int(has_signal)
            self.status_labels[index].configure(
                text="●  有广播信号" if has_signal else "●  无广播信号",
                fg=GREEN if has_signal else MUTED)
        if online:
            text = f"●  接收广播 · 信号 {online}/3 · RX {self.rx_frames:04d}"
            color = GREEN
        else:
            text = "●  等待广播"
            color = MUTED
        self.global_status.configure(text=text, fg=color)

    def _close(self):
        self.server.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(
        description="Socket 备选方案 G 节点：接收三个 T 节点运行识别信息")
    parser.add_argument("--host", default="0.0.0.0",
                        help="TCP 监听地址，默认监听全部网卡")
    parser.add_argument("--port", type=int, default=8890,
                        help="TCP 监听端口")
    parser.add_argument("--signal-timeout", type=float, default=3.0,
                        help="连续多少秒无广播后显示无广播信号，默认 3 秒")
    parser.add_argument("--display", help="开发板外接显示器，例如 :0")
    parser.add_argument("--xauthority", help="桌面用户的 .Xauthority 文件路径")
    args = parser.parse_args()
    try:
        prepare_display(args.display, args.xauthority)
        root = tk.Tk()
        GNodeSocketDashboard(root, args)
    except (RuntimeError, tk.TclError, OSError) as exc:
        if "root" in locals():
            root.destroy()
        parser.error(str(exc))
    root.mainloop()


if __name__ == "__main__":
    main()
