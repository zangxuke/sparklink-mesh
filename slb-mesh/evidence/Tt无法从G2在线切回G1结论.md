# Tt 无法从 G2 在线切回 G1：实机结论

## 当前状态

- Tt 正常连接 G2，数据面 `ALIVE`。
- G1、G2及其他节点均为绿灯。
- `slbctl failback` 超时后回滚到 G2。
- `slbctl switch G1` 的系统调用返回码虽然为 0，但驱动输出为 `cfg:[FAIL]`。
- 验证结果仍是 G2：BSSID `88:66:55:44:22:00`、SSID `gnode_071`、`user_num=1`。

## 结论

现有 GF61 驱动不接受在仍与 G2 关联时直接执行 `join_bssid G1`。已有的 failback v1 虽然执行了 `vap0 down/up`，但接口恢复后又自动回到 G2，因此后续 `join_bssid G1` 仍然失败。

这不是 G1 不可用，也不是拓扑配置选错目标；失败发生在 Tt 本地的在线漫游操作顺序。

## 当前安全处理

不要继续执行：

```bash
slbctl failback
slbctl switch G1
```

若必须马上回到初始状态，只重启 Tt：

```bash
sudo reboot
```

G1、G2及其他 T 节点不用重启。Tt 重启后检查：

```bash
pgrep -a uspd
slbctl status
iwconfig vap0
iwpriv vap0 cfg "view_users"
ping -c 3 -W 1 192.168.1.213
```

预期只有一个 `uspd`，并连接 G1（`88:66:55:44:11:00` / `gnode_070`）。

## 下一版修正原则

不能再用“关联状态下直接 `join_bssid`”或单纯 `vap0 down/up`。需要采用受控的无线实例重建流程，并保证：

1. 停止 Mesh 的并发无线动作；
2. 只保留一个 `uspd`；
3. 完整释放 T 节点关联状态；
4. 重新建立 `tnode0`，扫描并按结果序号加入指定 G；
5. 恢复 IP、验证目标 BSSID 和数据面；
6. 失败时能完整恢复 G2，且禁止产生第二个 `uspd`。

在该流程完成实机验证前，不应继续启用自动回切。
