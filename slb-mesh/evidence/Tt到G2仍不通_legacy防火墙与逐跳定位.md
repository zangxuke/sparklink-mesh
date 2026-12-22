# Tt→G2仍不通：legacy防火墙与逐跳定位

## 关键点

输出：

```text
# Warning: iptables-legacy tables present, use iptables-legacy to see them
```

说明 `iptables -S FORWARD` 没有展示全部实际规则。必须同时检查 `iptables-legacy`。

## 第一步：在G1和T1都执行

```bash
echo '=== forwarding ==='
sysctl net.ipv4.ip_forward

echo '=== nft frontend ==='
sudo iptables -S FORWARD
sudo iptables -L FORWARD -n -v

echo '=== legacy frontend ==='
sudo iptables-legacy -S FORWARD
sudo iptables-legacy -L FORWARD -n -v
```

`net.ipv4.ip_forward` 必须为1。

## 第二步：在G1和T1临时加入精确放行规则

两台中间节点分别执行相同命令：

```bash
sudo iptables-legacy -C FORWARD \
  -s 192.168.1.100/32 -d 192.168.1.214/32 -j ACCEPT 2>/dev/null || \
sudo iptables-legacy -I FORWARD 1 \
  -s 192.168.1.100/32 -d 192.168.1.214/32 -j ACCEPT

sudo iptables-legacy -C FORWARD \
  -s 192.168.1.214/32 -d 192.168.1.100/32 -j ACCEPT 2>/dev/null || \
sudo iptables-legacy -I FORWARD 1 \
  -s 192.168.1.214/32 -d 192.168.1.100/32 -j ACCEPT

sudo iptables-legacy -L FORWARD -n -v --line-numbers
```

这些规则只允许Tt与G2互通，不开放其他转发流量。

然后在Tt重新测试：

```bash
ping -c 5 -W 1 192.168.1.214
```

## 第三步：确认四台路由仍在

Tt：

```bash
ip route get 192.168.1.214
```

应包含：

```text
via 192.168.1.213 dev vap0
```

G1：

```bash
ip route get 192.168.1.214
```

应包含：

```text
via 172.20.12.2 dev eth0
```

T1：

```bash
ip route get 192.168.1.100
```

应包含：

```text
via 172.20.12.1 dev eth0
```

G2：

```bash
ip route get 192.168.1.100
```

应包含：

```text
via 192.168.1.102 dev vap0
```

## 若仍不通：逐跳抓包

在G1执行：

```bash
sudo timeout 15 tcpdump -ni any \
  'icmp and (host 192.168.1.100 or host 192.168.1.214)'
```

同时在T1执行同一命令：

```bash
sudo timeout 15 tcpdump -ni any \
  'icmp and (host 192.168.1.100 or host 192.168.1.214)'
```

抓包开始后在Tt执行：

```bash
ping -c 5 -W 1 192.168.1.214
```

根据抓包可直接判断：

- G1完全看不到请求：Tt到G1的下一跳/ARP问题；
- G1看到但T1看不到：G1转发或G1–T1有线段问题；
- T1看到请求但G2无回应：T1→G2转发或G2回程问题；
- 请求和回应都经过T1，但回应不到Tt：G1回程转发问题。

## 临时规则撤销

在G1、T1分别执行：

```bash
sudo iptables-legacy -D FORWARD \
  -s 192.168.1.100/32 -d 192.168.1.214/32 -j ACCEPT
sudo iptables-legacy -D FORWARD \
  -s 192.168.1.214/32 -d 192.168.1.100/32 -j ACCEPT
```
