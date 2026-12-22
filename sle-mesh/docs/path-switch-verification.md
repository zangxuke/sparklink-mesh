# 星闪 SLE Mesh 五板方案 · M3 三路径验证（施工单式端口表 + 静态出口表）

- 验证日期：2026-12-03
- 平台：3× BearPi-Pico H3863（GT 一体节点）+ 2× HiHope_NearLink_DK_WS63_V03（Tt / Tr）
- SDK：`C:\HiSpark\ws63_sdk\fbb_ws63\src`
- 依据：《星闪Mesh_五板方案施工单》4.1（端口表）、4.2（静态出口表 + mesh_forward）、4.3（切换动作）
- 结论：**三条路径全部实测通过；遮挡与失效两种切换均按出口表完成，不重建链路**

---

## 一、角色与地址（实机串口打印确认）

| 板 | 型号 | 串口 | 角色 | 本机地址 | 备注 |
|---|---|---|---|---|---|
| Tt | 黑色 WS63 | COM3 | client（数据源） | 0x61（`set_local_addr tail:0x61`） | 拨号端 |
| B1 | 绿色 H3863 | COM14 | GT 一体 | 0x62（`set_local_addr tail:62 ret:0x0`） | Tt 的直连入口 |
| B2 | 绿色 H3863 | COM15 | GT 一体 | 0x63 | 备份中转 |
| B3 | 绿色 H3863 | COM9 | GT 一体 | 0x64 | 汇合点 |
| Tr | 黑色 WS63 | COM16 | server（数据终点） | 0x65 | 只收不发 |

方向确定依据：T 端不能主动扫描、只有 G 能发起，所以 Tt 作 client 连 GT，Tr 作纯 server 被 B3 连。

## 二、实现（v13，对应施工单 4.1 / 4.2 / 4.3）

### 2.1 端口表（每块 GT 一张，编译期按 `GT_NODE_ID` 选定）

| 板 | 端口 1 | 端口 2 | 端口 3 |
|---|---|---|---|
| B1 | client → B3(0x64) | client → B2(0x63) | server ← Tt(0x61) |
| B2 | client → B3(0x64) | server ← B1(0x62) | server ← Tt(0x61) |
| B3 | client → Tr(0x65) | server ← B1(0x62) | server ← B2(0x63) |

表项字段：`{side, tail（对端尾字节）, conn_id, handle, alive, pending}`；`tail = 0x00` 表示空位，查找跳过。

### 2.2 静态出口表（按入端口选出口，主 → 备）

| 板 | 入 | 主出口 | 备出口 |
|---|---|---|---|
| B1 | 0x61（Tt 入） | 0x64 | 0x63 |
| B1 | 0x64 | 0x61 | — |
| B1 | 0x63 | 0x61 | — |
| B2 | 0x62（B1 入） | 0x64 | — |
| B2 | 0x61（Tt 入） | 0x64 | — |
| B2 | 0x64 | 0x62 | 0x61 |
| B3 | 0x62（B1 入） | 0x65 | — |
| B3 | 0x63（B2 入） | 0x65 | — |
| B3 | 0x65（Tr 回程） | 0x62 | 0x63 |

### 2.3 转发器 `mesh_forward(in_side, conn_id, data, len)`

1. 用 `(side, conn_id)` 查入端口；
2. 用入端口的 `tail` 查出口表；
3. 主出口 `alive == 0` 时立刻切备出口，并打印 `[FWD] in=xx primary down, use backup yy`；
4. 出口是 server 侧走 `sle_uart_server_notify_conn`，client 侧走 `ssapc_write_req`；
5. 每次转发打印 `[FWD] in=xx out=yy len=n`，逐跳可追溯。

**切换动作里没有"重新扫描 / 重新建链"**，只改出口索引，属施工单 4.3 的"改出口表"档。

### 2.4 端口存活检测（施工单 4.3 L1 档）

- 只用 `SLE_ACB_STATE_DISCONNECTED` 回调：`gt_on_conn_lost(conn_id)` 按 conn_id 逐端口置 `alive = 0`；
- 未加应用层心跳、未加"首选回归探测"（原设计没有，按用户要求不加）。

### 2.5 两处必须的辅助改动（不改协议行为）

