#!/usr/bin/env python3
"""
G-Node 独立广播程序 (RK3566)
==============================
本地生成无人机运行识别数据 → GB 46750-2025 编码 →
Service Indication 帧封装 → 写入 sysfs → G-Link 广播

用法:
    python main.py                          # 默认配置
    python main.py --drone-id 0             # 指定无人机编号
    python main.py --interval 0.5           # 发送间隔 (秒)
    python main.py --cobs                   # 启用 COBS 编码 (驱动遇 0x00 截断时)
    python main.py --sysfs /sys/hisys/gt_hmac/vap/tx_domain
"""

import sys
import os
import time
import math
import random
import struct
import argparse
import logging
from dataclasses import dataclass
from typing import Optional, Tuple

# ---- 项目根路径 ----
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common.gb46750_protocol import (
    encode_packet, describe_packet,
    frame_service_indication,
    DATA_TYPE_OPERATIONAL_ID, ITEM_NAME,
)
from common.product_id import generate_test_product_id, validate_product_id
import config

# COBS 编码 (可选, 消除 0x00 以兼容 sysfs C-string 驱动)
try:
    from .cobs import cobs_encode as _cobs_encode
except ImportError:
    # 允许直接 python main.py 运行 (而非 python -m Gnode_rk3566.main)
    from cobs import cobs_encode as _cobs_encode

# ============================================================
# 常量
# ============================================================
DEFAULT_SYSFS = "/sys/hisys/gt_hmac/vap/tx_domain"
DEFAULT_INTERVAL = 1.0   # GB 46750-2025 §5.1.3: ≤1s
DEFAULT_DRONE_ID = 0

# 飞行路径模式
PATH_STRAIGHT = "straight"
PATH_CIRCLE   = "circle"
PATH_FIGURE8  = "figure8"

logger = logging.getLogger("GNode")


# ============================================================
# 飞行路径
# ============================================================

EARTH_RADIUS_M = 6371000.0

def _move_along_heading(lat: float, lon: float,
                        heading_deg: float, distance_m: float
                        ) -> Tuple[float, float]:
    """沿给定航向移动指定距离, 返回新位置 (球面几何)."""
    heading_rad = math.radians(heading_deg)
    lat_rad = math.radians(lat)
    angular_dist = distance_m / EARTH_RADIUS_M

    new_lat_rad = math.asin(
        math.sin(lat_rad) * math.cos(angular_dist) +
        math.cos(lat_rad) * math.sin(angular_dist) * math.cos(heading_rad)
    )
    new_lon_rad = math.radians(lon) + math.atan2(
        math.sin(heading_rad) * math.sin(angular_dist) * math.cos(lat_rad),
        math.cos(angular_dist) - math.sin(lat_rad) * math.sin(new_lat_rad)
    )
    return (math.degrees(new_lat_rad), math.degrees(new_lon_rad))


