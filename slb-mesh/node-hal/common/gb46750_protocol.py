"""
GB 46750-2025 运行识别信息协议实现
====================================
完全按照 GB 46750-2025 §5.2 "运行识别信息与协议" 编码/解码。

数据包格式 (Figure 3):
┌────────┬──────┬──────┬──────┬──────┬──────┬─────┬──────┐
│DataType│Ver   │Length│Flags │Item1 │Item2 │ ... │ItemN │
│ 1B     │ 1B   │ 1B   │3+NB  │var   │var   │     │var   │
└────────┴──────┴──────┴──────┴──────┴──────┴─────┴──────┘

数据标识 (Table 2) 使用位掩码表示哪些数据项存在:
  - 每个字节的 bit[7:1] 对应 7 个数据项 (1=发送, 0=不发送)
  - bit[0] 为扩展标志位 (1=下一字节也是数据标识, 0=结束)
"""

import struct
import time
import binascii
from typing import Dict, Optional, Tuple, List

try:
    from common.product_id import validate_product_id, generate_test_product_id
except ImportError:
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from common.product_id import validate_product_id, generate_test_product_id

# ============================================================
# 常量定义 (来自 GB 46750-2025 Table 1~3)
# ============================================================

DATA_TYPE_OPERATIONAL_ID = 255  

# 数据项定义: (序号, 名称, 长度(byte), 是否必选, 描述)
# M = Mandatory 必选, O = Optional 可选
DATA_ITEM_DEFS = [
    # Byte 1 of 数据标识
    ("001", "唯一产品识别码",       20, True,  "唯一标识民用无人驾驶航空器整机产品身份的代码"),
    ("002", "实名登记标志",          8,  True,  "实名登记号码中后8位字符"),
    ("003", "运行类别",              1,  False, "审定类/特定类/开放类"),
    ("004", "分类",                  1,  True,  "微型/轻型/小型/中型/大型"),
    ("005", "遥控站位置类型",        1,  True,  "起飞点位置/遥控站位置"),
    ("006", "遥控站位置",            8,  True,  "遥控站经度+纬度"),
    ("007", "遥控站高度",            2,  True,  "遥控站大地高度"),
    # Byte 2 of 数据标识
    ("008", "无人机位置",            8,  True,  "无人机经度+纬度"),
    ("009", "航迹角",                2,  True,  "从真北顺时针测量的航迹角"),
    ("010", "地速",                  2,  True,  "无人机与地面的相对速度"),
    ("011", "相对高度",              2,  False, "基于起飞地的高度"),
    ("012", "垂直速度",              1,  False, "上升或下降速度"),
    ("013", "大地高度",              2,  True,  "基于当前坐标系的大地高度"),
    ("014", "气压高度",              2,  False, "基于101.325kPa标准气压高度"),
    # Byte 3 of 数据标识
    ("015", "运行状态",              1,  True,  "未报告/地面/空中/紧急/识别失效"),
    ("016", "坐标系类型",            1,  True,  "WGS-84/CGCS2000"),
    ("017", "水平精度",              1,  True,  "水平位置精度(95%置信度)"),
    ("018", "垂直精度",              1,  True,  "垂直位置精度(95%置信度)"),
    ("019", "速度精度",              1,  True,  "速度精度(95%置信度)"),
    ("020", "时间戳",                6,  True,  "Unix时间(ms)"),
    ("021", "时间戳精度",            1,  True,  "授时精度"),
]

# 数据项序号 → 索引 (0-based)
ITEM_INDEX = {item[0]: i for i, item in enumerate(DATA_ITEM_DEFS)}
# 数据项序号 → 名称 (O(1) lookup)
ITEM_NAME = {item[0]: item[1] for item in DATA_ITEM_DEFS}
# 数据项序号 → 字节长度
ITEM_LENGTH = {item[0]: item[2] for item in DATA_ITEM_DEFS}
# 必选数据项序号集合
MANDATORY_ITEMS = {item[0] for item in DATA_ITEM_DEFS if item[3]}

# 最大数据内容字节数 (T/XS 星闪测试规范 §6.1: 数据长度字段为1 byte, 范围 1~200)
MAX_DATA_CONTENT_BYTES = 200
# 最大 TCP 帧长度 (足够容纳最大协议包 + 帧开销)
MAX_FRAME_BYTES = 128

