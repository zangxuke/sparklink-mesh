#!/usr/bin/env python3
"""
T-Node 运行识别接收解析程序 (RK3566)
=====================================
轮询 /sys/hisys/gt_hmac/vap/rx_domain → 可选 COBS 解码 →
解封 Service Indication 帧 → GB 46750-2025 解析 → 展示

与 G-Node 配对使用:
    G-Node (另一块板): python main.py --cobs
    T-Node (本板):     python main.py --cobs

用法:
    python main.py                      # 默认配置
    python main.py --cobs               # 启用 COBS 解码
    python main.py --interval 0.5       # 轮询间隔 (秒)
    python main.py --sysfs /sys/hisys/gt_hmac/vap/rx_domain
"""

import sys
import os
import time
import struct
import argparse
import logging
from typing import Optional, Tuple, Dict, List

# ---- 项目根路径 ----
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from common.gb46750_protocol import (
    decode_packet, describe_packet,
    unframe_service_indication,
    get_item_name,
    OPERATION_STATUS_NAMES, COORD_SYSTEM_NAMES,
    HORIZONTAL_ACCURACY_NAMES, VERTICAL_ACCURACY_NAMES,
    SPEED_ACCURACY_NAMES, TIME_ACCURACY_NAMES,
    RUN_CATEGORY_NAMES, UAV_CLASS_NAMES,
    STATION_POS_TYPE_NAMES,
)
from common.product_id import validate_product_id
from scanner import run_scan

# COBS 解码 (可选)
try:
    from .cobs import cobs_decode as _cobs_decode
except ImportError:
    from cobs import cobs_decode as _cobs_decode

# ============================================================
# 常量
# ============================================================
DEFAULT_SYSFS = "/sys/hisys/gt_hmac/vap/rx_domain"
DEFAULT_INTERVAL = 1.0

logger = logging.getLogger("TNode")


# ============================================================
# sysfs 读取
# ============================================================

def read_sysfs(path: str) -> Optional[bytes]:
    """读取 sysfs 文件内容，保留 ``0x00`` 帧分隔符。"""
    try:
        with open(path, 'rb') as f:
            data = f.read(4096)
        # 仅去除文本换行；COBS 使用 0x00 作为多帧之间的分隔符，不能移除。
        return data.rstrip(b'\x0a\x0d') if data else None
    except OSError as e:
        logger.error(f"读取 sysfs 失败: {e}")
        return None


def split_service_indication_frames(data: bytes) -> Tuple[List[bytes], bytes]:
    """按 Service Indication 的 DataLen 字段拆分连续原始帧。

    返回 ``(完整帧列表, 未完成的尾部数据)``。帧的先后顺序不影响后续按
    产品 ID（数据项 001）分类的逻辑。
    """
    frames = []
    offset = 0
    while offset + 2 <= len(data):
        # 有些 sysfs 驱动会在完整帧之后补 NUL。NUL 位于帧外时不是数据，
        # 跳过它以便定位下一帧；帧内的 NUL 由 DataLen 保护，不会受影响。
        if data[offset] != config.SLB_SERVICE_INDICATION_MSG_TYPE:
            offset += 1
            continue
        data_len = data[offset + 1]
        frame_len = 2 + data_len  # MsgType(1B) + DataLen(1B) + Content
        if data_len < 2:
            raise ValueError(f"无效 Service Indication DataLen: {data_len}")
        if offset + frame_len > len(data):
            break
        frames.append(data[offset:offset + frame_len])
        offset += frame_len
    # 只有可能是下一帧开头的 0x03 才保留，等待后续数据补全。
    remainder = data[offset:]
    if remainder and remainder[0] != config.SLB_SERVICE_INDICATION_MSG_TYPE:
        remainder = b""
    return frames, remainder


# ============================================================
# 数据项友好显示
# ============================================================

