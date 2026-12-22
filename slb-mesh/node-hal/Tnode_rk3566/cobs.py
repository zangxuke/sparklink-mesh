"""
COBS (Consistent Overhead Byte Stuffing) 编码/解码
==================================================
将任意二进制数据编码为不含 0x00 的字节流。

用途:
    Linux sysfs 接口的内核驱动常将输入当作 C 字符串处理,
    在 0x00 处截断。COBS 编码可消除数据中的 0x00 字节,
    使二进制数据安全通过此类接口。

编码规则:
    - 将数据按 0x00 切分为块, 每块最多 254 字节
    - 每个块前插入一个长度字节 (1 + 块内非零字节数)
    - 长度 = 255 表示后面跟 254 个非零字节且无隐含 0x00
    - 长度 = 1 表示该位置原有一个 0x00 (块为空)
    - 编码结果末尾附加 0x00 作为帧分隔符

参考:
    https://en.wikipedia.org/wiki/Consistent_Overhead_Byte_Stuffing

用法:
    from cobs import cobs_encode, cobs_decode

    encoded = cobs_encode(b'\x41\x42\x00\x43')  # → 不含 0x00
    decoded = cobs_decode(encoded)               # → b'\x41\x42\x00\x43'
"""


def cobs_encode(data: bytes) -> bytes:
    """
    COBS 编码: 消除所有 0x00 字节.

    参数:
        data: 原始二进制数据

    返回:
        不含 0x00 的编码字节串, 末尾附加 0x00 作为帧分隔符

    开销:
        每 254 字节原始数据增加 1 字节, 末尾 0x00 分隔符额外 +1
        最坏情况: 原始数据全是 0x00 → 编码后长度 = ceil(len/254) + len + 1
                  例如 256 个 0x00 → 259 字节
    """
    if not data:
        return b'\x00'

    result = bytearray()
    last_zero = 0  # 上一个 0x00 之后的第一个字节位置

    for i, byte in enumerate(data):
        if byte == 0x00:
            # 编码从 last_zero 到 i 的块
            block_len = i - last_zero
            while block_len >= 254:
                result.append(255)
                result.extend(data[last_zero:last_zero + 254])
                last_zero += 254
                block_len -= 254
            result.append(block_len + 1)
            result.extend(data[last_zero:i])
            last_zero = i + 1

    # 最后一个块 (末尾没有 0x00 的剩余数据)
    remaining = len(data) - last_zero
    if remaining > 0:
        while remaining >= 254:
            result.append(255)
            result.extend(data[last_zero:last_zero + 254])
            last_zero += 254
            remaining -= 254
        result.append(remaining + 1)
        result.extend(data[last_zero:])

    # 帧分隔符
    result.append(0x00)
    return bytes(result)


def cobs_decode(data: bytes) -> bytes:
    """
    COBS 解码: 还原为原始数据.

    参数:
        data: COBS 编码的字节串 (末尾应有 0x00 分隔符)

    返回:
        解码后的原始二进制数据
    """
    if not data:
        return b''

    # 去除末尾分隔符
    if data[-1] == 0x00:
        data = data[:-1]
    if not data:
        return b''

    result = bytearray()
    i = 0
    n = len(data)

    while i < n:
        code = data[i]
        i += 1

        if code == 0x00:
            # 不应在编码数据中出现 (除末尾分隔符外), 安全退出
            break

        if code == 1:
            # 编码为 1 → 该位置有一个独立的 0x00
            result.append(0x00)
            continue

        if code == 255:
            # 255 → 后跟 254 个非零字节, 无隐含 0x00
            block_len = 254
            has_implicit_zero = False
        else:
            # 2~254 → 后跟 code-1 个非零字节, 块后有一个隐含的 0x00
            block_len = code - 1
            has_implicit_zero = True

        # 复制块数据
        end = min(i + block_len, n)
        result.extend(data[i:end])
        i = end

        # 补充隐含的 0x00 (仅当后面还有更多块时)
        if has_implicit_zero and i < n:
            result.append(0x00)

    return bytes(result)


# ============================================================
# 自检
# ============================================================
if __name__ == "__main__":
    import sys

    tests = [
        # (输入, 期望解码输出)
        (b"", b""),
        (b"\x00", b"\x00"),
        (b"\x00\x00", b"\x00\x00"),
        (b"A\x00B", b"A\x00B"),
        (b"\x00\x01\x02\x03", b"\x00\x01\x02\x03"),
        (b"Hello\x00World", b"Hello\x00World"),
        (b"A" * 300, b"A" * 300),           # 长无 null 数据
        (b"\x00" * 10, b"\x00" * 10),       # 全 null
        (bytes(range(256)), bytes(range(256))),  # 0~255 全部值
    ]

    all_ok = True
    for i, (original, _) in enumerate(tests):
        encoded = cobs_encode(original)
        decoded = cobs_decode(encoded)

        # 验证1: 编码结果不含 0x00 (除末尾分隔符)
        has_null = 0x00 in encoded[:-1] if encoded else False

        # 验证2: 解码恢复原始数据
        match = (decoded == original)

        status = "OK" if (not has_null and match) else "FAIL"
        if status == "FAIL":
            all_ok = False
        print(f"  Test {i+1}: [{status}] "
              f"{len(original)}B → {len(encoded)}B → {len(decoded)}B "
              f"(null_in_encoded={has_null}, match={match})")

    print()
    print("All tests passed!" if all_ok else "SOME TESTS FAILED!")

    if not all_ok:
        sys.exit(1)
