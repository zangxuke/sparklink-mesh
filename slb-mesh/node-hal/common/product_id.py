"""
GB 46860-2025 民用无人驾驶航空器唯一产品识别码
===============================================
完全按照 GB 46860-2025 §4 "唯一产品识别码的编码结构" 实现校验与生成。

编码结构:
  Format 1 (制造商代码模式, §4.1):
    X1~X4   制造商代码 (4 chars)
    X5~X8   产品型号代码 (4 chars)
    X9~X20  产品序列号 (12 chars)
    总计:    20 ASCII characters

  Format 2 (民航局分配, §4.2):
    X1~X4   "DY00" (固定)
    X5~X20  民航局分配代码 (16 chars)
    总计:    20 ASCII characters

字符集 (§4.1): 数字 0~9, 大写字母 A~Z, 排除 "O" 和 "I"
编码方式: ASCII (GB/T 41300)
"""

import re
import random as _random
from typing import Tuple, Optional, Union

# ============================================================
# 字符集常量
# ============================================================

# 允许字符: 0-9, A-Z 排除 O 和 I (避免与 0 和 1 混淆)
_CHARSET_STR = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CHARSET = frozenset(_CHARSET_STR)          # O(1) 成员检测
CHARSET_SORTED = _CHARSET_STR               # 有序字符集 (用于序列化生成)

# 正则: 仅允许 0-9, A-H, J-N, P-Z
_VALID_CHAR_RE = re.compile(r'^[0-9A-HJ-NP-Z]+$')

# 长度常量 (§4)
PRODUCT_ID_LENGTH = 20
MANUFACTURER_CODE_LENGTH = 4
MODEL_CODE_LENGTH = 4
FORMAT1_SERIAL_LENGTH = 12         # Format 1: X9~X20
FORMAT2_SERIAL_LENGTH = 16         # Format 2: X5~X20

# 民航局预留代码 (§4.2)
RESERVED_MFR_CODE = "DY00"


# ============================================================
# 校验函数
# ============================================================

def _validate_charset(s: str) -> bool:
    """检查字符串中所有字符是否在允许字符集中."""
    return bool(_VALID_CHAR_RE.match(s))


def validate_product_id(product_id: str) -> Tuple[bool, Optional[str]]:
    """
    验证产品识别码是否符合 GB 46860-2025.

    返回:
        (True, None) 如果合法
        (False, error_message) 如果非法, error_message 描述具体原因

    规则:
        1. 长度必须 = 20 (ASCII)
        2. 仅允许 0~9, A~Z (排除 O, I)
        3. Format 1: 制造商代码 (X1~X4) ≠ "DY00"
        4. Format 2: 制造商代码 = "DY00", 后 16 位由民航局分配
    """
    if not isinstance(product_id, str):
        return (False, f"product_id must be str, got {type(product_id).__name__}")

    pid = product_id.strip().upper()

    # 规则 1: 长度校验
    if len(pid) != PRODUCT_ID_LENGTH:
        return (False, f"length must be {PRODUCT_ID_LENGTH}, got {len(pid)}")

    # 规则 2: 字符集校验 — 逐字符检查以提供位置信息
    for i, ch in enumerate(pid):
        if ch not in CHARSET:
            return (False, f"invalid character '{ch}' at position {i}")

    # 规则 3/4: 制造商代码校验
    mfr_code = pid[:MANUFACTURER_CODE_LENGTH]
    if mfr_code == RESERVED_MFR_CODE:
        # Format 2 — 民航局分配, 无需进一步校验
        # 后 16 位只要在字符集中即可
        return (True, None)
    else:
        # Format 1 — 制造商代码不能是 "DY00" (已检查), 无需额外限制
        return (True, None)


def is_valid_product_id(product_id: str) -> bool:
    """快速检查产品识别码是否合法 (不返回错误信息)."""
    ok, _ = validate_product_id(product_id)
    return ok


# ============================================================
# 生成函数
# ============================================================

