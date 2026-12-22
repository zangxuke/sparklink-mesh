"""
G-Node 独立广播模块 (RK3566 部署)
==================================
运行在 RK3566 SLB 硬件开发板, 本地生成无人机运行识别数据,
编码后直接写入 sysfs 触发 G-Link 广播。

与 g_node_M/ (TCP转发) 不同:
  - 不需要 PC 端仿真器
  - G-Node 自身生成完整的 GB 46750-2025 识别数据
  - 一板一机, 多块开发板可组成编队

用法:
    python Gnode_rk3566/main.py
    python Gnode_rk3566/main.py --drone-id 0 --interval 0.5
"""

__version__ = "2.0.0"
