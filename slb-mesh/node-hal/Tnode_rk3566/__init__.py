"""
T-Node 运行识别接收与解析模块 (RK3566 部署)
=============================================
运行在 RK3566 SLB 硬件开发板上:

  1. 轮询读取 /sys/hisys/gt_hmac/vap/rx_domain
  2. 可选 COBS 解码
  3. 解封 Service Indication 帧 → 提取 GB 46750-2025 数据包
  4. 解析全部 21 项运行识别数据
  5. 打印原始字节 + 解析结果

与 G-Node 配对:
  G-Node: 生成数据 → COBS 编码 → 写入 tx_domain → G-Link 广播
  T-Node: G-Link 接收 → 读取 rx_domain → COBS 解码 → 解析展示

用法:
    python Tnode_rk3566/main.py
    python Tnode_rk3566/main.py --cobs --interval 0.5
"""

__version__ = "1.0.0"
