#!/usr/bin/env python3
"""Install the narrow Tt G1-power-loss -> G2 scan-index recovery wrapper."""
import json
import sys
from pathlib import Path


MARKER = "# === TT_G1_TO_G2_SCAN_INDEX_V10 ==="
OBSOLETE = (
    "TT_REPEATABLE_FAILOVER_V4",
    "TT_NO_FULLSCAN_V5",
    "TT_ADAPTIVE_SCAN_V6",
    "TT_COMPLETION_DRIVEN_FULLSCAN_V7",
    "TT_TARGET_LOCKED_FULLSCAN_V8",
    "TT_REBIND_ROAM_V9",
    "TT_G1_TO_G2_USPD_REJOIN_V10",
)


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: patch_runtime.py APP TOPOLOGY")
    app_path = Path(sys.argv[1])
    cfg_path = Path(sys.argv[2])
    text = app_path.read_text(encoding="utf-8")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    if MARKER in text:
        raise SystemExit("ERROR: v10 is already present")
    found = [name for name in OBSOLETE if name in text]
    if found:
        raise SystemExit("ERROR: obsolete experimental code remains: " + ", ".join(found))
    for required in (
        "TT_FAST_FAILOVER_3S_V1",
        "TT_FAST_FAILOVER_CACHE_REFRESH_V2",
        "TT_BIDIRECTIONAL_FAILOVER_V3",
    ):
        if required not in text:
            raise SystemExit("ERROR: restored v3 base marker missing: " + required)

    tt = cfg.get("nodes", {}).get("Tt")
    if not isinstance(tt, dict):
        raise SystemExit("ERROR: topology has no Tt")
    actual = [
        (str(v.get("g_id")), str(v.get("bssid", "")).lower(), str(v.get("ssid", "")))
        for v in tt.get("candidates", []) if isinstance(v, dict)
    ]
    expected = [
        ("G1", "88:66:55:44:11:00", "gnode_070"),
        ("G2", "88:66:55:44:22:00", "gnode_071"),
    ]
    if actual != expected:
        raise SystemExit("ERROR: unexpected Tt candidate table: %r" % (actual,))

    anchor = "def build_parser() -> argparse.ArgumentParser:\n"
    if anchor not in text:
        raise SystemExit("ERROR: insertion anchor missing")

    block = r'''# === TT_G1_TO_G2_SCAN_INDEX_V10 ===
# Narrow repair based on the real failure logs:
# - v1-v3 lost time in vap0 down/up and join_bssid;
# - v8 could see gnode_071 but still called join_bssid, which always returned FAIL;
# - the only manual start_join test was made after slb-mesh.service was stopped,
#   so uspd was not guaranteed to be alive.
# This wrapper keeps the healthy, single uspd; never cycles vap0; never invokes
# load_gt; and waits for a triggered scan to settle before start_join(index).
_TT_G2_V10_PREV_FAST_SWITCH = MeshRuntime.fast_switch
_TT_G2_V10_PREV_SELECT = MeshRuntime.select_failover_candidate
_TT_G2_V10_PREV_UPDATE = MeshRuntime.update_association


def _tt_g2_v10_cfg(self: MeshRuntime) -> Dict[str, Any]:
    value = self.global_cfg.get("tt_g1_to_g2_scan_index_v10", {})
    return value if isinstance(value, dict) else {}


def _tt_g2_v10_candidate(self: MeshRuntime) -> Optional[Dict[str, Any]]:
    for item in ordered_candidates(self.cfg):
        if (str(item.get("g_id")) == "G2" and
                normalize_mac(item.get("bssid")) == "88:66:55:44:22:00" and
                str(item.get("ssid")) == "gnode_071"):
            return item
    return None


def _tt_g2_v10_private_ok(result: Dict[str, Any]) -> bool:
    output = (str(result.get("stdout", "")) + "\n" +
              str(result.get("stderr", ""))).upper()
    return bool(result.get("ok") and "[SUCC]" in output and
                "[FAIL]" not in output and "[ERROR]" not in output)


def _tt_g2_v10_users_ok(users: Dict[str, Any]) -> bool:
    raw = str(users.get("raw", "")).upper()
    return bool(users.get("command_ok") and "[SUCC]" in raw and
                "[FAIL]" not in raw and "[ERROR]" not in raw and
                "VAP_STATE[" in raw and "USER_NUM[" in raw)


def _tt_g2_v10_uspd_single() -> Dict[str, Any]:
    result = run(["pgrep", "-x", "uspd"], timeout=0.35)
    pids = sorted(set(int(line.strip()) for line in
                      str(result.get("stdout", "")).splitlines()
                      if line.strip().isdigit()))
    return {"ok": len(pids) == 1, "pids": pids, "command": result}


def _tt_g2_v10_domain_table(show: Dict[str, Any]) -> Dict[str, Any]:
    """Parse one complete BSS table while deliberately ignoring RSSI jitter."""
    raw = str(show.get("stdout", ""))
    domain_lines = [line.strip() for line in raw.splitlines()
                    if line.strip().startswith("DOMAIN_NAME:")]
    rows = parse_scan_output(raw)
    identities = [
        (str(row.get("ssid", "")).strip(), int(row.get("cell_id", -1)),
         int(row.get("channel", -1)))
        for row in rows
    ]
    declared_count = None
    for line in raw.splitlines():
        if "BSS SCANED NUM:" not in line:
            continue
        value = line.split("BSS SCANED NUM:", 1)[1].strip().rstrip(".")
        if value.isdigit():
            declared_count = int(value)
        break
    complete = bool(
        _tt_g2_v10_private_ok(show) and declared_count is not None and
        declared_count == len(domain_lines) == len(rows) and
        all(identity[0] for identity in identities)
    )
    index = next((number for number, identity in enumerate(identities)
                  if identity == ("gnode_071", 2, 375)), None)
    return {
        "complete": complete,
        "index": index,
        "identities": identities,
        "declared_count": declared_count,
        "domain_lines": domain_lines,
    }


def _tt_g2_v10_show_index(self: MeshRuntime) -> Dict[str, Any]:
    timeout = max(0.20, min(0.60, float(
        _tt_g2_v10_cfg(self).get("show_timeout_sec", 0.35))))
    show = run(["iwpriv", self.spark_if, "cfg", "show_bss"], timeout=timeout)
    table = _tt_g2_v10_domain_table(show)
    return {
        "ok": bool(table.get("complete") and table.get("index") is not None),
        "table_valid": bool(table.get("complete")),
        "index": table.get("index"),
        "identities": table.get("identities", []),
        "declared_count": table.get("declared_count"),
        "domain_lines": table.get("domain_lines", []),
        "show": show,
    }


def _tt_g2_v10_fresh_scan(self: MeshRuntime) -> Dict[str, Any]:
    """Run exactly one full scan and never join merely because G2 appears early."""
    cfg = _tt_g2_v10_cfg(self)
    trigger_at = monotonic()
    trigger = run(["iwpriv", self.spark_if, "cfg", "scan 5.2G 5.4G 5.8G"],
                  timeout=0.70)
    if not _tt_g2_v10_private_ok(trigger):
        return {"ok": False, "error": "full scan command rejected", "trigger": trigger}

    # v8 logs show the target line can appear while firmware is still scanning;
    # joining at that point is rejected. Wait from the trigger, then require two
    # stable reads instead of treating first visibility as completion.
    settle = max(2.10, min(3.50, float(cfg.get("scan_settle_sec", 2.20))))
    if self.stop_event.wait(max(0.0, settle - (monotonic() - trigger_at))):
        return {"ok": False, "error": "daemon stopping during scan", "trigger": trigger}
    first = _tt_g2_v10_show_index(self)
    if self.stop_event.wait(max(0.10, min(0.40, float(
            cfg.get("scan_stable_gap_sec", 0.20))))):
        return {"ok": False, "error": "daemon stopping during scan verification",
                "trigger": trigger, "first": first}
    second = _tt_g2_v10_show_index(self)
    # RSSI is intentionally excluded: only BSS identity/order may decide that
    # the firmware's table has settled.
    stable = bool(first.get("identities") == second.get("identities"))
    ok = bool(first.get("table_valid") and second.get("table_valid") and
              first.get("ok") and second.get("ok") and stable and
              first.get("index") == second.get("index"))
    return {"ok": ok, "error": None if ok else "G2 scan table not complete/stable",
            "trigger": trigger, "first": first, "second": second,
            "index": second.get("index") if ok else None,
            "settle_sec": settle, "stable": stable}


def _tt_g2_v10_confirm_hard_loss(self: MeshRuntime) -> Dict[str, Any]:
    cfg = _tt_g2_v10_cfg(self)
    samples = max(3, min(6, int(cfg.get("hard_loss_samples", 4))))
    spacing = max(0.05, min(0.15, float(cfg.get("hard_loss_spacing_sec", 0.08))))
    evidence: List[Dict[str, Any]] = []
    for number in range(samples):
        if self.stop_event.is_set():
            return {"ok": False, "confirmed": False, "stopping": True,
                    "evidence": evidence}
        users = self.view_users()
        peer = self.iw_peer()
        metric = self.read_rssi()
        item = {
            "users_valid": _tt_g2_v10_users_ok(users),
            "user_num": int(users.get("user_num", 0) or 0),
            "peer_command_ok": bool(peer.get("command_ok")),
            "peer_associated": bool(peer.get("associated")),
            "peer_bssid": normalize_mac(peer.get("bssid")),
            "peer_essid": str(peer.get("essid") or ""),
            "rssi_dbm": metric.get("rssi_dbm"),
        }
        # GF61 is proven to retain the dead G1 AP in iwconfig for roughly 30 s.
        # It is stale only when it still identifies the exact old G1.  A G2 or
        # unknown associated peer remains a veto.  Four strict vendor/RSSI
        # samples are required before the stale G1 text is ignored.
        item["stale_old_g1"] = bool(
            item["peer_associated"] and
            item["peer_bssid"] == "88:66:55:44:11:00" and
            item["peer_essid"] in ("", "gnode_070")
        )
        associated_veto = bool(
            item["peer_associated"] and not item["stale_old_g1"]
        )
        evidence.append(item)
        if (not item["users_valid"] or item["user_num"] != 0 or
                not item["peer_command_ok"] or associated_veto or
                item["rssi_dbm"] is not None):
            return {"ok": False, "confirmed": False, "evidence": evidence}
        if number + 1 < samples:
            self.stop_event.wait(spacing)
    return {"ok": True, "confirmed": True, "evidence": evidence}


def _tt_g2_v10_update(self: MeshRuntime) -> Dict[str, Any]:
    result = _TT_G2_V10_PREV_UPDATE(self)
    candidate = result.get("candidate") if isinstance(result, dict) else None
    if self.node_id == "Tt" and isinstance(candidate, dict):
        if str(candidate.get("g_id")) in ("G1", "G2"):
            self._tt_g2_v10_last_live_g = str(candidate.get("g_id"))
            self._tt_g2_v10_target = None
            self._tt_g2_v10_scan_done = False
            self._tt_g2_v10_scan_attempts = 0
            self._tt_g2_v10_last_scan_at = 0.0
            self._tt_g2_v10_cache_join_attempted = False
            self._tt_g2_v10_join_accepted_at = 0.0
            self._tt_g2_v10_last_attempt = 0.0
            self._tt_g2_v10_attempts = 0
    return result


MeshRuntime.update_association = _tt_g2_v10_update


def _tt_g2_v10_select(self: MeshRuntime, current_g: Optional[str]) -> Optional[Dict[str, Any]]:
    enabled = bool(_tt_g2_v10_cfg(self).get("enabled", True))
    if self.node_id == "Tt" and enabled:
        # Bypass every stale v1-v3 selector wrapper for this one direction.
        if (str(current_g or "") == "G1" or
                getattr(self, "_tt_g2_v10_target", None) == "G2" or
                (current_g is None and
                 getattr(self, "_tt_g2_v10_last_live_g", None) == "G1")):
            target = _tt_g2_v10_candidate(self)
            if target:
                return target
    return _TT_G2_V10_PREV_SELECT(self, current_g)


MeshRuntime.select_failover_candidate = _tt_g2_v10_select


def _tt_g2_v10_switch(self: MeshRuntime, candidate: Dict[str, Any], reason: str,
                       trigger_time: Optional[float] = None) -> Dict[str, Any]:
    cfg = _tt_g2_v10_cfg(self)
    target_ok = bool(
        self.node_id == "Tt" and bool(cfg.get("enabled", True)) and
        str(candidate.get("g_id")) == "G2" and
        normalize_mac(candidate.get("bssid")) == "88:66:55:44:22:00"
    )
    if not target_ok:
        return _TT_G2_V10_PREV_FAST_SWITCH(
            self, candidate, reason, trigger_time=trigger_time)

    # The data-plane watchdog must never run the old join_bssid path in parallel.
    # The 50 ms link loop owns this hard-loss transaction.
    if reason == "data_plane_unreachable":
        self._tt_g2_v10_target = "G2"
        self.event("tt_g2_v10_dataplane_action_suppressed")
        return {"ok": True, "deferred": True,
                "reason": "G2 recovery owned by link loop"}
    if reason == "rssi_below_threshold":
        # A physical G1 outage can first surface as three low-RSSI samples just
        # before view_users reaches zero.  Never let that short race enter the
        # old join_bssid -> generic 15-second slow_recover path.  If the link is
        # merely weak, leave it untouched; if it is dead, the next health sample
        # enters the strictly confirmed link-loss path below.
        self.event("tt_g2_v10_rssi_trigger_deferred_to_link_truth")
        return {"ok": True, "skipped": True,
                "reason": "wait for vendor link-loss confirmation"}
    if reason != "link_lost_or_peer_missing":
        return _TT_G2_V10_PREV_FAST_SWITCH(
            self, candidate, reason, trigger_time=trigger_time)

    # Confirmation, state recheck, scan and join are one serialized operation.
    with self._radio_action_lock:
        association = self.update_association()
        existing = association.get("candidate") if isinstance(association, dict) else None
        if isinstance(existing, dict):
            existing_g = str(existing.get("g_id"))
            if existing_g == "G2":
                return {"ok": True, "skipped": True, "reason": "already_connected_G2"}
            return {"ok": True, "skipped": True,
                    "reason": "live_association_%s" % existing_g}

        # update_association has already cleared active_g_id.  Lock the intended
        # direction immediately so neither the link loop nor the data-plane
        # watchdog can fall back into the old G1/join_bssid/15-second chain.
        self._tt_g2_v10_target = "G2"

        accepted_at = float(getattr(self, "_tt_g2_v10_join_accepted_at", 0.0) or 0.0)
        accepted_grace = max(1.2, min(3.0, float(
            cfg.get("accepted_join_grace_sec", 1.8))))
        accepted_age = monotonic() - accepted_at if accepted_at else 999.0
        if accepted_at and accepted_age < accepted_grace:
            with self.lock:
                self.link_state = "TT_G2_JOIN_PENDING"
                self.last_error = None
            return {"ok": True, "deferred": True,
                    "reason": "accepted start_join still settling",
                    "accepted_age_sec": round(accepted_age, 3)}
        if accepted_at:
            self._tt_g2_v10_join_accepted_at = 0.0

        # Do the cheap cooldown check before the four-sample confirmation.  A
        # fresh update_association above still detects and clears any recovered
        # link, while a pending outage does not hammer GF61 private ioctls.
        current = monotonic()
        retry = max(0.8, min(4.0, float(cfg.get("retry_interval_sec", 1.5))))
        last = float(getattr(self, "_tt_g2_v10_last_attempt", 0.0) or 0.0)
        if last and current - last < retry:
            return {"ok": True, "deferred": True, "reason": "v10 retry cooldown"}

        single_uspd = _tt_g2_v10_uspd_single()
        if not single_uspd.get("ok"):
            self.event("tt_g2_v10_blocked_uspd_count", uspd=single_uspd)
            return {"ok": True, "deferred": True,
                    "reason": "requires exactly one existing uspd", "uspd": single_uspd}

        confirmation = _tt_g2_v10_confirm_hard_loss(self)
        if not confirmation.get("confirmed"):
            self.event("tt_g2_v10_hard_loss_not_confirmed", confirmation=confirmation)
            return {"ok": True, "skipped": True,
                    "reason": "hard loss not confirmed", "confirmation": confirmation}

        self._tt_g2_v10_last_attempt = monotonic()
        self._tt_g2_v10_attempts = int(getattr(self, "_tt_g2_v10_attempts", 0) or 0) + 1
        attempt = self._tt_g2_v10_attempts
        started_at = monotonic()
        with self.lock:
            self.link_state = "TT_G2_SCAN_INDEX_JOIN"
            self.last_error = None

        cached = _tt_g2_v10_show_index(self)
        join = None
        verification: Dict[str, Any] = {"ok": False}
        path = "cached_scan_index"
        cache_already_tried = bool(getattr(
            self, "_tt_g2_v10_cache_join_attempted", False))
        scan_done = bool(getattr(self, "_tt_g2_v10_scan_done", False))
        if scan_done and not cached.get("ok"):
            # A previously settled table has disappeared or changed.  Re-open
            # the bounded scan path instead of waiting forever on a stale flag.
            self._tt_g2_v10_scan_done = False
            scan_done = False
        if cached.get("ok") and (not cache_already_tried or scan_done):
            self._tt_g2_v10_cache_join_attempted = True
            join = run(["iwpriv", self.spark_if, "cfg",
                        "start_join %d" % int(cached["index"])], timeout=0.70)
            if _tt_g2_v10_private_ok(join):
                self._tt_g2_v10_join_accepted_at = monotonic()
                verification = self._verify_candidate(
                    candidate, max(1.0, min(2.5, float(cfg.get("cached_join_verify_sec", 1.8)))))

                # start_join is asynchronous.  A command accepted by firmware
                # must get its full grace window; starting a scan here would race
                # that join and recreate the polluted state seen in old patches.
                if not verification.get("ok") and not scan_done:
                    with self.lock:
                        self.link_state = "TT_G2_JOIN_PENDING"
                        self.last_error = None
                    result = {"ok": True, "deferred": True,
                              "reason": "accepted cached start_join pending",
                              "uspd": single_uspd, "confirmation": confirmation,
                              "cached": cached, "join": join,
                              "verification": verification}
                    self.event("tt_g2_v10_join_pending", result=result)
                    return result

        fresh = None
        # A rejected/missing/stale cache gets a bounded fresh-scan budget.  A
        # rejected or incomplete scan never permanently consumes the episode:
        # two attempts are allowed, then a short cooldown opens a new round.
        if not verification.get("ok") and not bool(getattr(self, "_tt_g2_v10_scan_done", False)):
            scan_attempts = int(getattr(self, "_tt_g2_v10_scan_attempts", 0) or 0)
            last_scan = float(getattr(self, "_tt_g2_v10_last_scan_at", 0.0) or 0.0)
            max_scans = max(1, min(3, int(cfg.get("max_scans_per_round", 2))))
            scan_retry = max(0.8, min(3.0, float(cfg.get("scan_retry_interval_sec", 1.2))))
            scan_round_cooldown = max(3.0, min(10.0, float(
                cfg.get("scan_round_cooldown_sec", 4.0))))
            scan_age = monotonic() - last_scan if last_scan else 999.0
            if scan_attempts >= max_scans:
                if scan_age < scan_round_cooldown:
                    return {"ok": True, "deferred": True,
                            "reason": "fresh scan round cooling down",
                            "scan_attempts": scan_attempts,
                            "retry_after_sec": round(scan_round_cooldown - scan_age, 3)}
                scan_attempts = 0
                self._tt_g2_v10_scan_attempts = 0
            if last_scan and scan_age < scan_retry:
                return {"ok": True, "deferred": True,
                        "reason": "fresh scan retry cooldown",
                        "scan_attempts": scan_attempts,
                        "retry_after_sec": round(scan_retry - scan_age, 3)}
            path = "settled_fresh_scan_index"
            self._tt_g2_v10_scan_attempts = scan_attempts + 1
            fresh = _tt_g2_v10_fresh_scan(self)
            # Cooldowns are measured from completion, not trigger time, so two
            # expensive scans cannot run back-to-back merely because the first
            # one spent 2.2 seconds waiting for firmware completion.
            self._tt_g2_v10_last_scan_at = monotonic()
            if fresh.get("ok"):
                self._tt_g2_v10_scan_done = True
                self._tt_g2_v10_scan_attempts = 0
                join = run(["iwpriv", self.spark_if, "cfg",
                            "start_join %d" % int(fresh["index"])], timeout=0.70)
                if _tt_g2_v10_private_ok(join):
                    self._tt_g2_v10_join_accepted_at = monotonic()
                    verification = self._verify_candidate(
                        candidate, max(1.2, min(3.0, float(cfg.get("fresh_join_verify_sec", 2.2)))))

        success = bool(verification.get("ok"))
        elapsed_ms = round((monotonic() - started_at) * 1000.0, 3)
        trigger_ms = None if trigger_time is None else round(
            (monotonic() - trigger_time) * 1000.0, 3)
        switch = {
            "timestamp": now(), "reason": "g1_power_loss_scan_index_v10",
            "from_g": "G1", "from_bssid": "88:66:55:44:11:00",
            "to_g": "G2", "to_bssid": "88:66:55:44:22:00",
            "attempt": attempt, "path": path, "transaction_ms": elapsed_ms,
            "trigger_to_connected_ms": trigger_ms if success else None,
            "success": success,
        }
        with self.lock:
            self.last_switch = switch
            self.switch_history.append(switch)
            self.switch_history = self.switch_history[-50:]
            if success:
                self.active_g_id = "G2"
                self.active_bssid = "88:66:55:44:22:00"
                self.link_state = "CONNECTED"
                self.last_error = None
            else:
                self.link_state = "DEGRADED"
                self.last_error = "Tt G2 scan-index join pending"

        result = {"ok": success, "switch": switch, "uspd": single_uspd,
                  "confirmation": confirmation, "cached": cached,
                  "fresh": fresh, "join": join, "verification": verification}
        self.event("tt_g2_v10_success" if success else "tt_g2_v10_failed", result=result)
        if success:
            self._tt_g2_v10_target = None
            self._tt_g2_v10_scan_done = False
            self._tt_g2_v10_scan_attempts = 0
            self._tt_g2_v10_last_scan_at = 0.0
            self._tt_g2_v10_cache_join_attempted = False
            self._tt_g2_v10_join_accepted_at = 0.0
            self._tt_g2_v10_last_attempt = 0.0
            self._tt_g2_v10_attempts = 0
            try:
                self._dp_peer_failures["G2"] = 0
            except Exception:
                pass
            return result

        # Keep the target locked to G2 and suppress the legacy 15-second scan.
        # Later retries reuse the now-settled table and issue start_join only;
        # they never cycle vap0, restart uspd, or trigger a scan storm.
        result.update({"ok": True, "deferred": True,
                       "reason": "bounded G2 retry pending"})
        return result


MeshRuntime.fast_switch = _tt_g2_v10_switch
# === END TT_G1_TO_G2_SCAN_INDEX_V10 ===


'''
    text = text.replace(anchor, block + anchor, 1)

    global_cfg = cfg.setdefault("global", {})
    for key in ("tt_fast_failover", "tt_fast_failover_cache_refresh", "tt_bidirectional_failover"):
        value = global_cfg.get(key)
        if not isinstance(value, dict):
            raise SystemExit("ERROR: expected dictionary config: " + key)
        value["enabled"] = False
    global_cfg["tt_g1_to_g2_scan_index_v10"] = {
        "enabled": True,
        "hard_loss_samples": 4,
        "hard_loss_spacing_sec": 0.08,
        "show_timeout_sec": 0.35,
        "cached_join_verify_sec": 1.2,
        "accepted_join_grace_sec": 1.8,
        "scan_settle_sec": 2.2,
        "scan_stable_gap_sec": 0.2,
        "fresh_join_verify_sec": 1.4,
        "retry_interval_sec": 1.0,
        "max_scans_per_round": 2,
        "scan_retry_interval_sec": 1.2,
        "scan_round_cooldown_sec": 4.0,
    }
    tt.setdefault("fast_link", {}).setdefault("failback", {})["enabled"] = False

    app_path.write_text(text, encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