class FlightPath:
    """飞行路径 (直线 / 圆形 / 8字)."""

    def __init__(self, mode: str = PATH_FIGURE8,
                 start_lat: float = 39.9042, start_lon: float = 116.4074,
                 alt_m: float = 120.0, heading_deg: float = 90.0,
                 speed_ms: float = 10.0, radius_m: float = 300.0,
                 period_s: Optional[float] = None):
        self.mode = mode
        self.start_lat = start_lat
        self.start_lon = start_lon
        self.alt_m = alt_m
        self.heading_deg = heading_deg
        self.speed_ms = speed_ms
        self.radius_m = radius_m
        self.period_s = period_s
        self._elapsed = 0.0
        self._dist = 0.0

    def reset(self, start_lat: Optional[float] = None,
              start_lon: Optional[float] = None,
              heading_deg: Optional[float] = None) -> None:
        """从当前位置平滑开始一条新轨迹。"""
        if start_lat is not None:
            self.start_lat = start_lat
        if start_lon is not None:
            self.start_lon = start_lon
        if heading_deg is not None:
            self.heading_deg = heading_deg % 360.0
        self._elapsed = 0.0
        self._dist = 0.0

    def _local_position(self, forward_m: float, right_m: float,
                        forward_speed: float, right_speed: float,
                        orientation_deg: Optional[float] = None
                        ) -> Tuple[float, float, float, float, float]:
        """将机体前/右方向的平面坐标转换为 WGS-84 位置和航向。"""
        orientation = self.heading_deg if orientation_deg is None else orientation_deg
        h = math.radians(orientation)
        # 航向角以正北为 0°：east=sin(h)，north=cos(h)
        east = forward_m * math.sin(h) + right_m * math.cos(h)
        north = forward_m * math.cos(h) - right_m * math.sin(h)
        distance = math.hypot(east, north)
        bearing = math.degrees(math.atan2(east, north)) % 360.0 if distance else orientation
        lat, lon = _move_along_heading(
            self.start_lat, self.start_lon, bearing, distance)

        east_v = forward_speed * math.sin(h) + right_speed * math.cos(h)
        north_v = forward_speed * math.cos(h) - right_speed * math.sin(h)
        speed = math.hypot(east_v, north_v)
        heading = math.degrees(math.atan2(east_v, north_v)) % 360.0 if speed else bearing
        return lat, lon, self.alt_m, heading, speed

    def update(self, dt: float) -> Tuple[float, float, float, float, float]:
        """推进 dt 秒, 返回 (lat, lon, alt, heading, speed)."""
        self._elapsed += dt
        if self.mode == PATH_STRAIGHT:
            return self._update_straight(dt)
        elif self.mode == PATH_CIRCLE:
            return self._update_circle(dt)
        else:
            return self._update_figure8(dt)

    def _update_straight(self, dt):
        self._dist += self.speed_ms * dt
        return self._local_position(
            self._dist, 0.0, self.speed_ms, 0.0)

    def _update_circle(self, dt):
        omega = (2.0 * math.pi / self.period_s
                 if self.period_s else self.speed_ms / self.radius_m)
        tangent_speed = self.radius_m * omega
        angle = omega * self._elapsed
        # 圆心位于初始航向右侧；t=0 位于切点，切线方向等于当前航向。
        forward = self.radius_m * math.sin(angle)
        right = self.radius_m * (1.0 - math.cos(angle))
        forward_v = tangent_speed * math.cos(angle)
        right_v = tangent_speed * math.sin(angle)
        return self._local_position(forward, right, forward_v, right_v)

    def _update_figure8(self, dt):
        omega = (2.0 * math.pi / self.period_s
                 if self.period_s else self.speed_ms / self.radius_m)
        tangent_speed = self.radius_m * omega
        angle = omega * self._elapsed
        # Gerono 8 字：中心交叉点为起点。坐标系旋转 -45°，使初始
        # 合速度方向与切换前航向一致，避免切换瞬间出现方向跳变。
        forward = self.radius_m * math.sin(angle)
        right = (self.radius_m / 2.0) * math.sin(2.0 * angle)
        forward_v = tangent_speed * math.cos(angle)
        right_v = tangent_speed * math.cos(2.0 * angle)
        return self._local_position(
            forward, right, forward_v, right_v,
            orientation_deg=self.heading_deg - 45.0)


# ============================================================
# 无人机状态
# ============================================================

@dataclass
class DroneState:
    """GB 46750-2025 运行识别信息所需的全部 21 项数据."""
    product_id: str
    registration_id: str
    run_category: int
    uav_class: int
    station_pos_type: int
    station_lon: float
    station_lat: float
    station_alt: float
    longitude: float
    latitude: float
    track_angle: float
    ground_speed: float
    relative_altitude: float
    vertical_speed: float
    geodetic_altitude: float
    pressure_altitude: float
    operation_status: int
    coord_system: int
    horizontal_accuracy: int
    vertical_accuracy: int
    speed_accuracy: int
    timestamp_ms: int
    time_accuracy: int


# ============================================================
# 无人机仿真器 (精简版, 单机)
# ============================================================

