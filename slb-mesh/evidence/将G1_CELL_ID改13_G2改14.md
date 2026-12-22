# 将 G1 CELL_ID 改为13、G2改为14

这些命令必须分别登录对应板卡执行，不能都在G3上执行。

## G1：CELL_ID 2 → 13

先核对身份：

```bash
cat /etc/slb-mesh/node_id
cat /data/node_cfg
grep '^gnode0_cfg=' /data/load_gt_gext.sh
```

必须分别看到 `G1`、`gnode0`，配置行必须包含 `gnode_070`。

备份并修改：

```bash
sudo cp -a /data/load_gt_gext.sh \
  /data/load_gt_gext.sh.bak_before_cellid13_$(date +%Y%m%d_%H%M%S)

sudo sed -E -i \
  '/^gnode0_cfg=/ s/[0-9]+([[:space:]]+gnode_070[[:space:]])/13\1/' \
  /data/load_gt_gext.sh
```

检查：

```bash
grep '^gnode0_cfg=' /data/load_gt_gext.sh
bash -n /data/load_gt_gext.sh
```

应看到 `... 1 13 gnode_070 ...`。确认后：

```bash
sudo reboot
```

## G2：CELL_ID 2 → 14

先核对身份：

```bash
cat /etc/slb-mesh/node_id
cat /data/node_cfg
grep '^gnode1_cfg=' /data/load_gt_gext.sh
```

必须分别看到 `G2`、`gnode1`，配置行必须包含 `gnode_071`。

备份并修改：

```bash
sudo cp -a /data/load_gt_gext.sh \
  /data/load_gt_gext.sh.bak_before_cellid14_$(date +%Y%m%d_%H%M%S)

sudo sed -E -i \
  '/^gnode1_cfg=/ s/[0-9]+([[:space:]]+gnode_071[[:space:]])/14\1/' \
  /data/load_gt_gext.sh
```

检查：

```bash
grep '^gnode1_cfg=' /data/load_gt_gext.sh
bash -n /data/load_gt_gext.sh
```

应看到 `... 1 14 gnode_071 ...`。确认后：

```bash
sudo reboot
```

## 广播验证

在任一未连接的T节点查看扫描表：

```bash
iwpriv vap0 cfg "scan 5.2G 5.4G 5.8G"
sleep 3
iwpriv vap0 cfg "show_bss"
```

期望：

```text
gnode_070 ... CELL_ID:13 ... CHANNEL:1875
gnode_071 ... CELL_ID:14 ... CHANNEL:375
gnode_072 ... CELL_ID:12 ... CHANNEL:2563
```

## 重要兼容性风险

Tt当前v10代码对G2扫描记录使用硬匹配：

```text
gnode_071 + CELL_ID 2 + CHANNEL 375
```

因此G2改为14后，Tt的快速G1→G2切换将无法通过扫描表身份校验。修改G2不等于整个Mesh程序已经兼容新CELL_ID。需要同步把Tt v10的G2身份判断改为CELL_ID 14并重新验证，才能恢复故障切换实验。

此外，原配置“所有G为2、所有T为1”可能是厂商角色约定。若修改后T节点无法加入，应立即用各自备份恢复，不要继续叠加其他改动。
