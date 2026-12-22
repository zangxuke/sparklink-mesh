# Tt 安全关机方法

安装 v12 后，推荐在 Tt 执行：

```bash
sudo systemctl poweroff
```

也可以使用等效命令：

```bash
sudo shutdown -h now
```

正常关机过程中，systemd 会停止 `slb-mesh.service`，v12 的 `ExecStopPost` 会在 Tt 当前连接 G2 时通过 `down_vap` 主动释放关联，然后系统继续关机。

执行命令后 SSH 断开属于正常现象。必须等待板卡完全停止运行（系统活动灯停止、串口出现 power down/halted 或按硬件说明确认已关机）后，才能切断电源。

不要使用以下方式：

- 直接拔掉 Tt 电源；
- 长按电源键强制断电；
- 在系统仍写盘时切断供电。

突然断电时，本机程序没有机会释放 G2 会话，也可能损坏文件系统。

如需延迟一分钟关机：

```bash
sudo shutdown -h +1
```

取消尚未执行的延迟关机：

```bash
sudo shutdown -c
```
