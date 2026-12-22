# SLB Mesh POC v4 Unified — r10 PPT-Strict Topology

Version: `4.0.9-unified-eight-board-ppt-topology`

One identical project is installed on all eight LubanCat boards. Node behavior is selected by `/etc/slb-mesh/node_id` and `topology.json`; there are no per-board source-code variants.


### r10 PPT-strict topology correction

r10 corrects the eight-board relay graph to the PPT architecture. T1 no longer has G2 as a backup candidate. The fixed association matrix is:

- Tt → G1 primary / G2 backup
- T1 → G3 only
- T2 → G1 only
- T3 → G2 only
- Tr → G3 only

G1 is the only branching relay. T1 reports the health/RSSI of the T1→G3 primary radio link to G1 over the local B1 Ethernet pair. While T1→G3 is healthy, G1 forwards to T1. When that primary link is degraded or the report becomes stale, G1 redirects new UDP/control packets directly over SparkLink to T2. This produces the PPT detour without giving T1 a second G candidate.

For safe staging, G1 also supports `slbctl branch primary`, `slbctl branch backup`, and `slbctl branch auto`. Manual override is only for path verification; final operation uses `auto`.

The local Tr viewer permission fix is included: atomically-written state JSON is mode 0644, so the `cat` desktop user and SSH/root see the same live topology.

### r9 load-safe watchdog hardening

Sustained 8–10 Mbps field tests showed that r8 could record repeated `dataplane_neighbor_refresh_recovered` events even while the real UDP stream had no loss. The cause was an overly eager watchdog: three late 6311 probe cycles immediately triggered ARP deletion. Under load, the business relay and health responder share the Python process, so a late userspace probe is not proof that the Linux neighbor entry is stale.

r9 separates **detection**, **confirmation**, and **recovery**. The normal probe timeout is 500 ms. Once the failure threshold is reached, the watchdog performs a three-attempt confirmation burst with a 600 ms timeout before touching any network state. If any confirmation succeeds, the node returns to `ALIVE` with no ARP mutation, rejoin, failover, or reboot. Neighbor refresh is allowed only when `ip neigh` itself reports `FAILED` or `INCOMPLETE`.

The same guard applies to T nodes so heavy video traffic cannot cause false backup-G switching. This does not slow the separate 50 ms RSSI fast-switch path used for the sub-second obstruction target.

`recovery_action` now means an action happening in the current cycle and clears when health returns. Historical recovery is kept separately as `last_recovery_action`, `last_recovery_at`, and `recovery_count`. The bundled UDP source also uses deadline-based pacing for accurate 5/8/10 Mbps load generation.

The real r8 zombie-stall protection is retained: if a G node still lists associated users, all real data probes remain dead after confirmation, and both `get_rssi` and `view_mcs` fail, the fault is captured and a rate-limited clean reboot is used. Runtime `rmmod/insmod` is still forbidden.

### r7 vendor-launcher fix

The original vendor `load_gt.sh` starts `uspd` in the background. The runtime therefore launches vendor scripts with stdout/stderr redirected to `/var/log/slb-mesh/vendor-radio-start.log` instead of Python pipes. This prevents a healthy radio from being falsely marked `RADIO_ERROR` after a 30-second pipe timeout. Strict radio health remains the final authority.
A service restart also restores `uspd` userspace-only when vap0 is already healthy, without reloading kernel modules.

## Eight roles

| Node | Profile | SparkLink IP | SparkLink MAC | Wired backbone |
|---|---|---|---|---|
| Tt | tnode0 | 192.168.1.100 | d4:a1:48:68:8f:00 | — |
| G1 | gnode0 | 192.168.1.213 | 88:66:55:44:11:00 | 172.20.12.1/30 |
| T1 | tnode2 | 192.168.1.102 | d4:a1:48:68:8f:02 | 172.20.12.2/30 |
| G2 | gnode1 | 192.168.1.214 | 88:66:55:44:22:00 | 172.20.22.1/30 |
| T2 | tnode3 | 192.168.1.103 | d4:a1:48:68:8f:03 | 172.20.22.2/30 |
| G3 | gnode2 | 192.168.1.215 | 88:66:55:44:33:00 | 172.20.32.1/30 |
| T3 | tnode4 | 192.168.1.104 | d4:a1:48:68:8f:04 | 172.20.32.2/30 |
| Tr | tnode5 | 192.168.1.105 | d4:a1:48:68:8f:05 | — |

## Expected paths

