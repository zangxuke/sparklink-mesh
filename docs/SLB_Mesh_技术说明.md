# SLB Mesh 技术说明（8 节点）

## 1. 节点与连接

| 节点 | 角色 | 星闪 IP | 说明 |
|---|---|---|---|
| Tt | T（业务源） | 192.168.1.100 | 无线主连 G1、备连 G2；本地 UDP 7001 接收业务 |
| G1 | G | 192.168.1.213 | 有线 eth0 ↔ T1；无线接受 Tt、T2 |
| T1 | T | 192.168.1.102 | 有线 ↔ G1；无线只连 G3 |
| G2 | G | 192.168.1.214 | 有线 ↔ T2；无线接受 T3；G1 故障时接 Tt |
| T2 | T | 192.168.1.103 | 有线 ↔ G2；无线只连 G1 |
| G3 | G | 192.168.1.215 | 有线 ↔ T3；无线接受 T1、Tr |
| T3 | T | 192.168.1.104 | 有线 ↔ G3；无线只连 G2 |
| Tr | T（业务终点） | 192.168.1.105 | 无线只连 G3；业务 UDP 7000 输出；运行实时拓扑查看器（HTTP 8765） |

每块 LubanCat 开发板连接一个 GF61 星闪 USB 模组，G/T 成对经网线连接构成 B1/B2/B3 三个骨干对。

## 2. 三条业务路径

- 主路径：`Tt → G1 → T1 → G3 → Tr`
- T1↔G3 遮挡：G1 将分支从 primary 切到 backup，报文改发 T2：`Tt → G1 → T2 → G2 → T3 → G3 → Tr`
- G1 宕机：Tt 切连 G2：`Tt → G2 → T3 → G3 → Tr`

## 3. 数据面

- 逐跳 UDP overlay：节点只把包发给当前直连的无线 peer 或成对 eth0 peer，不依赖 IP 路由或 L2 桥接。
- 端口约定：控制 6300；探测 6311；G1 分支健康报告 6321；业务入口 Tt UDP 7001；业务出口 Tr UDP 7000；HTTP 8765 拓扑查看器。
- 载荷 1316 字节原样透传，不额外封装 TS/RTP 头。

## 4. 切换与判活

- **分支遮挡判定**：T1 每 50 ms 通过网线向 G1 上报 T1→G3 状态；G1 对 RSSI 做 EMA 与连续低值计数（阈值约 -80 dBm，连续 3 次），或状态超时/掉线时执行 `slbctl branch backup`，恢复后自动回切 primary。
- **Tt 快速切换 G2**：连续 4 次有效 `view_users=0` 且 RSSI 为空即确认失联，直接按 BSS 表中真实序号 `start_join <index>` 加入 G2，避开 15 s 慢扫描。
- **看门狗状态机**：detection → confirmation → recovery 三阶段，负责节点掉线后的重连与恢复。
- **验收指标**：`trigger_to_connected_ms < 1000 ms`。
- **运行配置**：`/etc/slb-mesh/node_id`、`/etc/slb-mesh/topology.json`；systemd 服务 `slb-mesh.service`；统一程序版本 `4.0.9-unified-eight-board-ppt-topology`。
- **安装命令**：`sudo ./install.sh <Tt|G1|T1|G2|T2|G3|T3|Tr> --reboot`。

## 5. 边界与已知问题

- 全系统多次切换/回切场景仍存在不稳定记录；跨节点 Tt→G2 的 ICMP 可通到 T1 但 ARP 解析问题未完全闭环。
- `slb-mesh/pc-demo/topology-demo.html` 是纯前端动画演示，不连接真实射频，页面右下角标注「演示数据」。
- 实测日志与故障记录位于 `slb-mesh/evidence/`。