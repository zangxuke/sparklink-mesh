# 8板验收顺序（必须按顺序，不要并行乱改）

## A. 安装后单板验收
每板执行：
```bash
sudo slb-preflight
slbctl status
```
重点确认 node/profile/vap0 IP 与角色表一致。

## B. 三条有线骨干
```bash
# G1
ping -c 10 172.20.12.2
# G2
ping -c 10 172.20.22.2
# G3
ping -c 10 172.20.32.2
```
要求 0% packet loss。

## C. 正常无线关系
- Tt→G1
- T1→G3
- T2→G3
- Tr→G3
在相应 T 上 `slbctl status` 检查 `active_g`。

## D. Tr 实时拓扑
Tr运行：
```bash
slb-topology-viewer
```
5秒内应看到八节点心跳；当前 Route Trace 应自动变为：
`Tt → G1 → T1 → G3 → Tr`。
不允许手动运行 route_trace.py 才刷新。

## E. UDP 业务
Tr先：
```bash
python3 /opt/slb-mesh/tools/udp_sink.py --seconds 30
```
Tt：
```bash
python3 /opt/slb-mesh/tools/udp_source.py --pps 500 --size 1200 --seconds 20
```
检查 Tr 收包、各节点 `business RX/TX/DROP` 递增。

## F. B1失效
持续 UDP 业务，G1断电。Tt 必须从 G1 切至 G2，Tr 路由自动变：
`Tt → G2 → T3 → G3 → Tr`。
检查 Tt：
```bash
slbctl status-json | grep -A20 last_switch
```
记录 `trigger_to_connected_ms`。目标 `<1000 ms`；同时在 Tr 的实时界面观察 `MAX_GAP`，持续UDP流下切换造成的业务包间隙也应尽量控制在 1000 ms 内。

## G. 遮挡场景
恢复正常链路后，在 T1↔G3 无线链路制造遮挡。RSSI EMA 连续越过阈值后，T1 应直连 G2；Tr路径自动变：
`Tt → G1 → T2 → G2 → T3 → G3 → Tr`。
同样记录 T1 的 `trigger_to_connected_ms`，目标 `<1000 ms`。

## H. 视频接口
完成 A-G 后再接 FFmpeg/GStreamer。先使用文件直播，不要第一步就上 CSI 摄像头。
