"""G/T 节点可视化界面共用组件（仅依赖 Python 标准库）。"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional, Tuple


BG = "#f6f8fb"
PANEL = "#ffffff"
PANEL_2 = "#f0f4f8"
BORDER = "#dce3eb"
TEXT = "#1f2937"
MUTED = "#718096"
CYAN = "#168aad"
GREEN = "#159b74"
AMBER = "#d98b16"
RED = "#dc5a5a"
BLUE = "#3478d4"
PURPLE = "#805ad5"
# G-01 / G-02 / G-03 的固定颜色，G 与 T 两端共用该映射。
TRACK_COLORS = (BLUE, AMBER, PURPLE)
FONT = "Microsoft YaHei UI"


def configure_root(root: tk.Tk, title: str, size: str = "1440x900") -> None:
    root.title(title)
    root.geometry(size)
    root.minsize(1120, 700)
    root.configure(bg=BG)
    ttk.Style(root).theme_use("clam")


def label(parent, text="", size=10, color=TEXT, weight="normal", **kwargs):
    return tk.Label(
        parent, text=text, bg=kwargs.pop("bg", PANEL), fg=color,
        font=(FONT, size, weight), **kwargs,
    )


def card(parent, **kwargs):
    return tk.Frame(
        parent, bg=kwargs.pop("bg", PANEL),
        highlightbackground=BORDER, highlightthickness=1, bd=0, **kwargs,
    )


def button(parent, text, command, *, accent=False, width=None):
    opts = dict(
        text=text, command=command, relief="flat", bd=0, cursor="hand2",
        font=(FONT, 10, "bold"), padx=14, pady=9,
        bg=CYAN if accent else PANEL_2,
        fg="#031318" if accent else TEXT,
        activebackground="#68e7e3" if accent else "#17314f",
        activeforeground="#031318" if accent else TEXT,
    )
    if width is not None:
        opts["width"] = width
    return tk.Button(parent, **opts)


@dataclass
class Trail:
    color: str
    # 历史点永久保留；绘制时自适应抽样，避免长时间运行拖慢界面。
    points: list = field(default_factory=list)
    current: Optional[Tuple[float, float]] = None
    heading: float = 0.0
    label: str = ""


class TrackCanvas(tk.Canvas):
    """无需地图服务的本地航迹画布，按所有轨迹自动缩放。"""

    def __init__(self, parent, *, title="实时航迹", on_target=None, **kwargs):
        super().__init__(
            parent, bg="#ffffff", highlightbackground=BORDER,
            highlightthickness=1, bd=0,
            cursor="crosshair" if on_target else "arrow", **kwargs,
        )
        self.title = title
        self.on_target = on_target
        self.trails: Dict[str, Trail] = {}
        self._bounds = None
        self._extent = None
        self.bind("<Configure>", lambda _e: self.redraw())
        if on_target:
            self.bind("<Button-1>", self._target_event)
            self.bind("<B1-Motion>", self._target_event)

    def clear(self, key: Optional[str] = None):
        if key is None:
            self.trails.clear()
        elif key in self.trails:
            self.trails[key].points.clear()
            self.trails[key].current = None
        self._extent = None
        for point in self._all_points():
            self._include_point(*point)
        self.redraw()

    def remove(self, key: str):
        """彻底移除某条轨迹并重绘（用于目标下线复位）。"""
        if key not in self.trails:
            return
        del self.trails[key]
        self._extent = None
        for point in self._all_points():
            self._include_point(*point)
        self.redraw()

    def set_point(self, key: str, lat: float, lon: float, *, heading=0.0,
                  color=CYAN, label_text="", append=True):
        trail = self.trails.setdefault(key, Trail(color=color, label=label_text))
        trail.color = color
        trail.label = label_text or key
        trail.heading = heading
        point = (float(lat), float(lon))
        trail.current = point
        if append and (not trail.points or trail.points[-1] != point):
            trail.points.append(point)
            self._include_point(*point)
        self.redraw()

    def _include_point(self, lat: float, lon: float):
        if self._extent is None:
            self._extent = [lat, lat, lon, lon]
        else:
            self._extent[0] = min(self._extent[0], lat)
            self._extent[1] = max(self._extent[1], lat)
            self._extent[2] = min(self._extent[2], lon)
            self._extent[3] = max(self._extent[3], lon)

    def _all_points(self) -> Iterable[Tuple[float, float]]:
        for trail in self.trails.values():
            yield from trail.points
            if trail.current and not trail.points:
                yield trail.current

    def _calculate_bounds(self):
        if self._extent is None:
            return None
        min_lat, max_lat, min_lon, max_lon = self._extent
        lat_c = (min_lat + max_lat) / 2
        lon_c = (min_lon + max_lon) / 2
        lat_span = max(max_lat - min_lat, 0.00055)
        lon_span = max(max_lon - min_lon, 0.00070)
        return lat_c, lon_c, lat_span * 1.35, lon_span * 1.35

    def _project(self, lat: float, lon: float):
        w, h = max(self.winfo_width(), 100), max(self.winfo_height(), 100)
        pad_x, pad_y = 48, (42 if h < 260 else 62)
        lat_c, lon_c, lat_span, lon_span = self._bounds
        x = pad_x + ((lon - (lon_c - lon_span / 2)) / lon_span) * (w - pad_x * 2)
        y = pad_y + (((lat_c + lat_span / 2) - lat) / lat_span) * (h - pad_y * 2)
        return x, y

    def _unproject(self, x: float, y: float):
        if not self._bounds:
            return None
        w, h = max(self.winfo_width(), 100), max(self.winfo_height(), 100)
        pad_x, pad_y = 48, (42 if h < 260 else 62)
        lat_c, lon_c, lat_span, lon_span = self._bounds
        lon = lon_c - lon_span / 2 + ((x - pad_x) / max(w - pad_x * 2, 1)) * lon_span
        lat = lat_c + lat_span / 2 - ((y - pad_y) / max(h - pad_y * 2, 1)) * lat_span
        return lat, lon

    def _target_event(self, event):
        target = self._unproject(event.x, event.y)
        if target and self.on_target:
            self.on_target(*target)

    def redraw(self):
        self.delete("all")
        w, h = max(self.winfo_width(), 100), max(self.winfo_height(), 100)
        self._bounds = self._calculate_bounds()

        # 网格和中心十字线
        for i in range(1, 10):
            x = i * w / 10
            self.create_line(x, 0, x, h, fill="#edf1f5", width=1)
        for i in range(1, 8):
            y = i * h / 8
            self.create_line(0, y, w, y, fill="#edf1f5", width=1)
        self.create_text(22, 18, text=self.title, anchor="nw", fill=TEXT,
                         font=(FONT, 13, "bold"))
        self.create_text(w - 20, 20, text="WGS-84 · LOCAL TRACK",
                         anchor="ne", fill=MUTED, font=(FONT, 8, "bold"))

        if not self._bounds:
            self.create_text(w / 2, h / 2, text="等待定位数据…", fill=MUTED,
                             font=(FONT, 14))
            return

        lat_c, lon_c, lat_span, lon_span = self._bounds
        pad_y = 42 if h < 260 else 62
        y_ticks = 3 if h < 260 else 5
        for i in range(y_ticks):
            fraction = i / (y_ticks - 1)
            lat = lat_c + lat_span / 2 - fraction * lat_span
            y = pad_y + fraction * (h - pad_y * 2)
            self.create_text(10, y, text=f"{lat:.5f}°", anchor="w",
                             fill="#a0aec0", font=("Consolas", 8))
        x_ticks = 4 if w < 420 else 5
        for i in range(x_ticks):
            fraction = i / (x_ticks - 1)
            lon = lon_c - lon_span / 2 + fraction * lon_span
            x = 48 + fraction * (w - 96)
            self.create_text(x, h - 12, text=f"{lon:.5f}°", anchor="s",
                             fill="#a0aec0", font=("Consolas", 8))

        for trail in self.trails.values():
            coords = []
            points = trail.points
            stride = max(1, math.ceil(len(points) / 2000))
            visible_points = points[::stride]
            if points and visible_points[-1] != points[-1]:
                visible_points = visible_points + [points[-1]]
            for lat, lon in visible_points:
                coords.extend(self._project(lat, lon))
            if len(coords) >= 4:
                self.create_line(*coords, fill=trail.color, width=3,
                                 smooth=True, splinesteps=12)
            if trail.current:
                x, y = self._project(*trail.current)
                self._draw_drone(x, y, trail.heading, trail.color)
                self.create_text(x + 18, y - 16, text=trail.label, anchor="sw",
                                 fill=trail.color, font=(FONT, 9, "bold"))

    def _draw_drone(self, x, y, heading, color):
        """绘制轻量四旋翼图标；始终与当前航向一致。"""
        angle = math.radians(heading)

        def rotate(px, py):
            # 图标局部 y 轴朝向机头，映射到画布航向。
            return (x + px * math.cos(angle) + py * math.sin(angle),
                    y + px * math.sin(angle) - py * math.cos(angle))

        arms = ((-10, -7, 10, 7), (10, -7, -10, 7))
        for x1, y1, x2, y2 in arms:
            self.create_line(*rotate(x1, y1), *rotate(x2, y2),
                             fill=color, width=3, capstyle="round")
        for px, py in ((-11, -8), (11, -8), (-11, 8), (11, 8)):
            cx, cy = rotate(px, py)
            self.create_oval(cx-4, cy-2, cx+4, cy+2,
                             outline=color, width=2, fill="#ffffff")
        bx, by = rotate(0, 0)
        self.create_oval(bx-5, by-7, bx+5, by+7,
                         fill=color, outline="#ffffff", width=1)
        nx, ny = rotate(0, 9)
        self.create_oval(nx-2, ny-2, nx+2, ny+2, fill="#ffffff", outline="")


class Metric(tk.Frame):
    def __init__(self, parent, title, value="--", unit="", color=CYAN):
        super().__init__(parent, bg=PANEL)
        label(self, title.upper(), 8, MUTED).pack(anchor="w")
        row = tk.Frame(self, bg=PANEL)
        row.pack(anchor="w", pady=(2, 0))
        self.value = label(row, value, 19, color, "bold")
        self.value.pack(side="left")
        label(row, unit, 9, MUTED).pack(side="left", padx=(5, 0), pady=(7, 0))

    def set(self, value):
        self.value.configure(text=value)


class InfoGrid(tk.Frame):
    """21 项运行信息双列网格：001–011 / 012–021，无滚动条。"""

    def __init__(self, parent, name_getter, *, value_font=8,
                 compact=False, **kwargs):
        super().__init__(parent, bg=PANEL, **kwargs)
        self.values = {}
        for column in range(2):
            self.grid_columnconfigure(column, weight=1, uniform="info")
        for number in range(1, 22):
            seq = f"{number:03d}"
            column = 0 if number <= 11 else 1
            row = number - 1 if number <= 11 else number - 12
            cell = tk.Frame(self, bg=PANEL, highlightbackground="#edf1f5",
                            highlightthickness=1)
            cell.grid(row=row, column=column, sticky="nsew",
                      padx=(0, 3) if column == 0 else (3, 0), pady=(0, 3))
            if compact:
                label(cell, f"{seq} {name_getter(seq)}", 7, MUTED, "normal",
                      width=14, anchor="w").pack(
                    side="left", padx=(5, 2), pady=2)
                value = label(cell, "--", value_font, TEXT, "bold",
                              justify="left", anchor="w")
                value.pack(side="left", fill="x", expand=True,
                           padx=(0, 4), pady=2)
            else:
                label(cell, f"{seq}  {name_getter(seq)}", 7, MUTED, "normal").pack(
                    anchor="w", padx=6, pady=(2, 0))
                value = label(cell, "--", value_font, TEXT, "bold",
                              justify="left", anchor="w", wraplength=175)
                value.pack(fill="x", padx=6, pady=(0, 2))
            self.values[seq] = value

    def set_value(self, seq: str, value) -> None:
        self.values[seq].configure(text=value)


def compact_item_value(seq: str, value, formatted: str) -> str:
    """将长字段压缩为双列网格中仍可完整阅读的形式。"""
    if value is None:
        return "未发送"
    if seq in ("001", "002"):
        return str(value)
    if seq in ("006", "008") and isinstance(value, (tuple, list)):
        lon, lat = value
        return f"{lon:.6f}/{lat:.6f}"
    if seq == "020" and isinstance(value, (int, float)):
        return f"{int(value)} ms"
    return formatted