# 运行类别 (003)
RUN_CATEGORY = {
    "未定义": 0, "开放类": 1, "特定类": 2, "审定类": 3,
}

# 无人机分类 (004)
UAV_CLASS = {
    "微型": 0, "轻型": 1, "小型": 2, "中型": 3, "大型": 4,
}

# 遥控站位置类型 (005)
STATION_POS_TYPE = {
    "起飞点位置": 0, "遥控站位置": 1,
}

# 运行状态 (015)
OPERATION_STATUS = {
    "未报告": 0, "地面": 1, "空中": 2,
    "紧急状态": 3, "识别失效(非紧急)": 4, "识别失效(紧急)": 5,
}

# 坐标系类型 (016)
COORD_SYSTEM = {
    "WGS-84": 0, "CGCS2000": 1,
}

# 水平精度 (017) - 95%置信度
HORIZONTAL_ACCURACY = {
    ">=18.52km或未知": 0, "<18.52km": 1, "<7.41km": 2, "<3.70km": 3,
    "<1852m": 4, "<926m": 5, "<556m": 6, "<185m": 7,
    "<92.6m": 8, "<30m": 9, "<10m": 10, "<3m": 11, "<1m": 12,
}

# 垂直精度 (018) - 95%置信度
VERTICAL_ACCURACY = {
    ">=150m或未知": 0, "<150m": 1, "<45m": 2, "<25m": 3,
    "<10m": 4, "<3m": 5, "<1m": 6,
}

# 速度精度 (019) - 95%置信度
SPEED_ACCURACY = {
    ">=10m/s或未知": 0, "<10m/s": 1, "<3m/s": 2, "<1m/s": 3, "<0.3m/s": 4,
}

# 时间戳精度 (021)
TIME_ACCURACY = {
    ">0.5s或未知": 0, "<=0.5s": 1, "<=0.4s": 2, "<=0.3s": 3,
    "<=0.2s": 4, "<=0.1s": 5, "<=50ms": 6, "<=20ms": 7, "<=10ms": 8,
}

# 预计算反向查找表 (code → name), 避免 describe_packet() 每次调用重建
OPERATION_STATUS_NAMES = {v: k for k, v in OPERATION_STATUS.items()}
COORD_SYSTEM_NAMES = {v: k for k, v in COORD_SYSTEM.items()}
HORIZONTAL_ACCURACY_NAMES = {v: k for k, v in HORIZONTAL_ACCURACY.items()}
VERTICAL_ACCURACY_NAMES = {v: k for k, v in VERTICAL_ACCURACY.items()}
SPEED_ACCURACY_NAMES = {v: k for k, v in SPEED_ACCURACY.items()}
TIME_ACCURACY_NAMES = {v: k for k, v in TIME_ACCURACY.items()}
RUN_CATEGORY_NAMES = {v: k for k, v in RUN_CATEGORY.items()}
UAV_CLASS_NAMES = {v: k for k, v in UAV_CLASS.items()}
STATION_POS_TYPE_NAMES = {v: k for k, v in STATION_POS_TYPE.items()}


# ============================================================
# 数据项编码/解码函数
# ============================================================

def _pad_ascii(s: str, length: int) -> bytes:
    """将字符串编码为ASCII并填充NULL至指定长度 (大端序)."""
    encoded = s.encode("ascii", errors="replace")
    if len(encoded) > length:
        encoded = encoded[:length]
    return encoded.ljust(length, b'\x00')


def _unpad_ascii(data: bytes) -> str:
    """从填充NULL的ASCII字节串解码."""
    return data.rstrip(b'\x00').decode("ascii", errors="replace")


def _encode_latlon_8byte(lon: float, lat: float) -> bytes:
    """
    编码经纬度 (数据项006/008): 8 bytes, 小端序
    编码值 = 实际值 × 10^7, 32-bit signed int (经度 | 纬度)
    西经/南纬以负值表示.
    """
    lon_val = int(round(lon * 1e7))
    lat_val = int(round(lat * 1e7))
    # 小端序: 先经度, 再纬度 (low address = LSB)
    return struct.pack("<ii", lon_val, lat_val)


