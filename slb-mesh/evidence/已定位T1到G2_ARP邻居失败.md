# 已定位：T1→G2的ARP邻居解析失败

## 证据

T1的FORWARD正向计数为5，说明五个Tt→G2请求均已到达T1：

```text
192.168.1.100 -> 192.168.1.214  5 packets
```

T1路由也正确选择vap0：

```text
192.168.1.214 dev vap0 src 192.168.1.102
```

但邻居状态为：

```text
192.168.1.214 dev vap0 FAILED
```

因此当前断点是T1无法ARP解析G2，尚未真正把ICMP交给G2。

## 先确认无线关联真实存在

T1执行：

```bash
slbctl status
iwconfig vap0
iwpriv vap0 cfg "view_users"
```

必须确认：

- `active_g=G2`；
- BSSID为 `88:66:55:44:22:00`；
- `view_users` 为一个有效用户。

G2执行：

```bash
slbctl status
iwpriv vap0 cfg "view_users"
```

G2用户列表应包含T1的MAC末尾 `02`。

若上述关联不成立，不要添加静态邻居；应先恢复T1–G2无线关联。

## 关联成立时添加双向静态邻居

在T1执行：

```bash
sudo ip neigh replace 192.168.1.214 \
  lladdr 88:66:55:44:22:00 nud permanent dev vap0
ip neigh show 192.168.1.214
```

在G2执行：

```bash
sudo ip neigh replace 192.168.1.102 \
  lladdr d4:a1:48:68:8f:02 nud permanent dev vap0
ip neigh show 192.168.1.102
```

两端都应显示 `PERMANENT`。

然后在T1先验证相邻链路：

```bash
ping -c 3 -W 1 192.168.1.214
```

再在Tt验证全路径：

```bash
ping -c 5 -W 1 192.168.1.214
```

## 撤销

T1：

```bash
sudo ip neigh del 192.168.1.214 dev vap0
```

G2：

```bash
sudo ip neigh del 192.168.1.102 dev vap0
```

以上邻居项是临时的，重启后通常消失。确认方案有效后，再与主机路由一起持久化。
