# Radio safety — r8 data-plane-guard stable base

## Startup ownership

- Tt/T1/T2/T3/Tr call the original vendor `/data/load_gt.sh`.
- G1/G2/G3 call `/data/load_gt_gext.sh`, a minimal G-only extension with gnode0/1/2 and a cfg/alg readiness gate.
- Runtime never unloads/reloads GF61 kernel modules automatically.

## Integrity gate

Before radio startup, the runtime verifies `load_gt.sh`, `uspd`, `ksecurec.ko`, `plat_gf61.ko`, and `gt_gf61.ko` against the packaged known-good size/SHA-256 manifest. A mismatch produces `VENDOR_DATA_CORRUPT` and blocks radio startup.

## Failure policy

Radio startup is attempted once per daemon process. If vendor startup or strict radio health fails, the error is latched. Use `slbctl status` and `slb-vendor-check`; repair by re-running the current r10 installer if integrity fails, then reboot. `slb-radio-recover` performs integrity check + clean reboot only.

## Fast failover

The no-runtime-reload rule does not affect sub-second G switching. Once the radio is healthy, RSSI/link failover uses direct `join_bssid` to an already-known candidate and never touches kernel modules or `uspd`.


## Association truth

On GF61, `iwconfig` can transiently report `Access Point: Not-Associated` after a join has been accepted. the runtime uses `iwpriv vap0 cfg "view_users"` as the primary link-presence signal and identifies the configured G by exact BSSID, matching SSID, or the masked MAC form emitted by the vendor firmware. All T nodes scan once before their first boot-time join. Runtime RSSI failover remains scan-free.

## Runtime zombie-data protection

r8 does not infer data health from `view_users` alone. A dedicated UDP probe checks the actual IP path. The exact observed G3 failure signature is confirmed before automatic recovery: radio users remain listed, every mapped radio peer is unreachable, and both RSSI and MCS user queries fail. The daemon saves diagnostics and performs a rate-limited clean reboot; it never unloads/reloads GF61 modules while running.