def fmt_data_item(seq: str, value) -> str:
    """格式化单个数据项的显示值."""
    if value is None:
        return "(未发送)"

    if seq == "001":
        return f"'{value}'"
    elif seq == "002":
        return f"'{value}'"
    elif seq == "003":
        return f"{value} ({RUN_CATEGORY_NAMES.get(value, '?')})"
    elif seq == "004":
        return f"{value} ({UAV_CLASS_NAMES.get(value, '?')})"
    elif seq == "005":
        return f"{value} ({STATION_POS_TYPE_NAMES.get(value, '?')})"
    elif seq in ("006", "008"):
        lon, lat = value
        return f"lon={lon:.6f}°, lat={lat:.6f}°"
    elif seq in ("007", "013", "014"):
        return f"{value:.1f}m" if value is not None else "未知"
    elif seq == "009":
        return f"{value:.1f}°" if value is not None else "未知"
    elif seq == "010":
        return f"{value:.1f} m/s" if value is not None else "未知"
    elif seq == "011":
        return f"{value:.1f}m" if value is not None else "未知"
    elif seq == "012":
        return f"{value:.1f} m/s" if value is not None else "未知"
    elif seq == "015":
        return f"{value} ({OPERATION_STATUS_NAMES.get(value, '?')})"
    elif seq == "016":
        return f"{value} ({COORD_SYSTEM_NAMES.get(value, '?')})"
    elif seq == "017":
        return f"{value} ({HORIZONTAL_ACCURACY_NAMES.get(value, '?')})"
    elif seq == "018":
        return f"{value} ({VERTICAL_ACCURACY_NAMES.get(value, '?')})"
    elif seq == "019":
        return f"{value} ({SPEED_ACCURACY_NAMES.get(value, '?')})"
    elif seq == "020":
        if value is not None:
            ts = time.strftime('%Y-%m-%d %H:%M:%S',
                               time.localtime(value / 1000.0))
            return f"{value} ms ({ts})"
        return "未知"
    elif seq == "021":
        return f"{value} ({TIME_ACCURACY_NAMES.get(value, '?')})"
    else:
        return str(value)


# ============================================================
# 展示
# ============================================================

def print_header(sysfs_path: str, use_cobs: bool):
    """打印启动横幅."""
    print()
    print("=" * 60)
    print("  T-Node 运行识别接收解析 — GB 46750-2025")
    print("=" * 60)
    print(f"  sysfs:      {sysfs_path}")
    print(f"  COBS:       {'开启 (自动解码)' if use_cobs else '关闭 (原始二进制)'}")
    print(f"  轮询间隔:   {DEFAULT_INTERVAL}s")
    print("=" * 60)
    print()
    print("  等待 G-Node 广播数据...")
    print()


def print_packet(frame_count: int, raw: bytes, decoded: dict,
                 product_ok: Optional[bool], use_cobs: bool):
    """打印单次接收报文的完整解析."""
    items = decoded.get('items', {})

    # ── 标题行 ──
    print(f"[RX #{frame_count:04d}] " + "─" * 48)

    # ── 原始字节 ──
    hex_str = raw.hex(' ').upper()
    if len(raw) <= 64:
        print(f"  原始 ({len(raw)}B): {hex_str}")
    else:
        print(f"  原始 ({len(raw)}B): {hex_str[:96]}...")
        # 换行继续
        for i in range(64, len(raw), 64):
            chunk = raw[i:i+64].hex(' ').upper()
            print(f"         {chunk}")

    # ── 帧头信息 ──
    svc_uuid = decoded.get('_svc_uuid')
    version = decoded.get('version', '?')
    data_len = decoded.get('data_length', '?')
    uuid_str = f"0x{svc_uuid:04X}" if isinstance(svc_uuid, int) else "?"
    print(f"  UUID: {uuid_str} | 版本: V1.{version} | 数据长度: {data_len}B")

    # COBS 状态
    if use_cobs:
        print(f"  COBS: 已解码")

    # ── 分隔 ──
    print(f"  " + "─" * 48)

    # ── 21 项数据 ──
    for seq in [f"{i:03d}" for i in range(1, 22)]:
        name = get_item_name(seq)
        value = items.get(seq)
        display = fmt_data_item(seq, value)
        print(f"  [{seq}] {name:<14s}\t{display}")

    print()


# ============================================================
# 入口
# ============================================================

