# eth0 / NetworkManager 安全策略

## 实机问题

G3 4.0.0 首次部署日志显示：

- `slb-mesh.service` 与 NetworkManager 同时在 04:41:25 启动；
- NetworkManager 04:41:28 检测到外部 eth0 配置并激活 assumed `eth0` connection；
- 统一守护进程已经写入 `172.20.32.1/30`；
- 后续 carrier 变化后，04:56 快照仅剩 `172.20.32.1/30`，原 DHCP 管理地址/默认路由消失。

因此问题不是 GF61/vap0，而是 Linux eth0 外部配置与 NetworkManager 的启动竞争。

## 4.0.1 不变量

守护进程必须满足：

1. carrier=false：不得执行 `ip link set up`、`ip addr add/replace`；
2. DHCP/管理地址已存在：只允许追加精确的 `wired.local_cidr`；
3. 任何时候不得 `ip addr flush eth0`；
4. 任何时候不得删除非 172.20.x 地址；
5. 任何时候不得修改 DHCP 默认路由；
6. 无管理地址时，先完成 15 s probe，再把设备 runtime unmanaged，最后才允许写 P2P 地址；
7. 卸载/恢复时只删除 172.20.x 地址。

## G3 正确的调试态

```text
eth0  10.15.11.149/23 172.20.32.1/30
vap0  192.168.1.215/24
```

## 紧急恢复

```bash
sudo slb-network-recover
```

该命令停止 SLB 服务、让 NetworkManager 重新管理 eth0、只删除 172.20.x Mesh 地址并尝试重新激活现有 wired profile。
