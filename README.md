# SparkLink Mesh

**基于星闪（SparkLink / NearLink）的 Mesh 组网与故障自愈系统**：实现 8 节点 SLB Mesh 与 5 节点 SLE Mesh 两套可运行方案，覆盖 GT 同板组网、三路径逐跳转发、物理断路自动切路与毫秒级时延实测。

<p>
  <img alt="platform" src="https://img.shields.io/badge/platform-WS63%20%2F%20H3863-blue">
  <img alt="protocol" src="https://img.shields.io/badge/link-SLE%20(SparkLink%20Low%20Energy)-green">
  <img alt="topology" src="https://img.shields.io/badge/topology-5--node%20GT--unified-orange">
  <img alt="latency" src="https://img.shields.io/badge/switch-230--311%20ms-red">
</p>

## 项目简介

本项目围绕星闪 Mesh 的多跳可靠传输展开，实现两套可运行的组网方案：

| 阶段 | 平台 | 组网方式 | 主要工作 |
|---|---|---|---|
| **SLB Mesh（8 节点）** | LubanCat + GF61 星闪模组 | G / T 分立，无线 + 有线混合骨干，3 条业务路径 | 统一运行时、逐跳 UDP overlay、50 ms RSSI 轮询与 EMA 判死、Tt 直连快切、实时拓扑查看器 |
| **SLE Mesh（5 节点）** | WS63 / BearPi-Pico H3863 | **GT 同板**，单芯片双栈中继，静态端口表 + 出口表 | 单芯片 SLE 多跳组网、主备出口零重连切换、协议栈监督超时选型、实时串口看板与物理断路演示 |

核心目标：在受限的嵌入式星闪芯片上，让业务在多跳 Mesh 路径中断时**自动发现并切到备份路径，且业务中断控制在百毫秒级**。

## 核心成果

- 实现 5 节点 SLE Mesh 三路径组网：`Tt → B1 → B3 → Tr`（正常两跳）、`Tt → B1 → B2 → B3 → Tr`（中继失效绕行三跳）、`Tt → B2 → B3 → Tr`（B1 整机消失）。
- 中继失效通过 50 ms RSSI 轮询 + EMA + 连续低值滤波判死，**只改出口索引、不重建链路**；整机消失通过协议栈监督超时判死。
- 实测切换与恢复时延（10 包/秒保活）：**中继失效 230 ms**（判死 216 ms + 改路 14 ms），**B1 整机消失 311 ms**（判死 248 ms + 重连 63 ms），B1 重新上电自动回切主路、业务 0 中断。
- 实测 45 s 连续运行 446/447 包到达、丢 1 包、0 次误断，验证 200 ms 监督超时 + 25 ms 间隔为稳定性与切换速度的平衡点。
- 开发 PC 端实时演示看板：自动识别 5 路串口、解析逐跳转发日志、动态拓扑与切换卡片、到达间隔柱状图，支持物理遮挡与热插拔演示。

## 效果展示

### 五节点 SLE Mesh 三条业务路径

![SLE Mesh 三条业务路径](assets/sle-three-paths.svg)

### SLE 实时演示看板（真实串口日志）

下图为真实物理遮挡 B1↔B3（RSSI 跌破 -78 dBm）时的看板：路径切换为 `Tt → B1 → B2 → B3 → Tr`，失效链路显示为红色虚线。

![SLE 实时看板](assets/sle-dashboard-mid.png)

### SLB 拓扑演示控制台

![SLB 拓扑演示控制台](assets/slb-demo-console.png)

### 链路时延实测（表 6）

![链路时延实测](assets/table6-latency.png)