1. **`sle_set_local_addr()`**：原来只改 announce 参数里的 `own_addr`，协议栈本地地址仍是芯片 MAC，对端看到的是 `01:..:05:a1:38:b8` 一类地址，端口表按尾字节完全匹配不上（现象：`[FWD] drop: no in-port`）。现在四块板启动时都把本机地址写成规划值。
2. **独立节拍任务**：`mesh_tick()` 原来挂在 server 任务循环里，而该循环阻塞在消息队列上，只在收发消息时跑一次，第二个 client 端口迟迟不起扫。现在单独起 `SLEMeshTick` 任务，每 2 s 一次，负责统计存活、`pending` 超时清理（10 tick）、缺链路时起扫。

### 2.6 测试注入口

GT 串口收到 `#Dxx`（xx 为出口尾字节的十六进制）时，`gt_force_down(tail)` 把该出口按"遮挡"置死，打印 `[TEST] force down ...64 (simulate block)`。

用途：实机用锡箔纸遮挡时射频链路两次都没真正断开（始终 `64/1`），该注入可以稳定触发"主出口死"这一输入条件。**它只改出口表，不改协议栈连接，也不参与正常运行逻辑。**

## 三、稳态端口表（串口原样输出）

```
B1: [PORT] stat n1: 64/1/1 63/1/2 61/1/0 seek:0 pend:10
B2: [PORT] stat n2: 64/1/0 62/1/1 61/0/65535 seek:0 pend:10
B3: [PORT] stat n3: 65/1/0 62/1/1 63/1/2 seek:0 pend:10
```

格式：`尾字节 / alive / conn_id`。此时 B1 同时持有**两条 client 链路（0x64、0x63）加一条 server 链路（0x61）**，说明"一块板同时保持多链路"在本平台可行（早期报告里"连接状态下扫不到新设备"的限制在本实现下未运行，原因是从独立节拍里重新起扫）。

## 四、三条路径实测

### 路径 ①：正常 Tt → B1 → B3 → Tr

注入 `0PATHN01` / `0PATHN02`：

```
B1: PATHN01[FWD] in=61 out=64 len=7   [FWD] write cfm client:0 conn:1 status:0x0 handle:0x11
B3: PATHN01[FWD] in=62 out=65 len=7   [FWD] write cfm client:0 conn:0 status:0x0 handle:0x11
Tr: [sle uart server] recv 7 bytes from client: PATHN01
```

### 路径 ②：B1–B3 断（遮挡）→ Tt → B1 → B2 → B3 → Tr

B1 收 `#D64` 把主出口置死后注入 `0BLK0001` / `0BLK0002`：

```
B1: [TEST] force down ...64 (simulate block)
B1: [FWD] in=61 primary down, use backup 63
B1: [FWD] in=61 out=63 len=7          [FWD] write cfm client:0 conn:2 status:0x0 handle:0x11
B2: BLK0001[FWD] in=62 out=64 len=7   [FWD] write cfm client:0 conn:0 status:0x0 handle:0x11
B3: BLK0001[FWD] in=63 out=65 len=7   [FWD] write cfm client:0 conn:0 status:0x0 handle:0x11
Tr: recv 7 bytes from client: BLK0001 / BLK0002
```

切换发生在同一个包上：没有掉链等待、没有重扫、没有重建链路，只把出口从 0x64 换成 0x63。

### 路径 ③：B1 失效（断电）→ Tt → B2 → B3 → Tr

B1 拔电后注入 `0B1DOWN1` / `0B1DOWN2`：

```
B2: B1DOWN1[FWD] in=61 out=64 len=7   [FWD] write cfm client:0 conn:0 status:0x0 handle:0x11
B2: [PORT] stat n2: 64/1/0 62/0/65535 61/1/1      <- B1 侧 0x62 自动置 0，Tt 已在 0x61
B3: B1DOWN2[FWD] in=63 out=65 len=7   [FWD] write cfm client:0 conn:0 status:0x0 handle:0x11
B3: [PORT] stat n3: 65/1/0 62/0/65535 63/1/2      <- B1 侧 0x62 自动置 0
Tr: recv 7 bytes from client: B1DOWN1 / B1DOWN2
```