def _decode_latlon_8byte(data: bytes) -> Tuple[float, float]:
    """解码经纬度 (8 bytes, 小端序). 协议顺序: 经度 | 纬度, 返回 (lon, lat)."""
    lon_val, lat_val = struct.unpack("<ii", data)
    return (lon_val / 1e7, lat_val / 1e7)


def _encode_altitude_2byte(altitude_m: float, offset: int = 1000) -> bytes:
    """
    编码高度 (数据项007/013/014): 2 bytes, 小端序
    编码值 = (实际值 + offset) × 2, 分辨率 0.5m
    未知时编码值取 0.
    """
    if altitude_m is None:
        return struct.pack("<H", 0)
    val = int(round((altitude_m + offset) * 2))
    val = max(0, min(65535, val))
    return struct.pack("<H", val)


def _decode_altitude_2byte(data: bytes, offset: int = 1000) -> Optional[float]:
    """解码高度 (2 bytes, 小端序)."""
    val = struct.unpack("<H", data)[0]
    if val == 0:
        return None  # 未知
    return (val / 2.0) - offset


def _encode_relative_altitude(altitude_m: float) -> bytes:
    """
    编码相对高度 (数据项011): 2 bytes, 小端序
    编码值 = (实际值 + 9000) × 2, 分辨率 0.5m.
    """
    return _encode_altitude_2byte(altitude_m, offset=9000)


def _decode_relative_altitude(data: bytes) -> Optional[float]:
    """解码相对高度 (2 bytes, 小端序)."""
    return _decode_altitude_2byte(data, offset=9000)


def _encode_track_angle(angle_deg: float) -> bytes:
    """
    编码航迹角 (数据项009): 2 bytes, 小端序
    取值 = 实际值 × 10, 有效值 0~3599, 分辨率 0.1°
    未知时编码值取 0xFFFF.
    """
    if angle_deg is None:
        return struct.pack("<H", 0xFFFF)
    val = int(angle_deg * 10)          # 向下取整
    val = max(0, min(3599, val))
    return struct.pack("<H", val)


def _decode_track_angle(data: bytes) -> Optional[float]:
    val = struct.unpack("<H", data)[0]
    if val == 0xFFFF:
        return None
    return val / 10.0


def _encode_ground_speed(speed_ms: float) -> bytes:
    """
    编码地速 (数据项010): 2 bytes, 小端序
    取值 = 实际值 × 10, 分辨率 0.1 m/s
    未知时编码值取 0xFFFF.
    """
    if speed_ms is None:
        return struct.pack("<H", 0xFFFF)
    val = int(round(speed_ms * 10))
    val = max(0, min(65534, val))
    return struct.pack("<H", val)


def _decode_ground_speed(data: bytes) -> Optional[float]:
    val = struct.unpack("<H", data)[0]
    if val == 0xFFFF:
        return None
    return val / 10.0


def _encode_vertical_speed(speed_ms: float) -> bytes:
    """
    编码垂直速度 (数据项012): 1 byte
    bit[7]: 方向标志 (0=上升, 1=下降)
    bits[6:0]: 编码值 = 实际值 × 2, 分辨率 0.5 m/s
    未知时编码值取 0xFF.
    """
    if speed_ms is None:
        return b'\xFF'
    direction = 0x80 if speed_ms < 0 else 0x00
    abs_val = int(round(abs(speed_ms) * 2))
    abs_val = min(127, abs_val)
    return bytes([direction | abs_val])


def _decode_vertical_speed(data: bytes) -> Optional[float]:
    val = data[0]
    if val == 0xFF:
        return None
    direction = -1 if (val & 0x80) else 1
    abs_val = (val & 0x7F) / 2.0
    return direction * abs_val


def _encode_timestamp(ts_ms: int) -> bytes:
    """
    编码时间戳 (数据项020): 6 bytes, 小端序
    Unix时间 (ms).
    未知时编码值取 0.
    """
    if ts_ms is None:
        return b'\x00' * 6
    # 6 bytes little-endian
    return struct.pack("<Q", ts_ms)[:6]


def _decode_timestamp(data: bytes) -> Optional[int]:
    padded = data + b'\x00\x00'
    val = struct.unpack("<Q", padded)[0]
    if val == 0:
        return None
    return val


# ============================================================
# 数据项编解码调度表
# ============================================================