| 测量项 | 共耗时 | 拆解 |
|---|---|---|
| 正常两跳（Tt→B1→B3→Tr） | 17–34 ms（中位 25 ms） | — |
| 备份三跳（Tt→B1→B2→B3→Tr） | 44–114 ms（中位 79 ms） | — |
| 中继失效（B1↔B3 受阻，改走 B2） | **230 ms** | 判死 216 ms + 改路 14 ms |
| B1 整机消失（拔 B1，Tt 改连 B2） | **311 ms** | 判死 248 ms + 重连 63 ms |
| B1 重新上电 | 自动回切主路，0 中断 | — |
| 45 s 稳定保活（10 包/秒） | 446/447 到达，丢 1 包，0 误断 | — |

## 系统原理

### 1. SLB Mesh（8 节点）

- **节点角色**：3 个 G 节点（G1/G2/G3，负责扫描、发起连接与分支调度）+ 5 个 T 节点（Tt/T1/T2/T3/Tr，其中 Tt 为业务源、Tr 为终点）。每个 G/T 成对通过网线组成 B1/B2/B3 三个骨干对。
- **数据面**：逐跳 UDP overlay。Tt 本地 UDP 7001 收业务，按「当前直连无线 peer / 成对 eth0 peer」逐跳转发，Tr 本地 UDP 7000 输出，载荷原样透传。
- **三条路径**：正常 `Tt→G1→T1→G3→Tr`；T1↔G3 遮挡后由 G1 把分支切到 backup，绕行 `Tt→G1→T2→G2→T3→G3→Tr`；G1 宕机后 Tt 切连 G2：`Tt→G2→T3→G3→Tr`。
- **判活与切换**：50 ms 周期 RSSI 轮询 + EMA + 连续低值判死；Tt 侧连续确认 `view_users=0` + RSSI 为空后直接按 BSS 序号发起连接，避开慢扫描。

### 2. SLE Mesh（5 节点，GT 同板）

- **为什么 GT 同板**：SLE 中 G 侧负责扫描并发起连接，T 侧只能广播、被动接受连接。单芯片板无网口，因此让一块 WS63/H3863 同时运行 SSAP Server（对上充当 T）与 SSAP Client（对下充当 G），以工程方式实现多跳中继。
- **静态端口表 + 出口表**：

| 板 | 入端口 | 主出口 | 备出口 |
|---|---|---|---|
| B1（0x62） | 0x61（Tt） | 0x64（B3） | **0x63（B2）** |
| B2（0x63） | 0x62（B1）/ 0x61（Tt） | 0x64 | — |
| B2（0x63） | 0x64 | 0x62 | 0x61 |
| B3（0x64） | 0x62（B1）/ 0x63（B2） | 0x65（Tr） | — |
| B3（0x64） | 0x65（Tr 回程） | 0x62 | 0x63 |

- **转发逻辑**：`mesh_forward(in_side, conn_id, data, len)` 根据入端口查出口表；主出口不可用则立即切备出口并打印 `[FWD] in=61 primary down, use backup 63`。切换只改出口索引，不重扫、不重建连接。
- **判死机制**：
  - 遮挡 / 中继失效：每 50 ms 读取 RSSI，EMA（α=45%）≤ -78 dBm 连续 3 拍判死，连续 2 拍正常恢复回切；手势遮挡可把 RSSI 从约 -30 dBm 压到 -89 dBm 触发。
  - 整机消失：由于 `sle_read_remote_device_rssi` 在对端掉电后仍返回缓存值，且自建空口心跳会抢写通道导致 92% 丢包，因此依靠 WS63 协议栈监督超时判死（`disc_reason:0x7`），Tt 收到断链后立即改连 B2。
  - 参数选型：100 ms 超时版本切换快至 114 ms，但 45 s 内 24 次自断、拔板丢包 40%，不可用；最终选用 **200 ms 监督超时 + 25 ms 连接间隔**，稳定且业务恢复在 311 ms 内。

## 仓库结构

