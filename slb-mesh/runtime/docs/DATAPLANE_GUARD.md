# GF61 data-plane guard (r8)

Observed failure: G3 continued to report `vap_role[2], vap_state[1], user_num[2]` for T2/Tr, but ARP for both users failed, both pings failed, and `get_rssi` / `view_mcs` returned `[FAIL]`. Rebooting only G3 restored both users and the Tr topology immediately. This localizes the fault to the G3 GF61 data path / firmware-driver state rather than Linux routing or the topology viewer, but the precise vendor-internal trigger is not proven.

r8 therefore checks actual data delivery with a small UDP request/reply probe. It does not use this slow watchdog for the sub-second RSSI failover benchmark.

G-node recovery: probe all associated mapped T users -> 3 all-peer failures -> clear dynamic neighbor entries -> retry -> verify RSSI and MCS failure signature twice -> write `/var/log/slb-mesh/faults/*.json` -> clean reboot. Automatic reboot is rate-limited to 1 per 900 s. No runtime rmmod/insmod is permitted.

T-node recovery: probe active G -> neighbor refresh -> if a backup exists, direct-BSSID failover; otherwise one direct rejoin after cooldown. No scan is added to the fast path.

## Load-safe confirmation (r9)

A missed 6311 UDP probe is not treated as an ARP failure. Normal probes use a 500 ms timeout. After the configured failure threshold, r9 runs a 3-attempt confirmation burst (600 ms timeout, 50 ms spacing). Any successful confirmation returns the link to ALIVE without mutation. `ip neigh del` is permitted only for neighbor entries already reported by the kernel as FAILED or INCOMPLETE. T-node rejoin/failover is gated by the same confirmation stage.