def main(argv=None):
    """运行无界面接收器。

    ``argv`` 便于 GUI 入口在 ``--no-gui`` 模式下复用本程序；直接执行
    本模块时保持使用命令行参数的原有行为。
    """
    parser = argparse.ArgumentParser(
        description="T-Node 运行识别接收解析 — rx_domain 轮询 + GB 46750 解析",
    )
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help=f"轮询间隔秒 (默认: {DEFAULT_INTERVAL}s)")
    parser.add_argument("--sysfs", type=str, default=DEFAULT_SYSFS,
                        help=f"sysfs rx_domain 路径")
    parser.add_argument("--cobs", action="store_true", default=False,
                        help="启用 COBS 解码 (G-Node 侧使用 --cobs 时开启)")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="打印完整原始 hex dump")
    parser.add_argument("--scan-interval", type=float, default=0.0,
                        help="无线扫描间隔（秒）；0 表示关闭，默认关闭")
    parser.add_argument("--scan-interface", default="vap0",
                        help="执行 iwpriv 的无线接口名，默认 vap0")
    parser.add_argument("--scan-request", default="scan 5.2G 5.4G 5.8G",
                        help="传给 iwpriv cfg 的完整扫描参数")
    parser.add_argument("--scan-timeout", type=float, default=5.0,
                        help="单次无线扫描超时（秒），默认 5")
    args = parser.parse_args(argv)
    if args.scan_interval < 0:
        parser.error("--scan-interval 必须大于或等于 0")
    if args.scan_timeout <= 0:
        parser.error("--scan-timeout 必须大于 0")

    # ---- 日志 ----
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    # ---- 预检 ----
    if not os.path.exists(args.sysfs):
        logger.error(f"sysfs 路径不存在: {args.sysfs}")
        logger.error("请确认内核模块已加载: lsmod | grep gt_hmac")
        sys.exit(1)

    print_header(args.sysfs, args.cobs)
    logger.info(f"开始轮询 {args.sysfs}, 间隔 {args.interval}s")
    logger.info("Ctrl+C 停止")

    frame_count = 0
    last_data: Optional[bytes] = None
    raw_buffer = b""
    next_scan = time.monotonic()
    start_time = time.time()

    try:
        while True:
            loop_start = time.time()

            if args.scan_interval and time.monotonic() >= next_scan:
                try:
                    run_scan(args.scan_interface, args.scan_request,
                             args.scan_timeout)
                except RuntimeError as exc:
                    logger.error("无线扫描无法执行: %s", exc)
                next_scan = time.monotonic() + args.scan_interval

            # 1. 读取 sysfs
            data = read_sysfs(args.sysfs)

            # 2. 跳过空数据或重复数据
            if not data or data == last_data:
                elapsed = time.time() - loop_start
                sleep_time = args.interval - elapsed
                if sleep_time > 0:
                    time.sleep(sleep_time)
                continue

            last_data = data
            if args.cobs:
                # 多帧以 0x00 分隔；兼容驱动剥离最后一个分隔符的情况。
                raw_frames = [
                    _cobs_decode(encoded + b'\x00')
                    for encoded in data.split(b'\x00') if encoded
                ]
            else:
                raw_buffer += data
                raw_frames, raw_buffer = split_service_indication_frames(raw_buffer)

            for raw_payload in raw_frames:
                frame_count += 1
                try:
                    if args.cobs and args.verbose:
                        logger.debug(f"COBS 解码后: {len(raw_payload)}B")

                    # 4. 解封 Service Indication 帧
                    msg_type, service_uuid, gb_payload = \
                        unframe_service_indication(raw_payload)

                    # 5. 解码 GB 46750-2025 数据包
                    decoded = decode_packet(gb_payload)
                    decoded['_svc_uuid'] = service_uuid
                    decoded['_msg_type'] = msg_type

                    # 6. 校验产品 ID
                    pid = decoded.get('items', {}).get('001')
                    if pid:
                        ok, _ = validate_product_id(str(pid))
                    else:
                        ok = None

                    # 7. 展示
                    print_packet(frame_count, raw_payload, decoded, ok, args.cobs)

                except (ValueError, struct.error, IndexError) as e:
                    logger.error(f"[RX #{frame_count:04d}] 解析失败: {e}")
                    logger.info(
                        f"  原始 ({len(raw_payload)}B): "
                        f"{raw_payload[:64].hex(' ').upper()}...")

            # 8. 精确计时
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
    print(f"  T-Node 接收统计")
    print(f"  ------")
    print(f"  接收报文:  {frame_count}")
    print(f"  运行时长:  {elapsed:.1f}s")
    print(f"  平均间隔:  {elapsed/frame_count:.2f}s" if frame_count else "")
    print("=" * 60)


if __name__ == "__main__":
    main()