- Normal: `Tt → G1 → T1 → G3 → Tr`
- B1–B3 obstruction (physical packet path): `Tt → G1 → T2 → G2 → T3 → G3 → Tr`
- PPT shorthand for the obstruction path: `Tt → G1 → T2 → G2 → T3 → Tr` (the T3→G3 Ethernet handoff is inside backbone node 3 before G3 transmits to Tr)
- B1/G1 failed: `Tt → G2 → T3 → G3 → Tr`

## Stable-base safety decisions

1. **T nodes use the original vendor `/data/load_gt.sh`.** The project no longer reimplements the vendor T-node loader.
2. **G nodes use `/data/load_gt_gext.sh`.** It minimally adds gnode1/gnode2 and waits for real `cfg/alg` private ioctls before configuration.
3. **Vendor data integrity is enforced.** The installer and runtime verify the known-good `load_gt.sh`, `uspd`, `ksecurec.ko`, `plat_gf61.ko`, and `gt_gf61.ko` size/SHA-256 baseline.
4. **Installer self-repairs mismatches atomically after backup.** This prevents the observed T2 zero-byte `.ko` failure from reaching `insmod`.
5. **No automatic runtime `rmmod/insmod`.** Startup is one-shot and failures are latched for diagnosis.
6. **NetworkManager/SSH protection remains enabled.** Management DHCP is preserved and 172.20.x addresses are added only as secondary/P2P addresses.
7. **Strict radio health remains enabled.** IP/MAC alone are insufficient; `cfg/alg` must exist, and G SSID must match.


## GF61 association behavior validated on T2

T2 hardware showed that the vendor association workflow is:

```text
scan -> show_bss -> join_bssid -> view_users/get_rssi/view_mcs
```

A successful `view_users` result may mask middle BSSID octets, for example `88:xx:xx:xx:33:00`. the unified runtime therefore treats positive `view_users` plus target BSSID/SSID evidence as the association truth. `iwconfig` is retained as supporting evidence only and cannot by itself declare a live link down.

Every T node performs one full scan during first boot-time association, even when it has only one candidate. This 15 s scan is **not** used in the RSSI failover critical path. T2 also showed that the first `join_bssid` ioctl can block for about 6.2 s, so boot-time command timeout is 10 s. Fast-switch timing remains independently bounded and must be measured on hardware.

## Data plane and live video

Applications send raw UDP to `127.0.0.1:7001` on Tt. The mesh relay forwards the datagrams along the current path and Tr outputs them to `127.0.0.1:7000`. MPEG-TS/RTP-style live video can be carried without changing the mesh logic. The recommended UDP payload is 1316 bytes.

Example helpers:

```bash
/opt/slb-mesh/tools/video_send_example.sh test.mp4
/opt/slb-mesh/tools/video_receive_example.sh
```

## RSSI failover

The fast path polls RSSI at 50 ms, uses EMA + consecutive-low filtering, and performs direct `join_bssid` without a scan in the critical path. The software target is trigger-to-connected `< 1000 ms`; final compliance must be confirmed with GF61 hardware measurements. Failback remains disabled by default until its disruption is measured.

## Autonomous topology visualization

Tt emits automatic route traces at 4 Hz; each traversed node appends its state. All nodes also send heartbeats. Tr persists the live state and runs a separate viewer:

```bash
slb-topology-viewer
```

The Ubuntu viewer refreshes automatically and displays the current path, node liveness, RSSI, last switch latency and UDP statistics.

## Installation

Use the same package on every board:

```bash
sudo ./install.sh Tt --reboot
sudo ./install.sh G1 --reboot
sudo ./install.sh T1 --reboot
sudo ./install.sh G2 --reboot
sudo ./install.sh T2 --reboot
sudo ./install.sh G3 --reboot
sudo ./install.sh T3 --reboot
sudo ./install.sh Tr --reboot
```

For the four new boards, `auto` is also supported through the captured eth0 MAC mapping, but explicit role names are preferred for the demo.

## Diagnostics

```bash
slbctl status
slbctl status-json
slb-vendor-check
slb-doctor
slb-preflight
systemctl status slb-mesh.service --no-pager -l
journalctl -u slb-mesh.service -b --no-pager -n 100
```

If `slb-vendor-check` fails, re-run the current r10 installer for that node; it backs up and atomically restores only mismatched vendor-critical files. If radio startup fails while integrity is good, use:

```bash
sudo slb-radio-recover
```

This performs an integrity check and clean reboot; it does not unload/reload GF61 modules at runtime.
