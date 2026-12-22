# Tt G2 旧会话主动释放修复（v12）

本包是已验证 v10 的窄增量，不改动 G1→G2 快速切换代码。

它修复的根因是：Tt 仍连接 G2 时直接重启，G2 会把旧 Tt 用户保留约 90 秒，导致 Tt 回到 G1 后立刻进行下一轮故障测试时，需要等待剩余老化时间才能再次加入 G2。

驱动二进制解析已证明本版本的 `start_deauth` 是空函数，v12 不再调用它。v12 在 Tt 的 Mesh 服务受控停止或系统正常重启时执行以下操作：

1. 严格确认本机是 Tt；
2. 严格确认当前 BSSID 是 G2，且 `view_users` 为一个用户；
3. 通过 GF61 已实现的 `down_vap` 路径关闭接口并解除当前关联；
4. 最多等待 1.6 秒确认本地用户清零；
5. 无论释放命令是否成功，都不会阻塞系统关机。

它还安装 `tt-return-g1-clean`：释放 G2 后重新写入 tnode0 的信道、带宽、CELL_ID、密码、接收线程、MAC 和 IP，再启动 Mesh 并等待 G1。它不会重载驱动，也不会启动第二个 `uspd`。

## 安装

```bash
cd /home/cat
tar -xzf Tt_G2_session_release_v12_20260913.tar.gz
cd Tt_G2_session_release_v12_20260913
sha256sum -c SHA256SUMS
sudo bash ./install.sh
```

安装不会重启服务，也不会改变当前连接。

## 使用和首次验收

第一次仍按现有流程测试 G1 断电，确认 Tt 已连接 G2。恢复 G1 供电并确认 G1 正常后，在 Tt 执行：

```bash
sudo tt-return-g1-clean
```

看到 `PASS: Tt returned to G1` 后，可立即开始下一轮 G1 断电测试，不再等待 95 秒。

检查上一次主动释放记录：

```bash
journalctl -t tt-g2-release-v12 -n 20 --no-pager
```

正常 `sudo reboot` 也会自动执行同一释放动作。突然拔掉 Tt 电源属于非受控掉电，任何本机程序都没有运行机会，无法发送解除关联；这种情况仍需等待 G2 老化旧会话。

## 卸载

```bash
sudo uninstall-tt-g2-session-release-v12
```

卸载只删除 v12 的释放工具和 systemd 增量，v10 保持不变。
