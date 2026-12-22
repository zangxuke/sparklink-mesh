# 星闪 Mesh 五板链路验证结果（M2）

日期：2026-12-02
固件版本：GT v10（服务启动即注册 + 看门狗不再误判 + 上行地址按节点配置）、Tr client v1

## 1. 结论

五块板已经串成一条完整链路，**链路层和数据面都打通**：

```
Tr(0x65, client) → B3(T 0x64) → B2(T 0x63) → B1(T 0x62) → Tt(0x61, server)
```

链路层：

- B2 连 B1：`target hit 0x62` → `[Connected] addr:...:05:62`
- B3 连 B2：`target hit 0x63` → `[Connected] addr:...:05:63`
- Tr 连 B3：`target hit ...64` → `[Connected]`，服务发现成功 `property->handle 17`
- 三块 GT 连续运行 25 秒无 `watchdog: no link`

数据面实测（Tr 串口写入 `0FINAL03`，第一个字符 `0` 是连接号）：

| 板 | 实测日志 |
|---|---|
| B3 | `ssaps write request ... conn_id:1, handle:11, status:0` → `[GT] G->T 9 bytes (handle:0x11) ret:0x0` → `T write cfm status:0x0` |
| B2 | `ssaps write request ... status:0` → `[GT] T write cfm status:0x0` → 继续转发 |
| B1 | `ssaps write request ... status:0` → 串口输出 `FINAL03` → `[GT] G->T 9 bytes ret:0x0` → `T write cfm status:0x0` |

即 `FINAL03` 从 Tr 出发，经 B3、B2 到 B1，最后由 B1 写入 Tt（Tt 的 data UART 没引到 CH340，所以 Tt 串口看不到回显，B1 的写回执 `status:0` 是最后一跳成功的证据）。

## 2. 数据面关键修复

上一版每跳都打印 `[GT] T down, buffered N`，数据只缓存不转发。根因是 `gt_on_conn_classified()` 把“上行 T 链路”的目标地址写死成 `0x61`：

```c
if (addr->addr[5] == GT_T_ADDR_TAIL) { ... }   // GT_T_ADDR_TAIL 原来是 0x61
```

B2 的上行是 0x62、B3 是 0x63，永远匹配不上，于是 `g_gt_t_conn` 一直是 `0xFFFF`，所有数据走缓存分支。改成：

```c
#define GT_T_ADDR_TAIL   GT_UPSTREAM_TAIL
```

每个节点按自己配置的上行地址识别 T 链路，B3/B2 随即能正常发现上行句柄并转发。

## 2. 本轮修复的三个问题

| 现象 | 根因 | 修复 |
|---|---|---|
| B2 永远连不上 B1、B3 看不到 0x63 | 节点没有下行 T 链路就不广播，B2 等 B3、B3 等 B2 广播，互等死锁 | `sle_uart_server_adv_init()` 去掉 `g_gt_t_link_alive == 0` 的提前返回，无条件广播本机 T 侧地址 |
| 链路建起来约 10 秒后两边都掉，反复 `force rescan` | 下行节点连进来时按地址尾字节分类失败，被当成 G 链路，T 链路标志一直是 0，看门狗误判无链路并重扫 | ① 下行连接一律置 `g_gt_t_link_alive = 1`；② 看门狗同时检查 `g_t1_link_up`；③ 断开时只有一条连接都不剩才清标志 |
| 下行节点连上来时服务还不存在 | T 侧 SSAP 服务原本要等串口收到连接状态字符串才注册 | `sle_uart_server_init()` 里启动即 `sle_uart_server_add()`，`g_service_added` 初始置 1 |
| 源码恢复后编译仍报旧符号未定义 | 备份恢复保留了旧时间戳，ninja 认为没变，继续链接 Tr 版本的旧 .obj | 恢复后刷新所有 `.c/.h` 时间戳再编译 |

## 3. 固件清单

| 板 | 地址角色 | 串口 | 固件 |
|---|---|---|---|
| Tt | 0x61 纯 server | COM10 | T_0x61_load_only.fwpkg（沿用） |
| B1 | T 0x62 / 上行 0x61 | COM9 | `M2_固件\B1_0x62_v10_load_only.fwpkg` |
| B2 | T 0x63 / 上行 0x62 | COM7 | `M2_固件\B2_0x63_v10_load_only.fwpkg` |
| B3 | T 0x64 / 上行 0x63 | COM12 | `M2_固件\B3_0x64_v10_load_only.fwpkg` |
| Tr | client，目标 0x64 | COM13 | `M2_固件\Tr_client_0x65to0x64_load_only.fwpkg` |

上电／复位顺序：Tt → B1 → 3 秒 → B2 → 3 秒 → B3 → 3 秒 → Tr。

## 4. 尚未完成

1. **M3 自动切换还没做**：目前只有一条路 Tr→B3→B2→B1→Tt 打通。三条路径的定义是：
   - 正常：Tt→B1→B3→Tr
   - B1–B3 遮挡：Tt→B1→B2→B3→Tr
   - B1 失效：Tt→B2→B3→Tr
   现有固件是固定单链，没有“断一条自动跳另一条”的选路逻辑。
2. **方向与拓扑图相反**：当前实测数据流是 Tr→B3→B2→B1→Tt（因为只有 Tr 被改成 client）。拓扑图要求 Tt→…→Tr，需要把 Tt 端也做成 client 或调整两端角色。
3. **Tt 串口不可见**：Tt 这块黑板的数据 UART 没引到 CH340，只能用 B1 的 `T write cfm status:0` 作为最后一跳成功的证据；要直观看到 Tt 打印，需要飞线或换板。
4. **B1–B3 遮挡路径**（Tt→B1→B2→B3→Tr）未实测：需要 B1 同时保留两条上行链路并做优先级选择。

## 5. 现场注意事项

- 烧录用 115200，必须在提示后 30 秒内按对应板的 RST；批量连烧不可行，会握手超时。
- 烧完板子停在下载模式，需要再按一次 RST 才会跑应用。
- 烧录偶发 20% 断流，重试即可。
- 串口抓取必须先启动抓取再让板子复位，才能拿到从第一行开始的启动日志。
- 编译切 client/server 后必须删掉 `output\ws63\acore\ws63-liteos-app` 重建，否则 CMake 缓存仍按旧角色编译。