def generate_product_id(manufacturer_code: str,
                        model_code: str,
                        serial: Union[str, int],
                        use_format2: bool = False) -> str:
    """
    按 GB 46860-2025 生成产品识别码.

    参数:
        manufacturer_code: 制造商代码 (Format 1: 4 chars; Format 2: 自动使用 "DY00")
        model_code:        产品型号代码 (Format 1: 4 chars; Format 2: 忽略)
        serial:            产品序列号 (int 或 str; Format 1: 12 chars; Format 2: 16 chars)
        use_format2:       True = 使用民航局分配格式 (DY00 + 16位)

    返回:
        20 字符产品识别码 (大写)
    """
    if use_format2:
        # Format 2: "DY00" + 16-char serial
        if isinstance(serial, int):
            serial_str = str(serial).zfill(FORMAT2_SERIAL_LENGTH)
        else:
            serial_str = str(serial).strip().upper()
        serial_str = serial_str[:FORMAT2_SERIAL_LENGTH].ljust(FORMAT2_SERIAL_LENGTH, '0')

        pid = RESERVED_MFR_CODE + serial_str
    else:
        # Format 1: 4 + 4 + 12
        mfr = manufacturer_code.strip().upper()
        model = model_code.strip().upper()

        if len(mfr) != MANUFACTURER_CODE_LENGTH:
            raise ValueError(
                f"manufacturer_code must be {MANUFACTURER_CODE_LENGTH} chars, "
                f"got '{mfr}' ({len(mfr)} chars)"
            )
        if not _validate_charset(mfr):
            raise ValueError(f"manufacturer_code '{mfr}' contains invalid characters")
        if mfr == RESERVED_MFR_CODE:
            raise ValueError(
                f"manufacturer_code cannot be '{RESERVED_MFR_CODE}' "
                f"(reserved for Format 2); use use_format2=True"
            )

        if len(model) != MODEL_CODE_LENGTH:
            raise ValueError(
                f"model_code must be {MODEL_CODE_LENGTH} chars, "
                f"got '{model}' ({len(model)} chars)"
            )
        if not _validate_charset(model):
            raise ValueError(f"model_code '{model}' contains invalid characters")

        if isinstance(serial, int):
            serial_str = str(serial).zfill(FORMAT1_SERIAL_LENGTH)
        else:
            serial_str = str(serial).strip().upper()
        if len(serial_str) > FORMAT1_SERIAL_LENGTH:
            raise ValueError(
                f"serial too long: {len(serial_str)} > {FORMAT1_SERIAL_LENGTH}"
            )
        serial_str = serial_str[:FORMAT1_SERIAL_LENGTH].ljust(FORMAT1_SERIAL_LENGTH, '0')
        if not _validate_charset(serial_str):
            raise ValueError(f"serial '{serial_str}' contains invalid characters")

        pid = mfr + model + serial_str

    # 最终完整性校验
    ok, err = validate_product_id(pid)
    if not ok:
        raise ValueError(f"Internal error: generated invalid product_id '{pid}': {err}")

    return pid


def generate_test_product_id(index: int,
                             manufacturer_code: str = "TECH") -> str:
    """
    为仿真测试生成合规产品识别码.

    参数:
        index:             无人机序号 (0-based)
        manufacturer_code: 制造商代码 (4 chars, 默认 "TECH")

    返回:
        20 字符合规产品识别码

    序列号 = 固定前缀 "TS" + 零填充 index, 确保唯一且不含 O/I.
    """
    # 型号代码: XM + 2-digit (1~99 循环, 确保正好 4 chars)
    model_code = f"XM{((index % 99) + 1):02d}"
    # 序列号: TS + 10-digit (取模, 确保 12 chars 且不含 O/I)
    serial = f"TS{index % 10000000000:010d}"
    return generate_product_id(manufacturer_code, model_code, serial)


# ============================================================
# 自检
# ============================================================

if __name__ == "__main__":
    print("=" * 60)
    print("GB 46860-2025 产品识别码模块自检")
    print("=" * 60)

    # --- 校验测试 ---
    tests = [
        # (product_id, expected_valid)
        ("TECHXL19ABCD00000001", True),       # Format 1 合法
        ("DY001234567890123456", True),       # Format 2 合法
        ("UAV2024BJ00A0000001", False),       # 含 'O' (在 "00A0" 中)
        ("TECHXL1IABCD0000001", False),       # 含 'I'
        ("ABC123", False),                     # 太短
        ("", False),                           # 空
        ("TECHXL19ABCD0000000!", False),      # 含非法字符 '!'
        ("SKYWX001000000000001", True),       # Format 1 合法 (全数字序列号)
    ]

    all_ok = True
    for pid, expected in tests:
        ok, err = validate_product_id(pid)
        status = "OK" if ok == expected else "FAIL"
        if status == "FAIL":
            all_ok = False
        detail = f"valid={ok}" + (f" err='{err}'" if err else "")
        expected_str = "valid" if expected else "invalid"
        print(f"  [{status}] '{pid}' → {detail} (expected: {expected_str})")

    # --- 生成测试 ---
    print("\n--- 生成测试 ---")
    for i in range(3):
        pid = generate_test_product_id(i, manufacturer_code="TECH")
        ok, _ = validate_product_id(pid)
        status = "OK" if ok else "FAIL"
        if not ok:
            all_ok = False
        print(f"  [{status}] drone-{i}: {pid} (len={len(pid)})")

    # Format 2 测试
    pid_f2 = generate_product_id("", "", "1234567890ABCDEF", use_format2=True)
    ok, _ = validate_product_id(pid_f2)
    status = "OK" if ok else "FAIL"
    print(f"  [{status}] Format2: {pid_f2}")

    # --- 结果 ---
    print("\n" + "=" * 60)
    print("All tests passed!" if all_ok else "SOME TESTS FAILED!")
    print("=" * 60)
