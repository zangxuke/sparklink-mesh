# 根据实机文件将 G3 CELL_ID 改为12

用户贴出的 `/data/load_gt.sh` 只有 `gnode0_cfg`，该行属于G1。G3使用 `gnode2`，当前Mesh的G节点加载器是：

```text
/data/load_gt_gext.sh
```

不要修改贴出文件中的 `gnode0_cfg`，否则改到的是G1模板，不是G3。

## 修改命令

先确认本机身份和G3配置行：

```bash
cat /etc/slb-mesh/node_id
cat /data/node_cfg
grep '^gnode2_cfg=' /data/load_gt_gext.sh
```

前两项应分别显示 `G3` 和 `gnode2`，第三项应包含 `gnode_072`。任何一项不符合都先停止，不执行后续修改。

备份：

```bash
sudo cp -a /data/load_gt_gext.sh \
  /data/load_gt_gext.sh.bak_before_cellid12_$(date +%Y%m%d_%H%M%S)
```

只把 `gnode2_cfg` 中紧挨 `gnode_072` 前面的数字替换为12：

```bash
sudo sed -E -i \
  '/^gnode2_cfg=/ s/[0-9]+([[:space:]]+gnode_072[[:space:]])/12\1/' \
  /data/load_gt_gext.sh
```

检查：

```bash
grep '^gnode2_cfg=' /data/load_gt_gext.sh
bash -n /data/load_gt_gext.sh
```

期望G3行类似：

```text
gnode2_cfg=" 88:66:55:44:33:00 192.168.1.215 2563 20 1 12 gnode_072 1 1 2 0"
```

确认语法检查没有输出错误后，正常重启：

```bash
sudo reboot
```

重启后验证：

```bash
slbctl status
iwpriv vap0 cfg "get_cell_id"
```

并在Tr或T1查看广播结果：

```bash
iwpriv vap0 cfg "show_bss"
```

`gnode_072` 行应显示 `CELL_ID:12`。

## 重要说明

- 不要直接执行 `/data/load_gt_gext.sh`，避免重复拉起 `uspd`。
- G3重启会中断T1、Tr连接；CELL_ID改变后，它们是否还能加入必须重新验证。
- 临时添加的 `10.15.10.8/23` 会因重启消失。
