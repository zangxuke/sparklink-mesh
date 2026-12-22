"""
POC 运行识别仿真 — 全局配置
=================================
适用标准: GB 46750-2025 民用无人驾驶航空器系统运行识别规范
          GB 46860-2025 民用无人驾驶航空器唯一产品识别码
          T/XS 星闪无线通信系统 基础应用层 民用无人驾驶航空器运行识别应用配置和测试规范
POC 场景: 两个场景POC_2026年7月15日
"""

import os

# ============================================================
# 一、星闪 SLB 基础服务层 (T/XS 10001, T/XS 20001)
# ============================================================
# 本 POC 采用 SLB (Synchronous Low latency Broadband) 接入方式
# 架构: G-Node (广播端) → T-Node (接收端)
# 测试规范 §8.1: G-Node 通过 DomainSysInfo-Group3 IE 发送 serviceIndication  实际SIB1

# --- 服务标识 ---
# T/XS 测试规范 §6.2
SLB_SERVICE_UUID = 0x061A              # SLB 民用无人驾驶航空器运行识别服务 UUID (16-bit)
SLB_CHARACTERISTIC_UUID = 0x1087       # 运行识别数据读取属性 (characteristic) UUID

# --- Service Indication 帧格式 (T/XS 20001, 测试规范 §7.1 Table 3) ---
# 帧结构: MessageType(1B) + UUID(2B) + Payload(variable)
#   MessageType = 0x03 表示 Service Indication
SLB_SERVICE_INDICATION_MSG_TYPE = 0x03  # Service Indication 消息类型

# --- DomainSysInfo 配置 (T/XS 10001, 测试规范 §8.1.1) ---
# G-Node 在 DomainSysInfo-Group3 中广播 serviceIndication
# DomainSysInfo-Group0.domainSysInforGroupIndex = 3 → 启用 Group 3
# DomainSysInfoTimeResource IE: domainSysInforPeriod = 1s
SLB_DOMAIN_SYS_INFO_GROUP = 3          # Group 3 承载运行识别 serviceIndication
SLB_DOMAIN_SYS_INFO_PERIOD_S = 1.0     # 广播周期: 1s

# ============================================================
# 二、GB 46750-2025 应用层 — 运行识别信息协议
# ============================================================

# 数据类型 (Table 1)
DATA_TYPE_OPERATIONAL_ID = 255

# 版本号: bits[7:5]=001(固定), bits[4:0]=version (0-63)
# 测试规范中取 V1.1 (version=1)
PROTOCOL_VERSION = 1  # V1.1

# 5.1.3: 运行识别信息更新和发送时间间隔应不大于 1s
SEND_INTERVAL_SEC = 1

# ============================================================
# 三、网络通信配置 (PC Drone Simulator → N × G-Node)
# ============================================================
# PC 仿真 N 架无人机，分别发往 N 个不同的 G 节点（每机一个独立 IP）
# 直接修改此列表即可：增删 G-Node 即增删无人机
G_NODE_TARGETS = [
    ("192.168.1.101", 8890),   # G-Node 1 — 对应 Drone-0
    ("192.168.1.102", 8890),   # G-Node 2 — 对应 Drone-1
    ("192.168.1.103", 8890),   # G-Node 3 — 对应 Drone-2
    ("192.168.1.104", 8890),   # G-Node 4 — 对应 Drone-3
]

# 本地测试时取消注释下面这段（覆盖上面）
# G_NODE_TARGETS = [
#     ("127.0.0.1", 8891),
#     ("127.0.0.1", 8892),
#     ("127.0.0.1", 8893),
#     ("127.0.0.1", 8894),
# ]

# 无人机数量自动跟随 G_NODE_TARGETS
DRONE_COUNT = len(G_NODE_TARGETS)

# G-Node 默认监听地址（launch_gnode.py 使用）
G_NODE_HOST = "0.0.0.0"
G_NODE_PORT = 8890

# ============================================================
# 四、无人机仿真参数
# ============================================================
# 初始位置 (北京地区)
DEFAULT_LATITUDE = 39.9042   # 北纬
DEFAULT_LONGITUDE = 116.4074  # 东经
DEFAULT_ALTITUDE = 100.0      # 大地高度 (m)
DEFAULT_GROUND_SPEED = 5.0    # 地速 (m/s)
DEFAULT_TRACK_ANGLE = 90.0    # 航迹角 (度)

# ============================================================
# 五、传输帧格式 (POC 简化版 TCP 帧)
# ============================================================
# 实际 SLB 部署中, serviceIndication 由协议栈自动封装
# POC 中使用 TCP 帧模拟: MAGIC(2) + LEN(2) + UUID(2) + Payload + CRC16(2)
FRAME_MAGIC = b'\x55\xAA'
FRAME_HEADER_SIZE = 2 + 2  # Magic(2) + Length(2)
FRAME_TRAILER_SIZE = 2     # CRC16(2)

# 兼容别名 (供 drone_simulator/tcp_sender.py 和 g_node/tcp_receiver.py 使用)
SERVICE_UUID_DRONE_ID = SLB_SERVICE_UUID
