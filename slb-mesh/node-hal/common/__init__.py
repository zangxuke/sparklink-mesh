"""
POC 运行识别仿真 — 公共模块
============================
GB 46750-2025 协议编解码 + TCP 帧封装
GB 46860-2025 唯一产品识别码校验与生成
"""
from .gb46750_protocol import (
    encode_packet,
    decode_packet,
    describe_packet,
    describe_frame_hex,
    frame_packet,
    unframe_packet,
    frame_service_indication,
    unframe_service_indication,
    crc16_xmodem,
    get_item_name,
    DATA_ITEM_DEFS,
    DATA_TYPE_OPERATIONAL_ID,
    MANDATORY_ITEMS,
    ITEM_NAME,
    ITEM_LENGTH,
    MAX_DATA_CONTENT_BYTES,
    MAX_FRAME_BYTES,
    MAGIC,
    OPERATION_STATUS,
    OPERATION_STATUS_NAMES,
    COORD_SYSTEM,
    COORD_SYSTEM_NAMES,
    HORIZONTAL_ACCURACY,
    HORIZONTAL_ACCURACY_NAMES,
    VERTICAL_ACCURACY,
    VERTICAL_ACCURACY_NAMES,
    SPEED_ACCURACY,
    SPEED_ACCURACY_NAMES,
    TIME_ACCURACY,
    TIME_ACCURACY_NAMES,
    RUN_CATEGORY,
    RUN_CATEGORY_NAMES,
    UAV_CLASS,
    UAV_CLASS_NAMES,
    STATION_POS_TYPE,
    STATION_POS_TYPE_NAMES,
)
from .product_id import (
    validate_product_id,
    is_valid_product_id,
    generate_product_id,
    generate_test_product_id,
    CHARSET,
    PRODUCT_ID_LENGTH,
    RESERVED_MFR_CODE,
)