class DroneSimulator:
    """
    单架无人机飞行仿真器.
    完整飞行剖面: 地面待命 → 起飞 → 爬升 → 巡航 → 下降 → 降落.
    """

    PHASE_GROUND   = "地面待命"
    PHASE_TAKEOFF  = "垂直起飞"
    PHASE_CLIMB    = "爬升"
    PHASE_CRUISE   = "巡航"
    PHASE_DESCENT  = "下降"
    PHASE_LANDING  = "降落"
    PHASE_LANDED   = "已降落"

    # 阶段时长 (秒)
    PHASE_TIMES = {
        PHASE_GROUND:  3.0,
        PHASE_TAKEOFF: 5.0,
        PHASE_CLIMB:   8.0,
        PHASE_CRUISE:  30.0,   # 巡航久一点, 方便演示
        PHASE_DESCENT:  8.0,
        PHASE_LANDING:  5.0,
        PHASE_LANDED:   5.0,
    }

    # 阶段 → 运行状态
    PHASE_TO_STATUS = {
        PHASE_GROUND:  1,   # 地面
        PHASE_TAKEOFF: 2,   # 空中
        PHASE_CLIMB:   2,
        PHASE_CRUISE:  2,
        PHASE_DESCENT: 2,
        PHASE_LANDING: 1,   # 地面
        PHASE_LANDED:  1,
    }

    def __init__(self, drone_id: str, reg_id: str = "R0000001",
                 uav_class: int = 1, run_category: int = 1,
                 flight_path: Optional[FlightPath] = None):
        ok, err = validate_product_id(drone_id)
        if not ok:
            raise ValueError(f"Invalid product ID: '{drone_id}' - {err}")
        self.drone_id = drone_id
        self.reg_id = reg_id
        self.uav_class = uav_class
        self.run_category = run_category
        self.flight_path = flight_path or FlightPath()

        # 遥控站 = 起飞点
        self.station_lat = self.flight_path.start_lat
        self.station_lon = self.flight_path.start_lon
        self.station_alt = 0.0

        # 动态状态
        self.phase = self.PHASE_GROUND
        self._phase_elapsed = 0.0
        self._lat = self.flight_path.start_lat
        self._lon = self.flight_path.start_lon
        self._alt = 0.0
        self._speed = 0.0
        self._heading = self.flight_path.heading_deg
        self._vs = 0.0  # 垂直速度

    @property
    def cruise_alt(self) -> float:
        return self.flight_path.alt_m

    @property
    def cruise_speed(self) -> float:
        return self.flight_path.speed_ms

    def update(self, dt: float = 1.0):
        """推进仿真 dt 秒."""
        self._phase_elapsed += dt
        phase_duration = self.PHASE_TIMES[self.phase]

        if self.phase == self.PHASE_GROUND:
            self._alt = 0.0
            self._speed = 0.0
            self._vs = 0.0

        elif self.phase == self.PHASE_TAKEOFF:
            p = self._phase_elapsed / phase_duration
            self._alt = 30.0 * p
            self._vs = 5.0
            self._speed = 0.0

        elif self.phase == self.PHASE_CLIMB:
            p = self._phase_elapsed / phase_duration
            self._alt = 30.0 + (self.cruise_alt - 30.0) * p
            self._vs = 5.0
            self._speed = self.cruise_speed * 0.7
            dist = self._speed * dt
            self._lat, self._lon = _move_along_heading(
                self._lat, self._lon, self._heading, dist)

        elif self.phase == self.PHASE_CRUISE:
            lat, lon, alt, heading, speed = self.flight_path.update(dt)
            self._lat, self._lon = lat, lon
            self._alt = alt
            self._heading = heading
            self._speed = speed
            self._vs = 0.0

        elif self.phase == self.PHASE_DESCENT:
            p = self._phase_elapsed / phase_duration
            self._alt = self.cruise_alt * (1.0 - p)
            self._vs = -3.0
            self._speed = self.cruise_speed * 0.5
            dist = self._speed * dt
            self._lat, self._lon = _move_along_heading(
                self._lat, self._lon, self._heading, dist)

        elif self.phase == self.PHASE_LANDING:
            self._alt = 0.0
            p = self._phase_elapsed / phase_duration
            self._speed = self.cruise_speed * 0.3 * (1.0 - p)
            self._vs = 0.0
            dist = self._speed * dt
            self._lat, self._lon = _move_along_heading(
                self._lat, self._lon, self._heading, dist)

        # 阶段切换
        if self._phase_elapsed >= phase_duration:
            phases = list(self.PHASE_TIMES.keys())
            idx = phases.index(self.phase)
            if idx + 1 < len(phases):
                # 巡航阶段开始时重置 FlightPath 内部计时
                next_phase = phases[idx + 1]
                if next_phase == self.PHASE_CRUISE:
                    self.flight_path.start_lat = self._lat
                    self.flight_path.start_lon = self._lon
                    self.flight_path._elapsed = 0.0
                self.phase = next_phase
                self._phase_elapsed = 0.0

        return self

    def get_state(self) -> DroneState:
        """获取当前 GB 46750-2025 运行识别状态."""
        now_ms = int(time.time() * 1000)
        status = self.PHASE_TO_STATUS.get(self.phase, 0)
        press_alt = self._alt + random.uniform(-5.0, 5.0)

        return DroneState(
            product_id=self.drone_id,
            registration_id=self.reg_id,
            run_category=self.run_category,
            uav_class=self.uav_class,
            station_pos_type=0,
            station_lon=self.station_lon,
            station_lat=self.station_lat,
            station_alt=self.station_alt,
            longitude=self._lon,
            latitude=self._lat,
            track_angle=self._heading,
            ground_speed=self._speed,
            relative_altitude=self._alt,
            vertical_speed=self._vs,
            geodetic_altitude=self._alt,
            pressure_altitude=press_alt,
            operation_status=status,
            coord_system=0,
            horizontal_accuracy=9,
            vertical_accuracy=4,
            speed_accuracy=2,
            timestamp_ms=now_ms,
            time_accuracy=6,
        )

    def get_data_items(self, state: DroneState) -> dict:
        """从状态构建 GB 46750 数据项字典."""
        return {
            "001": state.product_id,
            "002": state.registration_id,
            "003": state.run_category,
            "004": state.uav_class,
            "005": state.station_pos_type,
            "006": (state.station_lon, state.station_lat),
            "007": state.station_alt,
            "008": (state.longitude, state.latitude),
            "009": state.track_angle,
            "010": state.ground_speed,
            "011": state.relative_altitude,
            "012": state.vertical_speed,
            "013": state.geodetic_altitude,
            "014": state.pressure_altitude,
            "015": state.operation_status,
            "016": state.coord_system,
            "017": state.horizontal_accuracy,
            "018": state.vertical_accuracy,
            "019": state.speed_accuracy,
            "020": state.timestamp_ms,
            "021": state.time_accuracy,
        }