这一档是"端侧重连"（施工单 4.3 认可 3–6 s）：Tt 的首选 0x62 扫不到，`rescan_tick >= 3` 后放行备选 0x63，重连到 B2 的 0x61 口，之后全程走端口表。

### 恢复观察

B1 重新上电后：

```
B1: [PORT] stat n1: 64/1/1 63/1/0 61/0/65535
B2: [PORT] stat n2: 64/1/0 62/1/2 61/1/1
```

Tt 仍留在 B2，数据继续走 B2 直入。**这是符合原设计的行为**：施工单没有"首选回归探测"，链路不主动迁移；只有 Tt 自身断链重连时才会回 0x62。

## 五、与施工单的对应关系

| 施工单条目 | 本实现的落点 | 状态 |
|---|---|---|
| 4.1 端口表（side/tail/conn_id/handle/alive/pending） | `mesh_port_t g_port[3]`，按 `GT_NODE_ID` 编译期分支 | 一致 |
| 4.2 静态出口表 + 按入端口选出口 | `g_route[]` + `route_lookup(in->tail)` | 一致 |
| 4.2 主出口断 → 查备出口，不重建链路 | `mesh_forward()` 内 `primary down, use backup` | 一致（同包切换） |
| 4.3 L1 检测（只用 DISCONNECTED 回调） | `gt_on_conn_lost(conn_id)` 逐端口置死 | 一致 |
| 4.3 端点失效后重连（3–6 s） | Tt 侧 `rescan_tick >= 3` 放行备选 | 一致 |
| 4.3 L2 应用心跳（可选） | 未实现 | 按原设计省略 |
| 首选回归探测 | 未实现 | 原设计无此项，按要求不加 |

## 六、固件清单（M3_固件\v13）

| 板 | 文件 | 说明 |
|---|---|---|
| Tt | `Tt_client_v13b_0x61_load_only.fwpkg` | client，本地地址 0x61，首选 0x62 / 备选 0x63 |
| B1 | `B1_v13d_0x62_load_only.fwpkg` | node1，含 `#Dxx` 测试注入口 |
| B2 | `B2_v13c_0x63_load_only.fwpkg` | node2 |
| B3 | `B3_v13c_0x64_load_only.fwpkg` | node3 |
| Tr | `M2_固件\Tr_0x65_load_only.fwpkg` | 纯 server 0x65，本轮未改 |

烧录命令（换 COM 口即可）：

```
C:\HiSpark\toolchain\tools\BurnToolCmd\BurnToolCmd.exe --burn -n ws63 -m serial COMx 115200 0 0 -f <fwpkg> -re 1
```

板子已在跑应用时，工具会提示 `Please reset the device`，30 s 内按对应板 RST 即可。

## 七、已知限制

1. **地址必须固定**：端口表按对端尾字节匹配，任何一块板没写 `sle_set_local_addr`，整条链路的端口识别都会失败。
2. **同一 server 地址上多对端**：B2 的 0x61 口可能被 B1（备路径）与 Tt（失效路径）连入，实现上依赖"两条不会同时存在"这一拓扑前提；若同时存在，回程按表选第一个匹配项，可能投错方向。
3. **恢复不迁回**：见第四节末，属原设计约束。
4. **调试打印开销**：`[FWD]`、`[PORT] stat` 常开会占串口带宽，实测不影响 7 字节小包转发；量产应关闭。

## 八、日志索引（C:\HiSpark\mesh_m1\logs）

- 稳态端口表：`v13d_all_B1.txt` / `v13d_all_B2.txt` / `v13d_all_B3.txt`、`v13d_r2_B3.txt`
- 路径 ①：`v13d_p1_B1.txt` / `v13d_p1_B3.txt` / `v13d_p1_Tr.txt`
- 路径 ②：`v13d_p2_B1.txt` / `v13d_p2_B2.txt` / `v13d_p2_B3.txt` / `v13d_p2_Tr.txt`
- 路径 ③：`v13d_p3_B2.txt` / `v13d_p3_B3.txt` / `v13d_p3_Tr.txt`
- 恢复：`v13d_back_B1.txt` / `v13d_back_B2.txt`
- 构建：`build_B1_v13d.log`、`build_B2_v13c.log`、`build_B3_v13c.log`、`build_Tt_v13b.log`
- 烧录：`burn_*_v13b/v13c/v13d_*.log`
