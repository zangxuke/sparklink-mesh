# Tt 经 G1–T1 访问 G2 的 `/32` 主机路由

## 根因

路径为：

```text
Tt(192.168.1.100)
  ↕ 星闪
G1(192.168.1.213 / 172.20.12.1)
  ↕ 网线
T1(172.20.12.2 / 192.168.1.102)
  ↕ 星闪
G2(192.168.1.214)
```

两端无线地址都在 `192.168.1.0/24`，但并不处于同一个连续二层网络。Tt把G2判断成本地同网段目标，会直接在Tt–G1无线段ARP寻找G2，不会自动经过G1和T1。因此相邻节点都能ping通，Tt仍不能ping G2。

Mesh守护程序的UDP业务中继也不等于Linux内核自动转发任意ICMP。

## 临时验证方案

以下命令只增加两个端点的 `/32` 路由，并在G1、T1开启IPv4转发；重启后通常消失。

### 1. 在 Tt 执行

```bash
sudo ip route replace 192.168.1.214/32 via 192.168.1.213 dev vap0
ip route get 192.168.1.214
```

### 2. 在 G1 执行

```bash
sudo sysctl -w net.ipv4.ip_forward=1
sudo ip route replace 192.168.1.214/32 via 172.20.12.2 dev eth0
ip route get 192.168.1.214
```

### 3. 在 T1 执行

```bash
sudo sysctl -w net.ipv4.ip_forward=1
sudo ip route replace 192.168.1.100/32 via 172.20.12.1 dev eth0
ip route get 192.168.1.100
```

### 4. 在 G2 执行

```bash
sudo ip route replace 192.168.1.100/32 via 192.168.1.102 dev vap0
ip route get 192.168.1.100
```

### 5. 验证

在Tt执行：

```bash
ping -c 5 -W 1 192.168.1.214
```

在G2执行反向验证：

```bash
ping -c 5 -W 1 192.168.1.100
```

## 若仍不通

在G1和T1检查转发防火墙：

```bash
sudo iptables -S FORWARD
```

并分别抓取短包确认断点。

G1：

```bash
sudo timeout 10 tcpdump -ni any 'icmp and (host 192.168.1.100 or host 192.168.1.214)'
```

T1：

```bash
sudo timeout 10 tcpdump -ni any 'icmp and (host 192.168.1.100 or host 192.168.1.214)'
```

抓包期间在Tt重新ping G2。不要先添加宽泛iptables规则，先确认请求包在哪一跳消失。

## 撤销

Tt：

```bash
sudo ip route del 192.168.1.214/32 via 192.168.1.213 dev vap0
```

G1：

```bash
sudo ip route del 192.168.1.214/32 via 172.20.12.2 dev eth0
```

T1：

```bash
sudo ip route del 192.168.1.100/32 via 172.20.12.1 dev eth0
```

G2：

```bash
sudo ip route del 192.168.1.100/32 via 192.168.1.102 dev vap0
```

如果临时验证通过，再做systemd持久化，避免直接修改现有Mesh主程序。