# ============================================================
# 编队工厂
# ============================================================

UAV_CLASS_NAMES = {0: "微型", 1: "轻型", 2: "小型", 3: "中型", 4: "大型"}
PATH_MODE_NAMES  = {PATH_STRAIGHT: "直线", PATH_CIRCLE: "圆形", PATH_FIGURE8: "8字"}

FLIGHT_CONFIGS = [
    {"mode": PATH_FIGURE8, "heading": 90.0,  "speed": 15.0, "alt": 150.0, "radius": 250.0},
    {"mode": PATH_CIRCLE,  "heading": 45.0,  "speed": 12.0, "alt": 100.0, "radius": 300.0},
    {"mode": PATH_STRAIGHT,"heading": 0.0,   "speed": 8.0,  "alt": 80.0,  "radius": 300.0},
    {"mode": PATH_FIGURE8, "heading": 180.0, "speed": 18.0, "alt": 200.0, "radius": 200.0},
    {"mode": PATH_CIRCLE,  "heading": 270.0, "speed": 10.0, "alt": 120.0, "radius": 400.0},
]

MANUFACTURER_CODES = ["TECH", "SKYW", "ARSN", "DRNQ", "FLTX"]


def create_drone(index: int = 0) -> DroneSimulator:
    """创建一架带飞行路径的无人机仿真器."""
    cfg = FLIGHT_CONFIGS[index % len(FLIGHT_CONFIGS)]
    mfr = MANUFACTURER_CODES[index % len(MANUFACTURER_CODES)]

    drone_id = generate_test_product_id(index, manufacturer_code=mfr)
    reg_id = f"R{index+1:07d}"[:8]
    uav_class = (index % 3) + 1   # 1=轻型, 2=小型, 3=中型

    path = FlightPath(
        mode=cfg["mode"],
        start_lat=39.9042 + (index % 3) * 0.0001,
        start_lon=116.4074 + (index // 3) * 0.0001,
        alt_m=cfg["alt"],
        heading_deg=cfg["heading"],
        speed_ms=cfg["speed"],
        radius_m=cfg["radius"],
    )

    return DroneSimulator(
        drone_id=drone_id,
        reg_id=reg_id,
        uav_class=uav_class,
        run_category=1,
        flight_path=path,
    )


# ============================================================
# sysfs 写入
# ============================================================

def write_sysfs(path: str, data: bytes) -> bool:
    """写入 sysfs, 返回 True/False (调用方负责展示结果)."""
    try:
        fd = os.open(path, os.O_WRONLY)
        n = os.write(fd, data)
        os.close(fd)
        return n == len(data)
    except OSError:
        return False


# ============================================================
# 展示输出
# ============================================================

def fmt_latlon(lat: float, lon: float) -> str:
    """格式化经纬度."""
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lon >= 0 else "W"
    return f"{abs(lat):.6f}°{ns}, {abs(lon):.6f}°{ew}"


def print_header(drone: DroneSimulator, use_cobs: bool = True):
    """打印启动横幅."""
    cfg = drone.flight_path
    print()
    print("=" * 60)
    print("  G-Node 独立广播 — GB 46750-2025 / T/XS 星闪测试规范")
    print("=" * 60)
    print(f"  无人机 ID:  {drone.drone_id}")
    print(f"  登记标志:   {drone.reg_id}")
    print(f"  分类:       {UAV_CLASS_NAMES.get(drone.uav_class, str(drone.uav_class))}")
    print(f"  巡航路径:   {PATH_MODE_NAMES.get(cfg.mode, cfg.mode)}"
          f"  {cfg.speed_ms:.0f}m/s @ {cfg.alt_m:.0f}m")
    print(f"  sysfs:      {DEFAULT_SYSFS}")
    print(f"  COBS:       {'开启 (0x00 安全编码)' if use_cobs else '关闭 (原始二进制)'}")
    print("=" * 60)
    print()


def print_status(frame_count: int, drone: DroneSimulator, state: DroneState,
                 svc_len: int, tx_len: int, ok: bool):
    """打印单次广播状态 (一行)."""
    marker = "OK" if ok else "FAIL"
    size_info = f"SVC={svc_len}B"
    if tx_len != svc_len:
        size_info += f" TX={tx_len}B (+{tx_len - svc_len})"
    print(
        f"  #{frame_count:04d} [{marker}]  "
        f"阶段: {drone.phase:<6s}  |  "
        f"位置: {fmt_latlon(state.latitude, state.longitude)}  |  "
        f"高度: {state.geodetic_altitude:6.1f}m  |  "
        f"速度: {state.ground_speed:5.1f}m/s  |  "
        f"{size_info}",
        flush=True,
    )


# ============================================================
# 入口
# ============================================================

def main(argv=None):
    """运行无界面广播器。

    ``argv`` 允许 GUI 入口在 ``--no-gui`` 模式下复用本程序；直接执行
    本模块时仍从命令行读取参数。
    """
    parser = argparse.ArgumentParser(
        description="G-Node 独立广播 — 本地生成 + 编码 + sysfs 写入",
    )
    parser.add_argument("--drone-id", type=int, default=DEFAULT_DRONE_ID,
                        help=f"无人机编号 0~4, 影响路径和ID (默认: {DEFAULT_DRONE_ID})")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help=f"发送间隔秒 (默认: {DEFAULT_INTERVAL}s, GB要求≤1s)")
    parser.add_argument("--sysfs", type=str, default=DEFAULT_SYSFS,
                        help=f"sysfs tx_domain 路径")
    parser.add_argument("--cobs", action="store_true", default=False,
                        help="启用 COBS 编码, 消除 0x00")
    parser.add_argument("--no-cobs", action="store_false", dest="cobs",
                        help="禁用 COBS 编码 (默认)")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="打印完整帧 hex dump")
    args = parser.parse_args(argv)

    # ---- 日志 ----
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    # ---- 创建无人机 ----
    index = args.drone_id % len(FLIGHT_CONFIGS)
    drone = create_drone(index)
    print_header(drone, use_cobs=args.cobs)

    logger.info("启动广播, Ctrl+C 停止...")
    logger.info(f"发送间隔: {args.interval}s | sysfs: {args.sysfs}")

    frame_count = 0
    ok_count = 0
    fail_count = 0
    start_time = time.time()

    try:
        while True:
            loop_start = time.time()

            # 1. 更新无人机状态
            drone.update(args.interval)
            state = drone.get_state()

            # 2. 编码
            data_items = drone.get_data_items(state)
            gb_packet = encode_packet(data_items, version=config.PROTOCOL_VERSION)

            # 3. Service Indication 帧封装
            svc_frame = frame_service_indication(
                gb_packet,
                msg_type=config.SLB_SERVICE_INDICATION_MSG_TYPE,
                service_uuid=config.SLB_SERVICE_UUID,
            )

            # 4. COBS 编码 (消除 0x00, 兼容 sysfs C-string 驱动)
            if args.cobs:
                tx_data = _cobs_encode(svc_frame)
            else:
                tx_data = svc_frame

            # 5. 写入 sysfs
            ok = write_sysfs(args.sysfs, tx_data)
            frame_count += 1
            if ok:
                ok_count += 1
            else:
                if fail_count == 0:
                    logger.warning(f"sysfs 写入失败! 请确认路径存在: {args.sysfs}")
                fail_count += 1

            # 6. 展示
            print_status(frame_count, drone, state, len(svc_frame), len(tx_data), ok)

            if args.verbose:
                print(f"       TX: {tx_data[:48].hex(' ').upper()}...")

            # 7. 着陆后重新起飞 (循环广播)
            if drone.phase == drone.PHASE_LANDED:
                elapsed = drone._phase_elapsed
                if elapsed >= drone.PHASE_TIMES[drone.PHASE_LANDED]:
                    # 重置所有动态状态, 从头开始飞行剖面
                    drone.phase = drone.PHASE_GROUND
                    drone._phase_elapsed = 0.0
                    drone._lat = drone.flight_path.start_lat
                    drone._lon = drone.flight_path.start_lon
                    drone._alt = 0.0
                    drone._speed = 0.0
                    drone._vs = 0.0
                    drone.flight_path._elapsed = 0.0
                    drone.flight_path._dist = 0.0

            # 7. 精确计时
            elapsed = time.time() - loop_start
            sleep_time = args.interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    except KeyboardInterrupt:
        logger.info("收到中断信号")

    # ---- 统计 ----
    elapsed = time.time() - start_time
    print()
    print("=" * 60)
    print(f"  广播统计")
    print(f"  ------")
    print(f"  总帧数:    {frame_count}")
    print(f"  成功:      {ok_count}")
    print(f"  失败:      {fail_count}")
    print(f"  运行时长:  {elapsed:.1f}s")
    print(f"  平均间隔:  {elapsed/frame_count:.2f}s" if frame_count else "")
    print("=" * 60)


if __name__ == "__main__":
    main()