```text
.
├── README.md
├── assets/                            # 效果截图与示意图
│   ├── slb-demo-console.png           # SLB 拓扑演示控制台
│   ├── sle-dashboard-mid.png          # SLE 实时看板（中继失效绕行态）
│   ├── sle-three-paths.svg            # 五板三条路径示意图
│   └── table6-latency.png             # 时延实测表
├── docs/
│   ├── SLB_Mesh_技术说明.md
│   └── SLE_Mesh_技术说明.md
├── slb-mesh/                          # SLB 八节点平台
│   ├── runtime/                       # 统一运行时：slb_meshd.py / slb_common.py / slbctl.py / 拓扑查看器 / 部署脚本
│   ├── firmware-gf61/                 # GF61 模组驱动与固件基线
│   ├── tt-fast-switch/                # Tt 快切补丁（fast-join-v10 / session-release-v12）
│   ├── node-hal/                      # G/T 运行识别工程
│   ├── pc-demo/                       # PC 端拓扑演示控制台（topology-demo.html）
│   ├── evidence/                      # 切换与故障实测日志
│   └── README.md
└── sle-mesh/                          # SLE 五节点方案
    ├── dashboard/                     # PC 实时演示看板（mesh_dashboard.py / dashboard.html）
    ├── firmware-M7/                   # 五板最终固件（Tt / B1 / B2 / B3）
    ├── firmware-Tr/                   # Tr（0x65）纯 server 固件
    ├── source/                        # WS63 sle_uart 源码快照
    ├── gt-unified/                    # GT 同板三节点设计：src / patches / logs / docs
    ├── docs/                          # 链路验证、三路径切换验证、设计单、时延表、技术报告
    ├── testdata/                      # 时延测试原始 json 与串口日志
    └── README.md
```

## 快速运行 SLE 实时看板

环境：Windows / macOS / Linux，Python 3 + `pyserial`，5 块板通过 USB 串口接入。

```bash
cd sle-mesh/dashboard
pip install -r requirements.txt
python mesh_dashboard.py --open
```

- 启动后自动识别 Tt / B1 / B2 / B3 / Tr 串口（约 3–10 s），也可用 `--tt COM20 --b1 COM11 --b2 COM14 --b3 COM5 --tr COM21` 手动指定。
- 浏览器打开 `http://127.0.0.1:8766/`，点击「开始发流」即可开始演示。
- 演示场景：
  - **中继失效**：合拢双手包裹 B1↔B3 无线路径（利用人体含水吸收与天线失谐压低 RSSI），看板切换为绕行路径，松手自动回切。
  - **整机消失**：发流中直接拔掉 B1，Tt 自动改连 B2；重新插回 B1 自动回切主路。

## 实验运行

- **SLE 固件**：烧录 `sle-mesh/firmware-M7/` 下 4 个 `.fwpkg` 与 `sle-mesh/firmware-Tr/Tr_0x65_load_only.fwpkg`（WS63 BurnToolCmd，115200，按 RST 复位）；按 Tt → B1 → B2 → B3 → Tr 顺序上电，间隔数秒。
- **SLB 平台**：使用 `slb-mesh/runtime/install.sh <Tt|G1|T1|G2|T2|G3|T3|Tr> --reboot` 安装统一运行时；配置 `/etc/slb-mesh/node_id` 与 `topology.json`；Tr 上启动拓扑查看器访问 HTTP 8765。详细步骤见 `slb-mesh/runtime/docs/ACCEPTANCE_TEST.md`。

## 已知限制

- 连续高频拔插后，Tt↔B2 备份连接可能残留失效状态，五板统一断电重启可恢复。
- WS63 长时间运行或反复断链/建链后可能出现广播无响应，需重启或重烧。
- USB HUB 或线材接触不稳会导致 CH340 串口掉线或重新枚举；看板支持热插拔重识别。
- 2.4 GHz 无线遮挡需使用含水/人体等吸收材料；金属板会反射与绕射，无法有效压降 RSSI。
- 当前验证以 10 包/秒保活数据流与固定节点表为主，大规模节点动态加入与高吞吐业务转发尚未验证。