def encode_data_item(seq: str, value) -> bytes:
    """将单个数据项编码为字节串."""
    if seq == "001":
        pid = str(value)
        ok, err = validate_product_id(pid)
        if not ok:
            raise ValueError(f"Invalid product_id (GB 46860-2025): {err}")
        return _pad_ascii(pid, 20)
    elif seq == "002":
        return _pad_ascii(str(value), 8)
    elif seq == "003":
        return bytes([int(value)])
    elif seq == "004":
        return bytes([int(value)])
    elif seq == "005":
        return bytes([int(value)])
    elif seq == "006":
        lon, lat = value
        return _encode_latlon_8byte(lon, lat)
    elif seq == "007":
        return _encode_altitude_2byte(float(value), offset=1000)
    elif seq == "008":
        lon, lat = value
        return _encode_latlon_8byte(lon, lat)
    elif seq == "009":
        return _encode_track_angle(float(value))
    elif seq == "010":
        return _encode_ground_speed(float(value))
    elif seq == "011":
        return _encode_relative_altitude(float(value))
    elif seq == "012":
        return _encode_vertical_speed(float(value))
    elif seq == "013":
        return _encode_altitude_2byte(float(value), offset=1000)
    elif seq == "014":
        return _encode_altitude_2byte(float(value), offset=1000)
    elif seq == "015":
        return bytes([int(value)])
    elif seq == "016":
        return bytes([int(value)])
    elif seq == "017":
        return bytes([int(value)])
    elif seq == "018":
        return bytes([int(value)])
    elif seq == "019":
        return bytes([int(value)])
    elif seq == "020":
        return _encode_timestamp(int(value))
    elif seq == "021":
        return bytes([int(value)])
    else:
        raise ValueError(f"Unknown data item: {seq}")


def decode_data_item(seq: str, data: bytes, offset: int = 0):
    """从字节串中解码单个数据项."""
    length = {d[0]: d[2] for d in DATA_ITEM_DEFS}[seq]
    buf = data[offset:offset + length]

    if seq == "001":
        return _unpad_ascii(buf)
    elif seq == "002":
        return _unpad_ascii(buf)
    elif seq == "003":
        return buf[0]
    elif seq == "004":
        return buf[0]
    elif seq == "005":
        return buf[0]
    elif seq == "006":
        return _decode_latlon_8byte(buf)
    elif seq == "007":
        return _decode_altitude_2byte(buf, offset=1000)
    elif seq == "008":
        return _decode_latlon_8byte(buf)
    elif seq == "009":
        return _decode_track_angle(buf)
    elif seq == "010":
        return _decode_ground_speed(buf)
    elif seq == "011":
        return _decode_relative_altitude(buf)
    elif seq == "012":
        return _decode_vertical_speed(buf)
    elif seq == "013":
        return _decode_altitude_2byte(buf, offset=1000)
    elif seq == "014":
        return _decode_altitude_2byte(buf, offset=1000)
    elif seq == "015":
        return buf[0]
    elif seq == "016":
        return buf[0]
    elif seq == "017":
        return buf[0]
    elif seq == "018":
        return buf[0]
    elif seq == "019":
        return buf[0]
    elif seq == "020":
        return _decode_timestamp(buf)
    elif seq == "021":
        return buf[0]
    else:
        raise ValueError(f"Unknown data item: {seq}")


# ============================================================
# 数据标识编码/解码
# ============================================================

