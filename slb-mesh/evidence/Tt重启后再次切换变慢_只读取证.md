# Tt重启后再次切换变慢：只读取证

“安装后第一次快、只重启Tt后下一次又慢”说明重启改变了运行状态。当前不能继续猜测并叠加补丁，需要区分以下三类情况：

1. 重启后实际运行文件或配置不是v10；
2. 重启后出现多个uspd或服务启动顺序异常；
3. v10仍运行，但启动后的BSS缓存/固件状态改变，缓存加入或完成型扫描被拒绝。

保持当前故障现场，不要再次重启、手动切换、扫描、运行loader或down/up接口。执行以下命令只读取状态并在`/home/cat`生成诊断压缩包：

```bash
sudo -i
D=/home/cat/tt_reboot_slow_diag_$(date +%Y%m%d_%H%M%S)
mkdir -p "$D"

date -Ins > "$D/time.txt"
uptime -s >> "$D/time.txt"
uname -a >> "$D/time.txt"

slbctl status > "$D/status.txt" 2>&1
pgrep -a uspd > "$D/uspd.txt" 2>&1
ps -eo pid,ppid,lstart,cmd | grep '[u]spd' >> "$D/uspd.txt" 2>&1

systemctl status slb-mesh.service --no-pager -l > "$D/service_status.txt" 2>&1
systemctl show slb-mesh.service -p MainPID -p ExecStart -p ActiveEnterTimestamp -p FragmentPath > "$D/service_show.txt" 2>&1
systemctl cat slb-mesh.service > "$D/service_unit.txt" 2>&1

grep -n 'TT_G1_TO_G2_SCAN_INDEX_V10\|TT_REBIND_ROAM_V9\|TT_TARGET_LOCKED_FULLSCAN_V8' /opt/slb-mesh/app/slb_meshd.py > "$D/code_markers.txt" 2>&1
grep -n -A20 -B3 'tt_g1_to_g2_scan_index_v10' /etc/slb-mesh/topology.json > "$D/v10_config.txt" 2>&1
sha256sum /opt/slb-mesh/app/slb_meshd.py /etc/slb-mesh/topology.json > "$D/runtime_hashes.txt" 2>&1

iwconfig vap0 > "$D/iwconfig.txt" 2>&1
iwpriv vap0 cfg 'view_users' > "$D/view_users.txt" 2>&1
iwpriv vap0 cfg 'show_bss' > "$D/show_bss.txt" 2>&1
iwpriv vap0 cfg 'get_rssi' > "$D/get_rssi.txt" 2>&1

cp -a /var/lib/slb-mesh/state.json "$D/state.json" 2>/dev/null || true
cp -a /var/log/slb-mesh/events.jsonl "$D/events.jsonl" 2>/dev/null || true
journalctl -u slb-mesh.service -b --no-pager -o short-precise > "$D/journal_current_boot.txt" 2>&1
dmesg -T | tail -n 400 > "$D/dmesg_tail.txt" 2>&1

tar -czf "${D}.tar.gz" -C /home/cat "$(basename "$D")"
chown cat:cat "${D}.tar.gz"
echo "诊断包：${D}.tar.gz"
```

把最后显示的`tt_reboot_slow_diag_*.tar.gz`传到项目主目录。该命令组不修改无线配置、不重启服务、不发起扫描；`show_bss`只是读取已有扫描表。
