# Changelog

## 4.0.9-unified-eight-board-ppt-topology

- Corrected the relay graph to the PPT topology.
- Removed G2 from T1 candidates; T1 now associates only with G3.
- T2 now associates only with G1 and relays wirelessly received traffic over B2 Ethernet into G2.
- T3 is enabled, associates only with G2, and relays into G3 over B3 Ethernet.
- G2 accepts both Tt wireless ingress and T2 wired ingress on UDP/6001, then forwards to T3.
- G3 accepts either T1 wireless ingress or T3 wired ingress on UDP/6001, then forwards to Tr.
- Added G1 branch guard: normal branch G1→T1; obstruction branch G1→T2. T1 reports primary G3 link health over B1 Ethernet.
- Added `slbctl branch primary|backup|auto` for deterministic staging before live obstruction tests.
- Updated route viewer edges to G1↔T2 and G2↔T3, removing the incorrect T1↔G2 and T2↔G3 edges.
- Included the Tr local-viewer state-file permission fix (0644 after atomic replace).
- Retained r9 load-safe dataplane watchdog and all NetworkManager/SSH safety rules.

## 4.0.8-unified-eight-board-demo-load-safe-watchdog

- Makes the data-plane watchdog load-safe after sustained 8–10 Mbps tests produced repeated false `dataplane_neighbor_refresh_recovered` events while business UDP remained healthy.
- Normal probe timeout increased from 250 ms to 500 ms. After the failure threshold, a separate 3-attempt confirmation burst (600 ms timeout, 50 ms spacing) runs **before any recovery action**.
- A transient confirmation success is recorded as `dataplane_transient_probe_recovered`; it does not clear ARP, rejoin, fail over, or reboot.
- Linux neighbor entries are cleared only when `ip neigh` itself reports `FAILED` or `INCOMPLETE`. Healthy `REACHABLE/STALE/DELAY/PROBE` entries are never mutated because a userspace probe was late.
- T-node watchdog uses the same confirmation gate before neighbor refresh, direct rejoin, or backup-G failover. The independent 50 ms RSSI fast-switch path is unchanged.
- `recovery_action` is now a current-action field and clears on the next healthy cycle. Historical information is preserved as `last_recovery_action`, `last_recovery_at`, and `recovery_count`.
- Bundled `udp_source.py` now uses deadline-based pacing, so requested 500/760/950 pps tests no longer undershoot because `sleep(1/pps)` accumulates sender overhead.
- Keeps the r8 real zombie-stall protection: exact G-node global stall signature (`view_users` populated + all data probes dead + `get_rssi` FAIL + `view_mcs` FAIL) is still fault-captured and recovered only by rate-limited clean reboot; no runtime kernel-module reload is introduced.
- Preserves all prior NetworkManager/SSH, vendor-integrity, private-ioctl, launcher, association, USB power, topology, and socket-buffer safety fixes.

## 4.0.6-unified-eight-board-demo-launcher-safe

- Fixed the T2 boot failure where strict radio health was already `ready` but the daemon latched `RADIO_ERROR` with `vendor radio start failed: ready`.
- Root cause: the original vendor `/data/load_gt.sh` backgrounds `uspd`; capturing launcher stdout/stderr with `subprocess.PIPE` lets that background process keep the pipe open, so Python timed out after 30 s even though `vap0` was healthy.
- Vendor loader output is now redirected to `/var/log/slb-mesh/vendor-radio-start.log` (regular file), so launcher completion is no longer coupled to background-child pipe EOF.
- Added a strict-health fallback: if a vendor launcher reports a timeout/non-zero result but vap0/IP/MAC/private ioctls are already strictly healthy, startup continues with a warning instead of latching a false `RADIO_ERROR`.
- Keeps r6 association behavior unchanged: every T node primes the BSS cache with a boot scan and verifies association using GF61 `view_users`.
- Adds a userspace-only `uspd` guard: if a service restart leaves vap0 healthy but systemd has killed `uspd`, the daemon restarts only `/data/uspd` and does not reload GF61 kernel modules.

## 4.0.5-unified-eight-board-demo-association-safe

- T2 hardware validation confirmed `scan -> join_bssid -> view_users/get_rssi/view_mcs` is healthy.
- GF61 `view_users` is now the authoritative association signal; transient `iwconfig Access Point: Not-Associated` no longer causes false link loss.
- Added masked-MAC matching for vendor output such as `88:xx:xx:xx:33:00`.
- Every T node performs one full boot-time scan before its first join, including single-candidate nodes such as T2/Tr. Runtime failover remains scan-free.
- Startup `join_bssid` command timeout increased to 10 s because T2 measured an approximately 6.2 s blocking vendor ioctl during first association.
- Startup verification is separate from the vendor command timeout and checks `view_users` plus target BSSID/SSID evidence.
- Fast-switch command timeout remains independently bounded at 0.6 s; sub-second switch performance still requires hardware measurement.
- Preserved r5 vendor-integrity repair, original T-node loader, G-only extension loader, NetworkManager safety, UDP relay, route trace, and topology viewer.

## 4.0.4-unified-eight-board-demo-stable-base

- T2 root cause confirmed: `plat_gf61.ko` and `gt_gf61.ko` were zero bytes; restoring the known-good files restored `alg/cali/cfg`.
- Added known-good vendor baseline + size/SHA-256 manifest.
- Installer backs up and atomically repairs mismatched vendor-critical files.
- Runtime blocks radio startup as `VENDOR_DATA_CORRUPT` if integrity fails.
- T nodes now call original `/data/load_gt.sh`; G nodes use minimal `/data/load_gt_gext.sh`.
- Removed all automatic runtime GF61 module unload/reload recovery.
- Radio startup failure is latched until service restart/reboot.
- Preserved NetworkManager/SSH safety, strict radio health, fast RSSI failover design, UDP relay, route trace, and Tr live topology viewer.
