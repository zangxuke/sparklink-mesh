# PPT 严格拓扑部署（r10）

## 1. 固定物理关系

三组骨干节点内部仍通过 Ethernet 成对：

- B1: G1 eth0 172.20.12.1/30 ↔ T1 eth0 172.20.12.2/30
- B2: G2 eth0 172.20.22.1/30 ↔ T2 eth0 172.20.22.2/30
- B3: G3 eth0 172.20.32.1/30 ↔ T3 eth0 172.20.32.2/30

SparkLink 关联关系严格固定为：

- Tt: G1 主，G2 备
- T1: 只允许 G3
- T2: 只允许 G1
- T3: 只允许 G2
- Tr: 只允许 G3

T1 不再拥有 G2 候选，T2 不再连接 G3。

## 2. 三条演示路径

标准状态（物理数据路径）：

`Tt → G1 → T1 → G3 → Tr`

B1-B3 遮挡状态（物理数据路径）：

`Tt → G1 → T2 → G2 → T3 → G3 → Tr`

PPT 将骨干节点 3 的内部 T3→G3 省略时，可写成：

`Tt → G1 → T2 → G2 → T3 → Tr`

B1/G1 宕机状态：

`Tt → G2 → T3 → G3 → Tr`

## 3. 遮挡切换机制

T1 始终只与 G3 建立无线关系。T1 以 50 ms 周期通过 B1 内部 Ethernet 向 G1 报告 T1→G3 的关联/RSSI状态。

- T1→G3 健康：G1 分支为 primary，业务走 G1→T1。
- T1→G3 连续低 RSSI/掉线：G1 分支切 backup，新的 UDP/control 包直接走 G1→T2。
- T1 状态报告超时：G1 也切 backup，避免 T1 本身失效造成黑洞。
- T1→G3 稳定恢复后：自动回 primary；恢复要求连续健康报告，避免抖动。

这与旧 r9 的“T1 自己从 G3 切到 G2”不同；r10 中 T1 配置里不存在 G2。

## 4. 手工路径验收

在 G1 可使用：

```bash
slbctl branch primary
slbctl branch backup
slbctl branch auto
```

先用 primary 验证标准路径，再用 backup 验证完整绕行路径。两条都通过后恢复 `auto`，再做真实 RSSI 遮挡。

## 5. 正常关联数预期

正常状态全部节点启动后：

- G1 `view_users`: Tt + T2
- G2 `view_users`: T3（G1 宕机且 Tt 切入后会再出现 Tt）
- G3 `view_users`: T1 + Tr

这是判断是否按 PPT 正确部署的最快方法。
