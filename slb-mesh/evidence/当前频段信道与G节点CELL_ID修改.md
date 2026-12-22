# 当前组网频段、信道与 G 节点 CELL_ID

## 当前频段与内部信道

本项目GF61驱动使用厂商定义的扫描组和内部 `CHANNEL` 编号，并非标准Wi-Fi信道编号。

| G节点 | SSID | 内部CHANNEL | 带宽配置 | 扫描组 |
|---|---|---:|---:|---|
| G1 / gnode0 | `gnode_070` | `1875` | `80` | `5.4G` |
| G2 / gnode1 | `gnode_071` | `375` | `20` | `5.2G` |
| G3 / gnode2 | `gnode_072` | `2563` | `20` | `5.8G` |

当前驱动的全频扫描命令是：

```bash
iwpriv vap0 cfg "scan 5.2G 5.4G 5.8G"
```

没有使用 `scan 5.6G`。`375/1875/2563` 不能直接解释成MHz；若答辩或文档需要精确中心频率，应使用厂商GF61信道映射表或射频仪表实测，不能套用普通802.11信道表。

查看当前G节点内部信道：

```bash
iwpriv vap0 cfg "get_channel"
```

也可从任一T节点的完整扫描表查看：

```bash
iwpriv vap0 cfg "show_bss"
```

## 当前 CELL_ID

三个G节点的配置均为 `CELL_ID=2`；T节点配置为 `CELL_ID=1`。这是当前厂商脚本的角色配置，不应把G、T的值随意改成相同。

G节点使用 `/data/load_gt_gext.sh`，配置行格式为：

```text
MAC  IP  CHANNEL  BW  SYMBOL  CELL_ID  ESSID  CP_TYPE  SYSMSG_PERIOD  S_CFG_IDX  CC_START_POS
```

例如G3当前配置：

```bash
gnode2_cfg=" 88:66:55:44:33:00 192.168.1.215 2563 20 1 2 gnode_072 1 1 2 0"
```

其中 `gnode_072` 前面的 `2` 才是 `CELL_ID`。

## 持久修改方法

以下以修改G3为例。必须先确认目标新值，且修改会让现有无线连接中断。

1. 备份：

```bash
sudo cp -a /data/load_gt_gext.sh \
  /data/load_gt_gext.sh.bak_before_cellid_$(date +%Y%m%d_%H%M%S)
```

2. 编辑：

```bash
sudo nano /data/load_gt_gext.sh
```

只修改 `gnode2_cfg=` 这一行中的 `CELL_ID` 字段，不要改MAC、IP、CHANNEL、BW和ESSID。

3. 检查脚本语法和目标行：

```bash
bash -n /data/load_gt_gext.sh
grep '^gnode2_cfg=' /data/load_gt_gext.sh
```

4. 使用正常重启让完整无线参数重新加载：

```bash
sudo reboot
```

5. 重启后验收：

```bash
slbctl status
iwpriv vap0 cfg "get_cell_id"
iwpriv vap0 cfg "view_users"
```

若驱动不支持 `get_cell_id` 的输出，则在T节点执行 `show_bss`，查看G3条目中的 `CELL_ID`。

## 注意

- 不建议在服务运行时直接执行 `iwpriv vap0 cfg "cell_id N"`；驱动可能要求VAP处于down状态，而且只改运行态会与启动脚本不一致。
- 修改G3的CELL_ID会断开T1和Tr，并可能使它们无法重新加入。
- 当前Tr故障尚在排查最大接入用户数；不要把CELL_ID修改和该故障混在同一轮试验中，否则无法判断根因。