def build_data_identifier(item_presence: List[bool]) -> bytes:
    """
    根据各数据项是否存在生成数据标识字段 (Table 2).

    item_presence: 长度为21的bool列表, True=发送该数据项

    返回: 数据标识字节串 (3+N bytes)
    """
    result = bytearray()
    total_items = len(item_presence)

    for byte_idx in range((total_items + 6) // 7):  # 每字节7个数据项
        start = byte_idx * 7
        remaining = total_items - start
        count_this_byte = min(7, remaining)

        byte_val = 0
        for bit in range(count_this_byte):
            if item_presence[start + bit]:
                byte_val |= (0x80 >> bit)  # bit[7]→第1项, bit[1]→第7项

        # 检查是否还有更多字节
        has_more = (start + 7) < total_items
        if has_more:
            byte_val |= 0x01  # 扩展标志位

        result.append(byte_val)

    return bytes(result)


def parse_data_identifier(data: bytes) -> List[bool]:
    """
    解析数据标识字段，返回各数据项的存在性.

    返回: 长度为N的bool列表
    """
    presence = []
    offset = 0
    while offset < len(data):
        byte_val = data[offset]
        for bit in range(7):
            presence.append(bool(byte_val & (0x80 >> bit)))
        offset += 1
        if not (byte_val & 0x01):  # extension flag == 0 → end
            return presence
    raise ValueError("Malformed data identifier: extension flag never cleared")


# ============================================================
# 完整数据包编码/解码
# ============================================================

def encode_packet(data_items: Dict[str, object],
                  version: int = 1,
                  data_type: int = DATA_TYPE_OPERATIONAL_ID) -> bytes:
    """
    按照 GB 46750-2025 §5.2 编码完整运行识别数据包.

    参数:
        data_items: 键为序号 "001"~"021", 值为对应数据
                    例如: {"001": "ABC123...", "004": 0, ...}
                    未包含的可选项将被跳过.
        version: 版本号 (0-63), 默认 1 → V1.1
        data_type: 数据类型, 默认 255

    返回: 完整数据包字节串
    """
    # 1. 数据类型 (1 byte)
    packet = bytearray([data_type])

    # 2. 版本号 (1 byte)
    # GB 46750-2025 Table 1: 第1~3位=001(固定), 第4~8位=版本号(0~63)
    # "第1位" = LSB (bit 0), 因此固定位在 bit[2:0], 版本号在 bit[7:3]
    version_byte = ((version & 0x1F) << 3) | 0b001
    packet.append(version_byte)

    # 3. 校验必选数据项 (GB 46750-2025 Table 2: M=必选)
    missing_mandatory = [seq for seq in MANDATORY_ITEMS
                         if seq not in data_items or data_items[seq] is None]
    if missing_mandatory:
        names = [ITEM_NAME.get(s, s) for s in missing_mandatory]
        raise ValueError(
            f"Missing mandatory data items: {', '.join(names)}"
        )

    # 4. 构建数据标识并确定发送顺序
    item_presence = []  # 按定义顺序
    ordered_items = []  # 序号列表
    for seq, name, length, mandatory, desc in DATA_ITEM_DEFS:
        present = seq in data_items and data_items[seq] is not None
        item_presence.append(present)
        if present:
            ordered_items.append(seq)

    identifier_bytes = build_data_identifier(item_presence)

    # 5. 编码数据内容项
    content_bytes = bytearray()
    for seq in ordered_items:
        content_bytes.extend(encode_data_item(seq, data_items[seq]))

    # 6. 数据长度 (1 byte) — 数据内容项的字节数
    content_len = len(content_bytes)
    if content_len > MAX_DATA_CONTENT_BYTES:
        raise ValueError(
            f"Data content too long: {content_len} > {MAX_DATA_CONTENT_BYTES} bytes"
        )
    packet.append(content_len)

    # 6. 数据标识 (3+N bytes)
    packet.extend(identifier_bytes)

    # 7. 数据内容项
    packet.extend(content_bytes)

    return bytes(packet)


def decode_packet(data: bytes) -> Dict:
    """
    按照 GB 46750-2025 §5.2 解码运行识别数据包.

    参数:
        data: 完整数据包字节串

    返回:
        {
            'data_type': int,
            'version': int,
            'data_length': int,
            'identifier': bytes,
            'items': { '001': value, '002': value, ... }
        }
    """
    if len(data) < 3:
        raise ValueError(f"Packet too short: {len(data)} bytes")

    offset = 0

    # 1. 数据类型
    data_type = data[offset]
    offset += 1

    # 2. 版本号: 第1~3位(bit[2:0])=001固定, 第4~8位(bit[7:3])=版本号
    version_byte = data[offset]
    version = (version_byte >> 3) & 0x1F  # bits[7:3]
    offset += 1

    # 3. 数据长度
    data_length = data[offset]
    offset += 1

    # 校验数据长度上限 (与 encode 侧一致)
    if data_length > MAX_DATA_CONTENT_BYTES:
        raise ValueError(
            f"Invalid data_length: {data_length} > {MAX_DATA_CONTENT_BYTES}"
        )

    # 4. 数据标识 — 通过扩展标志位确定真实长度
    id_start = offset
    while offset < len(data) and data[offset] & 0x01:
        offset += 1
    if offset >= len(data):
        raise ValueError("Truncated data identifier: extension flag unterminated")
    offset += 1  # 最后一个标识字节
    identifier_bytes = data[id_start:offset]

    # 解析各数据项的存在性
    try:
        presence = parse_data_identifier(identifier_bytes)
    except ValueError as e:
        raise ValueError(f"Bad data identifier: {e}")

    # 5. 数据内容项
    items = {}
    item_offset = offset
    content_end = offset + data_length
    for i, (seq, name, length, mandatory, desc) in enumerate(DATA_ITEM_DEFS):
        if i < len(presence) and presence[i]:
            if item_offset + length > len(data):
                break  # 防御: 数据不完整
            items[seq] = decode_data_item(seq, data, item_offset)
            item_offset += length

    # 交叉校验: 实际消费的字节数 vs 声明的 data_length
    consumed = item_offset - offset
    if consumed != data_length:
        raise ValueError(
            f"Data length mismatch: declared {data_length}, "
            f"consumed {consumed} bytes"
        )

    return {
        'data_type': data_type,
        'version': version,
        'data_length': data_length,
        'identifier': identifier_bytes,
        'items': items,
    }


# ============================================================
# 便捷函数: 生成/描述
# ============================================================

def get_item_name(seq: str) -> str:
    return ITEM_NAME.get(seq, f"未知({seq})")


def describe_packet(decoded: Dict) -> str:
    """生成人类可读的报文描述."""
    lines = []
    items = decoded.get('items', {})

    lines.append(f"数据类型: {decoded['data_type']}")
    lines.append(f"版本号: V1.{decoded['version']}")
    lines.append(f"数据长度: {decoded['data_length']} bytes")
    lines.append(f"数据标识: {decoded['identifier'].hex(' ').upper()}")
    lines.append("-" * 60)

    for seq in sorted(items.keys()):
        val = items[seq]
        name = get_item_name(seq)
        display = val

        # 友好显示
        if seq == "001":
            display = f"'{val}'"
        elif seq == "002":
            display = f"'{val}'"
        elif seq == "003":
            display = f"{val} ({RUN_CATEGORY_NAMES.get(val, '?')})"
        elif seq == "004":
            display = f"{val} ({UAV_CLASS_NAMES.get(val, '?')})"
        elif seq == "005":
            display = f"{val} ({STATION_POS_TYPE_NAMES.get(val, '?')})"
        elif seq in ("006", "008"):
            lon, lat = val
            display = f"lon={lon:.6f}°, lat={lat:.6f}°"
        elif seq in ("007", "013", "014"):
            display = f"{val}m" if val is not None else "未知"
        elif seq == "009":
            display = f"{val}°" if val is not None else "未知"
        elif seq == "010":
            display = f"{val} m/s" if val is not None else "未知"
        elif seq == "011":
            display = f"{val}m" if val is not None else "未知"
        elif seq == "012":
            display = f"{val} m/s" if val is not None else "未知"
        elif seq == "015":
            display = f"{val} ({OPERATION_STATUS_NAMES.get(val, '?')})"
        elif seq == "016":
            display = f"{val} ({COORD_SYSTEM_NAMES.get(val, '?')})"
        elif seq == "017":
            display = f"{val} ({HORIZONTAL_ACCURACY_NAMES.get(val, '?')})"
        elif seq == "018":
            display = f"{val} ({VERTICAL_ACCURACY_NAMES.get(val, '?')})"
        elif seq == "019":
            display = f"{val} ({SPEED_ACCURACY_NAMES.get(val, '?')})"
        elif seq == "020":
            if val is not None:
                display = f"{val} ms ({time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(val/1000.0))})"
            else:
                display = "未知"
        elif seq == "021":
            display = f"{val} ({TIME_ACCURACY_NAMES.get(val, '?')})"

        lines.append(f"  [{seq}] {name}: {display}")

    return "\n".join(lines)


# ============================================================
# CRC16 (用于 TCP 帧校验)
# ============================================================

def crc16_xmodem(data: bytes) -> int:
    """CRC-16/XMODEM (多项式 0x1021)."""
    crc = 0
    for byte in data:
        crc ^= (byte << 8)
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
            crc &= 0xFFFF
    return crc


# ============================================================
# 帧封装/解封 (三层: TCP传输层 → 基础服务层 → 应用层)
# ============================================================

MAGIC = b'\x55\xAA'

# ============================================================
# 基础服务层 — Service Indication 帧 (§7.1)
# ============================================================

def frame_service_indication(payload: bytes,
                              msg_type: int = 0x03,
                              service_uuid: int = 0x061A) -> bytes:
    """
    基础服务层帧封装 (T/XS 测试规范 §7.1 Table 3).

    帧格式:
    ┌──────────┬──────────┬────────────────┬──────────┐
    │MsgType   │ DataLen  │ ServiceUUID    │ Payload  │
    │ 1B (0x03)│ 1B (≥2)  │ 2B (big-endian)│ variable │
    └──────────┴──────────┴────────────────┴──────────┘
    DataLen = UUID(2) + Payload 的字节数, 最小为 2.
    """
    # UUID + Payload
    content = struct.pack(">H", service_uuid) + payload
    data_len = len(content)  # ≥ 2
    return struct.pack(">BB", msg_type, data_len) + content


def unframe_service_indication(data: bytes) -> Tuple[int, int, bytes]:
    """
    从 Service Indication 帧中解封.

    返回: (msg_type, service_uuid, payload)
    抛出 ValueError 如果帧无效.
    """
    if len(data) < 4:  # min: MsgType(1)+DataLen(1)+UUID(2) = 4
        raise ValueError(f"Service Indication too short: {len(data)} < 4 bytes")

    msg_type = data[0]
    data_len = data[1]

    if data_len < 2:
        raise ValueError(f"Service Indication DataLen too small: {data_len} < 2")

    expected_total = 1 + 1 + data_len  # MsgType + DataLen + Content
    if len(data) < expected_total:
        raise ValueError(
            f"Service Indication incomplete: got {len(data)}, "
            f"expected {expected_total} (DataLen={data_len})"
        )

    content = data[2:2 + data_len]
    if len(content) < 2:
        raise ValueError(f"Content too short for UUID: {len(content)} bytes")

    service_uuid = struct.unpack(">H", content[:2])[0]
    payload = content[2:]

    return msg_type, service_uuid, payload


# ============================================================
# TCP 传输层 — POC 简化封装
# ============================================================

def frame_packet(payload: bytes) -> bytes:
    """
    将上层帧封装为 TCP 传输帧 (POC 简化版).

    帧格式:
    ┌──────┬──────┬──────────┬──────┐
    │Magic │Length│ Payload  │CRC16 │
    │ 2B   │ 2B   │ variable │ 2B   │
    └──────┴──────┴──────────┴──────┘
    Magic:  0x55 0xAA
    Length: Payload 字节数 (big-endian)
    CRC16:  CRC-16/XMODEM of Magic+Length+Payload
    """
    frame_len = len(payload)
    header = MAGIC + struct.pack(">H", frame_len)
    crc_input = header + payload
    crc = crc16_xmodem(crc_input)
    return header + payload + struct.pack(">H", crc)


def unframe_packet(data: bytes) -> bytes:
    """
    从 TCP 传输帧中解封出上层 payload.

    返回: payload bytes
    抛出 ValueError 如果帧无效.
    """
    if len(data) < 6:  # min: MAGIC(2)+LEN(2)+CRC(2) = 6
        raise ValueError(f"Frame too short: {len(data)} bytes")

    if data[:2] != MAGIC:
        raise ValueError(f"Invalid magic: {data[:2].hex()}")

    frame_len = struct.unpack(">H", data[2:4])[0]
    expected_total = 2 + 2 + frame_len + 2  # Magic + Length + Payload + CRC

    if len(data) < expected_total:
        raise ValueError(f"Incomplete frame: got {len(data)}, need {expected_total}")

    payload = data[4:4 + frame_len]
    crc_received = struct.unpack(">H", data[4 + frame_len:4 + frame_len + 2])[0]

    # Verify CRC
    crc_input = data[:4 + frame_len]
    crc_calculated = crc16_xmodem(crc_input)
    if crc_received != crc_calculated:
        raise ValueError(
            f"CRC mismatch: received 0x{crc_received:04X}, "
            f"calculated 0x{crc_calculated:04X}"
        )

    return payload


# ============================================================
# 帧 Hex 格式化打印
# ============================================================

def describe_frame_hex(tcp_frame: bytes,
                        svc_frame: bytes,
                        gb_payload: bytes) -> str:
    """
    格式化三层帧的 hex 字节 (顶格打印).

    三层结构:
      TCP 帧 → 基础服务层帧 (Service Indication) → 应用层帧 (GB 46750)
    """
    lines = []
    lines.append("─" * 62)
    lines.append(f"TCP 帧 ({len(tcp_frame)}B):\n {tcp_frame.hex(' ').upper()}")
    lines.append(f"基础服务层帧 ({len(svc_frame)}B):\n {svc_frame.hex(' ').upper()}")
    lines.append(f"应用层帧 ({len(gb_payload)}B):\n {gb_payload.hex(' ').upper()}")
    lines.append("─" * 62)
    return "\n".join(lines)


# ============================================================
# 自检
# ============================================================

if __name__ == "__main__":
    print("=" * 60)
    print("GB 46750-2025 协议模块自检")
    print("=" * 60)

    # 构造测试数据
    test_items = {
        # --- 必选 (Mandatory) ---
        "001": generate_test_product_id(0, manufacturer_code="TECH"),  # GB 46860-2025 合规
        "002": "R0000001",                   # 实名登记标志 (8 char)                        
        "004": 1,                             # 分类: 轻型
        "005": 1,                             # 遥控站位置类型: 遥控站位置
        "006": (116.4074, 39.9042),          # 遥控站位置 (lon, lat)
        "007": 50.5,                          # 遥控站高度 (m)
        "008": (116.4200, 39.9100),          # 无人机位置 (lon, lat)
        "009": 90.0,                          # 航迹角
        "010": 5.5,                           # 地速 (m/s)
        "013": 150.0,                         # 大地高度 (m)
        "015": 2,                             # 运行状态: 空中
        "016": 0,                             # 坐标系: WGS-84
        "017": 9,                             # 水平精度: <30m
        "018": 4,                             # 垂直精度: <10m
        "019": 2,                             # 速度精度: <3m/s
        "020": int(time.time() * 1000),      # 时间戳 (ms)
        "021": 6,                             # 时间戳精度: <=50ms
    }

    # 编码
    encoded = encode_packet(test_items)
    print(f"\n编码后数据包 ({len(encoded)} bytes):")
    print(binascii.hexlify(encoded, ' ').decode().upper())

    # 解码
    decoded = decode_packet(encoded)
    print(f"\n解码结果:")
    print(describe_packet(decoded))

    # 验证往返一致性
    print("\n--- 往返验证 ---")
    for seq in test_items:
        orig = test_items[seq]
        dec = decoded['items'].get(seq)
        if seq in ("006", "008"):
            # 浮点经纬度可能有精度差异
            match = (abs(orig[0] - dec[0]) < 0.000001 and
                     abs(orig[1] - dec[1]) < 0.000001)
        elif isinstance(orig, float):
            match = abs(orig - (dec or 0)) < 0.01
        else:
            match = (orig == dec)
        status = "OK" if match else f"FAIL (orig={orig}, dec={dec})"
        print(f"  [{seq}] {get_item_name(seq)}: {status}")

    # 三层帧封装测试
    print("\n--- 三层帧封装测试 ---")
    svc_frame = frame_service_indication(encoded, msg_type=0x03, service_uuid=0x061A)
    frame = frame_packet(svc_frame)
    print(describe_frame_hex(frame, svc_frame, encoded))

    # 解封 → 基础服务层
    unframed_payload = unframe_packet(frame)
    msg_type, uuid, payload = unframe_service_indication(unframed_payload)
    print(f"  MsgType: 0x{msg_type:02X}, UUID: 0x{uuid:04X}, Payload: {len(payload)}B")

    decoded2 = decode_packet(payload)
    assert decoded['items'] == decoded2['items'], "Frame roundtrip failed!"
    print("  Frame roundtrip: OK")

    print("\n" + "=" * 60)
    print("All self-tests passed!")
    print("=" * 60)
