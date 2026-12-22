# 关键设计取舍

1. **不再依赖跨无线域的 Linux /32 静态路由完成业务。** 原四板 G1 route watcher 是因为多个无线域都使用 192.168.1.0/24，Linux connected route 会选错。v4 业务采用逐跳 UDP overlay：每一跳只向“当前真正直连的无线 peer”或“成对 eth0 peer”发送，因此从根源消除 G1/Tt/G2 各自 route-watch 的差异化补丁。
2. **视频 payload 原样转发。** 不加 JSON、不重分片、不重编码；中间节点只 recvfrom/sendto。路由变化只影响目标 socket 地址，下一 UDP 包立即走新路径。
3. **实时拓扑不是推测的计划路径。** Tt 每 250 ms 发送 control trace，实际经过哪一跳就由哪块板 append 自己，Tr 收到后以 `visited[]` 作为当前真实路径。
4. **八节点在线状态由独立 heartbeat 得到。** 因而即使 T3 不在正向业务路径中，Tr 仍会看到 T3→G3 的状态心跳。
5. **<1 s 是硬件验收目标而非静态代码承诺。** 代码已把扫描移出关键路径并预留 800 ms 名义预算；最终瓶颈是 GF61 `join_bssid` 在实机上的实际关联时间。


## PPT-strict relay graph (r10)

The hardware-pair Ethernet links remain G1–T1, G2–T2, and G3–T3. Cross-backbone SparkLink associations are deliberately asymmetric: T1→G3, T2→G1, and T3→G2. Therefore T1 must never be configured with G2 as a backup. Obstruction bypass is made at G1, based on T1's wired health report, so packet flow changes from G1→T1 to G1→T2.

Physical paths:

- Normal: Tt→G1→T1→G3→Tr
- Obstruction: Tt→G1→T2→G2→T3→G3→Tr
- B1/G1 failure: Tt→G2→T3→G3→Tr

The PPT obstruction shorthand omits the internal T3→G3 Ethernet handoff of backbone node 3; the runtime route trace retains G3 because G3 is the actual radio transmitter to Tr.
