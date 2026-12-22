#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified eight-board SparkLink Mesh POC daemon.

Design goals for the 2026-09-02 demo:
- one identical codebase on Tt/G1/T1/G2/T2/G3/T3/Tr;
- role selected only by /etc/slb-mesh/node_id and topology.json;
- no per-board route-watch shell scripts;
- fast RSSI-triggered direct-BSSID failover without a scan in the critical path;
- raw UDP forwarding suitable for low-latency MPEG-TS/RTP style live video;
- autonomous, periodic route traces and node heartbeats to Tr;
- Tr persists a real-time topology snapshot consumed by a separate viewer.

Python 3.8+, standard library only.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import signal
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from slb_common import (
    append_jsonl,
    atomic_write_json,
    bind_to_device,
    candidate_map,
    carrier,
    ema,
    interface_exists,
    interface_ipv4,
    interface_mac,
    non_mesh_ipv4,
    load_json,
    monotonic,
    node_by_id,
    normalize_mac,
    masked_mac_matches,
    now,
    ordered_candidates,
    parse_get_rssi,
    parse_iwconfig,
    parse_scan_output,
    parse_view_users,
    run,
    run_logged,
    set_socket_buffers,
    wired_action,
)

VERSION = "4.0.9-unified-eight-board-ppt-topology"
DEFAULT_TOPOLOGY = "/etc/slb-mesh/topology.json"
DEFAULT_NODE_ID = "/etc/slb-mesh/node_id"
STATE_DIR = "/var/lib/slb-mesh"
STATE_PATH = STATE_DIR + "/state.json"
LIVE_TOPOLOGY_PATH = STATE_DIR + "/live_topology.json"
EVENT_LOG = "/var/log/slb-mesh/events.jsonl"
CONTROL_MAGIC = b"SLBCTRL4\x00"
PROBE_MAGIC = b"SLBPROBE8\x00"
BRANCH_MAGIC = b"SLBBRANCH1\x00"
AUTO_RECOVERY_PATH = STATE_DIR + "/auto_recovery.json"


class MeshRuntime:
    def __init__(self, topology_path: str, node_id_path: str) -> None:
        self.topology_path = topology_path
        self.topology = load_json(topology_path)
        with open(node_id_path, "r", encoding="utf-8") as handle:
            self.node_id = handle.read().strip()
        self.cfg = node_by_id(self.topology, self.node_id)
        self.global_cfg = self.topology.get("global", {})
        self.spark_if = str(self.global_cfg.get("sparklink_interface", "vap0"))
        self.stop_event = threading.Event()
        self.lock = threading.RLock()
        self.started_at = now()
        self.started_monotonic = monotonic()
        self.radio_started_at: Optional[float] = None
        self._radio_first_start_attempt = True
        self._radio_start_attempted = False
        self._radio_fault_latched = False
        self._vendor_integrity_cache: Dict[str, Any] = {"ok": False, "reason": "not_checked", "timestamp": None}
        self._radio_health_cache: Dict[str, Any] = {
            "ready": False, "reason": "not_checked", "timestamp": None
        }
        # Wired-network safety state.  We never write an eth0 address while the
        # carrier is down or while NetworkManager/DHCP is still inside its
        # management-probe window.  This avoids NetworkManager assuming our
        # temporary 172.20.x address as the primary external connection.
        self._wired_last_carrier: Optional[bool] = None
        self._wired_probe_until: Optional[float] = None
        self._wired_mode = "INITIALIZING"
        self._wired_nm_forced_unmanaged = False
        self._wired_last_action: Optional[str] = None
        self._wired_nm_state: Dict[str, Any] = {}
        self.active_g_id: Optional[str] = None
        self.active_bssid: Optional[str] = None
        self.current_rssi_dbm: Optional[int] = None
        self.rssi_ema_dbm: Optional[float] = None
        self.current_rsrp_dbm: Optional[int] = None
        self.current_snr_db: Optional[int] = None
        self.link_state = "INITIALIZING"
        self.last_error: Optional[str] = None
        self.last_switch: Optional[Dict[str, Any]] = None
        self.switch_history: List[Dict[str, Any]] = []
        self.scan_cache: Dict[str, Any] = {"timestamp": None, "results": []}
        self.business_stats: Dict[str, Any] = {
            "state": "STOPPED", "packets_rx": 0, "bytes_rx": 0,
            "packets_tx": 0, "bytes_tx": 0, "drops": 0,
            "last_packet_at": None, "last_target": None, "last_error": None,
            "last_interarrival_ms": None, "max_interarrival_ms": 0.0,
        }
        self.control_stats: Dict[str, Any] = {
            "packets_rx": 0, "packets_tx": 0, "drops": 0,
            "last_packet_at": None, "last_error": None,
        }
        self.dataplane_stats: Dict[str, Any] = {
            "state": "UNKNOWN", "peer": None, "last_probe_at": None,
            "last_ok_at": None, "last_rtt_ms": None, "consecutive_failures": 0,
            "last_error": None, "peers": {}, "recovery_action": None,
            "last_recovery_action": None, "last_recovery_at": None,
            "recovery_count": 0,
        }
        self.usb_power_guard: Dict[str, Any] = {"ok": False, "devices": [], "timestamp": None}
        self._dp_peer_failures: Dict[str, int] = {}
        self._gnode_all_failures = 0
        self._gnode_stall_signature_failures = 0
        self._auto_reboot_requested = False
        self._radio_action_lock = threading.RLock()
        self._last_dp_recovery_attempt = 0.0
        self.live_nodes: Dict[str, Any] = {}
        self.latest_trace: Optional[Dict[str, Any]] = None
        self.branch_status: Dict[str, Any] = {
            "mode": "primary", "effective_mode": "primary", "override": None,
            "source_node_id": None, "last_report_at": None, "last_report": None,
            "healthy_consecutive": 0, "unhealthy_consecutive": 0,
            "last_change_at": None, "switch_count": 0, "reason": "not_configured",
        }
        if isinstance(self.cfg.get("branch_guard"), dict) and self.cfg.get("branch_guard", {}).get("enabled"):
            self.branch_status.update({"mode": "backup", "effective_mode": "backup",
                                       "source_node_id": self.cfg.get("branch_guard", {}).get("source_node_id"),
                                       "reason": "waiting_for_primary_health"})
        self.threads: List[threading.Thread] = []
        self.http_server: Optional[ThreadingHTTPServer] = None
        os.makedirs(STATE_DIR, exist_ok=True)

    def fast_cfg(self) -> Dict[str, Any]:
        base = dict(self.global_cfg.get("fast_link", {}))
        override = self.cfg.get("fast_link", {})
        if isinstance(override, dict):
            nested = dict(base.get("failback", {})) if isinstance(base.get("failback"), dict) else {}
            base.update({k: v for k, v in override.items() if k != "failback"})
            if isinstance(override.get("failback"), dict):
                nested.update(override["failback"])
            base["failback"] = nested
        return base

    # ---------- logging / state ----------
    def event(self, event: str, **fields: Any) -> None:
        payload = {"timestamp": now(), "node_id": self.node_id, "event": event}
        payload.update(fields)
        try:
            append_jsonl(EVENT_LOG, payload)
        except OSError:
            pass

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "version": VERSION,
                "node_id": self.node_id,
                "logical_owner": self.cfg.get("logical_owner"),
                "role": self.cfg.get("role"),
                "profile": self.cfg.get("profile"),
                "started_at": self.started_at,
                "timestamp": now(),
                "link": {
                    "state": self.link_state,
                    "active_g_id": self.active_g_id,
                    "active_bssid": self.active_bssid,
                    "rssi_dbm": self.current_rssi_dbm,
                    "rssi_ema_dbm": round(self.rssi_ema_dbm, 2) if self.rssi_ema_dbm is not None else None,
                    "rsrp_dbm": self.current_rsrp_dbm,
                    "snr_db": self.current_snr_db,
                    "last_error": self.last_error,
                    "last_switch": self.last_switch,
                },
                "wired": self.wired_snapshot(),
                "radio": self.radio_snapshot(quick=True),
                "vendor_integrity": dict(self._vendor_integrity_cache),
                "business": dict(self.business_stats),
                "control": dict(self.control_stats),
                "dataplane": dict(self.dataplane_stats),
                "branch": dict(self.branch_status),
                "usb_power_guard": dict(self.usb_power_guard),
                "scan_cache": dict(self.scan_cache),
            }

    def brief(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "node_id": self.node_id,
                "role": self.cfg.get("role"),
                "logical_owner": self.cfg.get("logical_owner"),
                "link_state": self.link_state,
                "active_g_id": self.active_g_id,
                "active_bssid": self.active_bssid,
                "rssi_dbm": self.current_rssi_dbm,
                "rssi_ema_dbm": round(self.rssi_ema_dbm, 2) if self.rssi_ema_dbm is not None else None,
                "snr_db": self.current_snr_db,
                "business_rx": int(self.business_stats.get("packets_rx", 0)),
                "business_tx": int(self.business_stats.get("packets_tx", 0)),
                "business_drops": int(self.business_stats.get("drops", 0)),
                "business_last_gap_ms": self.business_stats.get("last_interarrival_ms"),
                "business_max_gap_ms": self.business_stats.get("max_interarrival_ms"),
                "last_switch": self.last_switch,
                "dataplane_state": self.dataplane_stats.get("state"),
                "dataplane_peer": self.dataplane_stats.get("peer"),
                "dataplane_failures": self.dataplane_stats.get("consecutive_failures", 0),
                "branch_mode": self.branch_status.get("effective_mode"),
                "branch_reason": self.branch_status.get("reason"),
                "timestamp": now(),
            }

    def state_writer_loop(self) -> None:
        interval = float(self.global_cfg.get("state_write_interval_sec", 0.5))
        while not self.stop_event.is_set():
            try:
                atomic_write_json(STATE_PATH, self.snapshot())
                if self.node_id == "Tr":
                    with self.lock:
                        live = {
                            "version": VERSION,
                            "timestamp": now(),
                            "trace": self.latest_trace,
                            "nodes": dict(self.live_nodes),
                            "base_topology": self.topology.get("viewer", {}),
                        }
                    atomic_write_json(LIVE_TOPOLOGY_PATH, live)
            except Exception as exc:
                self.event("state_write_error", error=str(exc))
            self.stop_event.wait(max(0.1, interval))

    # ---------- USB/data-plane guard ----------
    def dataplane_cfg(self) -> Dict[str, Any]:
        value = self.global_cfg.get("dataplane_watchdog", {})
        return dict(value) if isinstance(value, dict) else {}

    def enforce_usb_power_guard(self) -> Dict[str, Any]:
        """Force the always-on GF61 USB transport out of Linux autosuspend."""
        devices = []
        for base in glob.glob("/sys/bus/usb/devices/*"):
            try:
                with open(os.path.join(base, "idVendor"), encoding="ascii") as h:
                    vendor = h.read().strip().lower()
                with open(os.path.join(base, "idProduct"), encoding="ascii") as h:
                    product = h.read().strip().lower()
            except OSError:
                continue
            if vendor != "12d1" or product != "1443":
                continue
            item = {"path": base, "control": None, "autosuspend_delay_ms": None, "errors": []}
            control = os.path.join(base, "power", "control")
            delay = os.path.join(base, "power", "autosuspend_delay_ms")
            try:
                with open(control, "w", encoding="ascii") as h:
                    h.write("on\n")
                with open(control, encoding="ascii") as h:
                    item["control"] = h.read().strip()
            except OSError as exc:
                item["errors"].append("control: %s" % exc)
            if os.path.exists(delay):
                try:
                    with open(delay, "w", encoding="ascii") as h:
                        h.write("-1\n")
                    with open(delay, encoding="ascii") as h:
                        item["autosuspend_delay_ms"] = h.read().strip()
                except OSError as exc:
                    item["errors"].append("autosuspend_delay_ms: %s" % exc)
            devices.append(item)
        result = {"ok": bool(devices) and all(not d["errors"] for d in devices),
                  "devices": devices, "timestamp": now()}
        self.usb_power_guard = result
        self.event("usb_power_guard", result=result)
        return result

    def probe_responder_loop(self) -> None:
        cfg = self.dataplane_cfg()
        if not cfg.get("enabled", True):
            return
        port = int(cfg.get("probe_port", 6311))
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        set_socket_buffers(sock, 262144)
        sock.settimeout(0.5)
        try:
            sock.bind(("0.0.0.0", port))
            while not self.stop_event.is_set():
                try:
                    data, peer = sock.recvfrom(512)
                except socket.timeout:
                    continue
                except OSError:
                    if self.stop_event.is_set():
                        break
                    continue
                if not data.startswith(PROBE_MAGIC):
                    continue
                nonce = data[len(PROBE_MAGIC):]
                if len(nonce) > 128:
                    continue
                try:
                    sock.sendto(PROBE_MAGIC + b"ACK|" + nonce + b"|" + self.node_id.encode("ascii"), peer)
                except OSError:
                    pass
        finally:
            sock.close()

    def probe_peer(self, host: str, device: Optional[str], timeout_sec: Optional[float] = None) -> Dict[str, Any]:
        cfg = self.dataplane_cfg()
        port = int(cfg.get("probe_port", 6311))
        timeout = float(timeout_sec if timeout_sec is not None else cfg.get("probe_timeout_sec", 0.25))
        nonce = uuid.uuid4().hex.encode("ascii")
        started = monotonic()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        set_socket_buffers(sock, 262144)
        bind_error = bind_to_device(sock, device)
        sock.settimeout(max(0.05, timeout))
        try:
            sock.sendto(PROBE_MAGIC + nonce, (str(host), port))
            data, peer = sock.recvfrom(512)
            expected = PROBE_MAGIC + b"ACK|" + nonce + b"|"
            ok = data.startswith(expected)
            return {"ok": ok, "host": host, "device": device, "peer": peer[0],
                    "rtt_ms": round((monotonic() - started) * 1000.0, 3),
                    "bind_error": bind_error, "error": None if ok else "probe reply mismatch"}
        except OSError as exc:
            return {"ok": False, "host": host, "device": device,
                    "rtt_ms": round((monotonic() - started) * 1000.0, 3),
                    "bind_error": bind_error, "error": str(exc)}
        finally:
            sock.close()

    def _set_dataplane_summary(self, state: str, peer: Optional[str], failures: int,
                               probe: Optional[Dict[str, Any]] = None,
                               error: Optional[str] = None,
                               recovery_action: Optional[str] = None) -> None:
        with self.lock:
            self.dataplane_stats["state"] = state
            self.dataplane_stats["peer"] = peer
            self.dataplane_stats["consecutive_failures"] = int(failures)
            self.dataplane_stats["last_probe_at"] = now()
            if probe and probe.get("ok"):
                self.dataplane_stats["last_ok_at"] = now()
                self.dataplane_stats["last_rtt_ms"] = probe.get("rtt_ms")
                self.dataplane_stats["last_error"] = None
            elif error is not None:
                self.dataplane_stats["last_error"] = error
            if recovery_action is not None:
                self.dataplane_stats["recovery_action"] = recovery_action
                self.dataplane_stats["last_recovery_action"] = recovery_action
                self.dataplane_stats["last_recovery_at"] = now()
                self.dataplane_stats["recovery_count"] = int(self.dataplane_stats.get("recovery_count", 0)) + 1
            elif state in ("ALIVE", "DEGRADED", "NO_RADIO_USERS"):
                # recovery_action describes an action happening *now*.  Do not
                # leave a historical NEIGHBOR_REFRESH stuck on a healthy node.
                self.dataplane_stats["recovery_action"] = None

    def neighbor_health(self, host: str, device: Optional[str]) -> Dict[str, Any]:
        if not host or not device:
            return {"ok": False, "state": "UNKNOWN", "raw": "", "refreshable": False}
        result = run(["ip", "neigh", "show", str(host), "dev", str(device)], timeout=0.5)
        raw = str(result.get("stdout", "")).strip()
        upper = raw.upper()
        state = "NONE"
        for candidate in ("FAILED", "INCOMPLETE", "REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT", "NOARP"):
            if candidate in upper.split():
                state = candidate
                break
        refreshable = state in ("FAILED", "INCOMPLETE")
        return {"ok": bool(result.get("ok")), "state": state, "raw": raw,
                "refreshable": refreshable}

    def clear_neighbor(self, host: str, device: Optional[str]) -> None:
        if host and device:
            run(["ip", "neigh", "del", str(host), "dev", str(device)], timeout=0.5)

    def confirm_probe(self, host: str, device: Optional[str]) -> Dict[str, Any]:
        """Confirm a suspected outage without touching ARP or radio state.

        Business traffic and the probe responder share the Python process.  Under
        sustained UDP load a single 250-500 ms probe can occasionally miss even
        though the data path is healthy.  Confirmation therefore uses a short
        burst with a more generous timeout before any recovery action is taken.
        """
        cfg = self.dataplane_cfg()
        attempts = max(1, int(cfg.get("confirm_probe_attempts", 3)))
        timeout = max(0.1, float(cfg.get("confirm_probe_timeout_sec", 0.6)))
        spacing = max(0.0, float(cfg.get("confirm_probe_spacing_sec", 0.05)))
        last: Dict[str, Any] = {"ok": False, "host": host, "error": "confirmation not run"}
        for index in range(attempts):
            last = self.probe_peer(host, device, timeout_sec=timeout)
            if last.get("ok"):
                last = dict(last)
                last["confirm_attempt"] = index + 1
                return last
            if index + 1 < attempts and spacing:
                self.stop_event.wait(spacing)
        last = dict(last)
        last["confirm_attempt"] = attempts
        return last

    def view_mcs_health(self) -> Dict[str, Any]:
        result = run(["iwpriv", self.spark_if, "alg", "view_mcs"], timeout=0.35)
        raw = (str(result.get("stdout", "")) + "\n" + str(result.get("stderr", ""))).strip()
        upper = raw.upper()
        good = bool(result.get("ok") and "[FAIL]" not in upper and "UL_MCS[" in upper and "DL_MCS[" in upper)
        return {"ok": good, "command_ok": bool(result.get("ok")), "raw": raw,
                "elapsed_ms": result.get("elapsed_ms")}

    def gnode_radio_peers(self, users: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        users = users or self.view_users()
        peers: List[Dict[str, Any]] = []
        for row in users.get("users", []):
            matches = []
            for nid, cfg in self.topology.get("nodes", {}).items():
                if str(cfg.get("role")) != "tnode":
                    continue
                if masked_mac_matches(row.get("mac"), cfg.get("sparklink_mac")):
                    matches.append((nid, cfg))
            if len(matches) == 1:
                nid, cfg = matches[0]
                peers.append({"node_id": nid, "ip": cfg.get("sparklink_ip"),
                              "mac": cfg.get("sparklink_mac"), "user_idx": row.get("user_idx")})
        return peers

    def _read_recovery_guard(self) -> Dict[str, Any]:
        try:
            return load_json(AUTO_RECOVERY_PATH)
        except (OSError, ValueError, TypeError):
            return {}

    def _auto_reboot_allowed(self) -> Tuple[bool, Dict[str, Any]]:
        cfg = self.dataplane_cfg()
        max_count = int(cfg.get("gnode_auto_reboot_max_per_window", 1))
        window = float(cfg.get("gnode_auto_reboot_window_sec", 900.0))
        data = self._read_recovery_guard()
        history = []
        t = now()
        for value in data.get("timestamps", []):
            try:
                ts = float(value)
            except (TypeError, ValueError):
                continue
            if 0 <= t - ts <= window:
                history.append(ts)
        return len(history) < max_count, {"timestamps": history, "window_sec": window, "max": max_count}

    def capture_fault_bundle(self, reason: str, extra: Optional[Dict[str, Any]] = None) -> str:
        stamp = str(int(now()))
        directory = "/var/log/slb-mesh/faults"
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "%s-%s-%s.json" % (stamp, self.node_id, reason.replace("/", "_")))
        commands = {
            "ip_addr": ["ip", "-br", "addr"],
            "ip_route": ["ip", "route"],
            "ip_neigh": ["ip", "neigh", "show", "dev", self.spark_if],
            "view_users": ["iwpriv", self.spark_if, "cfg", "view_users"],
            "get_rssi": ["iwpriv", self.spark_if, "cfg", "get_rssi"],
            "view_mcs": ["iwpriv", self.spark_if, "alg", "view_mcs"],
            "iwconfig": ["iwconfig", self.spark_if],
        }
        outputs = {name: run(cmd, timeout=0.8) for name, cmd in commands.items()}
        dmesg = run(["bash", "-lc", "dmesg | grep -Ei 'gf61|vap0|GT0|hipriv|uspd|hisi|firmware|usb' | tail -n 300"], timeout=1.2)
        payload = {"timestamp": now(), "node_id": self.node_id, "reason": reason,
                   "status": self.snapshot(), "commands": outputs, "dmesg": dmesg,
                   "extra": extra or {}}
        try:
            atomic_write_json(path, payload)
        except OSError:
            pass
        return path

    def request_safe_reboot(self, reason: str, extra: Optional[Dict[str, Any]] = None) -> bool:
        if self._auto_reboot_requested:
            return False
        allowed, guard = self._auto_reboot_allowed()
        fault_path = self.capture_fault_bundle(reason, extra)
        if not allowed:
            self._set_dataplane_summary("DEAD", None, self._gnode_all_failures,
                                        error=reason, recovery_action="AUTO_REBOOT_BLOCKED")
            self.event("auto_reboot_blocked", reason=reason, guard=guard, fault_path=fault_path)
            return False
        self._auto_reboot_requested = True
        history = list(guard.get("timestamps", [])) + [now()]
        try:
            atomic_write_json(AUTO_RECOVERY_PATH, {"timestamps": history, "reason": reason,
                                                   "node_id": self.node_id, "fault_path": fault_path})
        except OSError:
            pass
        with self.lock:
            self.link_state = "AUTO_RECOVER_REBOOT"
            self.last_error = reason
        self._set_dataplane_summary("DEAD", None, self._gnode_all_failures,
                                    error=reason, recovery_action="SAFE_REBOOT")
        self.event("auto_reboot_requested", reason=reason, guard=guard, fault_path=fault_path)
        run(["sync"], timeout=1.0)
        run(["systemctl", "reboot"], timeout=1.0)
        return True

    def gnode_dataplane_cycle(self) -> Dict[str, Any]:
        """Validate the G-node *real* user data path, not just association metadata.

        The field failure on G3 had this exact signature: ``view_users`` still
        listed T2 and Tr, Linux routes were correct, but both ARP/IP paths were
        dead and both ``get_rssi`` and ``view_mcs`` returned ``[FAIL]``.  A G
        node is therefore healthy only when its associated users can answer the
        lightweight UDP probe.  Recovery deliberately never unloads kernel
        modules at runtime; the exact global-stall signature is captured and a
        rate-limited clean reboot is used because that is the recovery proven on
        the real board.
        """
        cfg = self.dataplane_cfg()
        users = self.view_users()
        user_num = int(users.get("user_num", 0)) if users.get("command_ok") else 0
        peers = self.gnode_radio_peers(users)
        peer_stats: Dict[str, Any] = {}
        if user_num <= 0:
            self._gnode_all_failures = 0
            self._gnode_stall_signature_failures = 0
            self._set_dataplane_summary("NO_RADIO_USERS", None, 0, error=None)
            with self.lock:
                self.dataplane_stats["peers"] = {}
            return {"ok": True, "users": users, "peers": [], "state": "NO_RADIO_USERS"}
        if not peers:
            self._gnode_all_failures = 0
            self._gnode_stall_signature_failures = 0
            self._set_dataplane_summary("UNMAPPED_RADIO_USERS", None, 0,
                                        error="associated users cannot be mapped to topology")
            return {"ok": False, "users": users, "peers": [], "state": "UNMAPPED_RADIO_USERS"}

        successes = 0
        for peer in peers:
            host = str(peer.get("ip"))
            result = self.probe_peer(host, self.spark_if)
            key = str(peer.get("node_id"))
            count = 0 if result.get("ok") else self._dp_peer_failures.get(key, 0) + 1
            self._dp_peer_failures[key] = count
            peer_stats[key] = {"ip": host, "ok": bool(result.get("ok")),
                               "rtt_ms": result.get("rtt_ms"), "failures": count,
                               "error": result.get("error")}
            successes += 1 if result.get("ok") else 0
        with self.lock:
            self.dataplane_stats["peers"] = peer_stats

        if successes:
            self._gnode_all_failures = 0
            self._gnode_stall_signature_failures = 0
            state = "ALIVE" if successes == len(peers) else "DEGRADED"
            best = next((v for v in peer_stats.values() if v.get("ok")), None)
            self._set_dataplane_summary(state, "%d/%d radio peers" % (successes, len(peers)), 0,
                                        probe={"ok": True, "rtt_ms": best.get("rtt_ms") if best else None})
            return {"ok": True, "users": users, "peers": peers, "state": state, "peer_stats": peer_stats}

        self._gnode_all_failures += 1
        threshold = max(1, int(cfg.get("failure_threshold", 3)))
        self._set_dataplane_summary("SUSPECT", "0/%d radio peers" % len(peers),
                                    self._gnode_all_failures,
                                    error="all associated radio peers failed health probe")
        if self._gnode_all_failures < threshold:
            return {"ok": False, "users": users, "peers": peers, "state": "SUSPECT", "peer_stats": peer_stats}

        # A loaded Python relay can occasionally delay the 6311 responder long
        # enough for the normal health probe to miss.  Confirm the outage first;
        # never mutate ARP merely because three lightweight UDP probes timed out.
        confirm_results = [self.confirm_probe(str(peer.get("ip")), self.spark_if) for peer in peers]
        confirm_ok = [item for item in confirm_results if item.get("ok")]
        if confirm_ok:
            self._gnode_all_failures = 0
            self._gnode_stall_signature_failures = 0
            for peer, item in zip(peers, confirm_results):
                if item.get("ok"):
                    self._dp_peer_failures[str(peer.get("node_id"))] = 0
            state = "ALIVE" if len(confirm_ok) == len(peers) else "DEGRADED"
            self._set_dataplane_summary(state, "%d/%d radio peers" % (len(confirm_ok), len(peers)), 0,
                                        probe=confirm_ok[0])
            self.event("dataplane_transient_probe_recovered", peers=peers,
                       confirm_results=confirm_results)
            return {"ok": True, "state": state, "recovered": "confirm_probe",
                    "confirm_results": confirm_results}

        # Only touch a Linux neighbor entry when the kernel itself says that
        # entry is FAILED or INCOMPLETE.  REACHABLE/STALE/DELAY/PROBE entries are
        # not refreshed just because the userspace probe was late.
        neighbor_states = {str(peer.get("node_id")): self.neighbor_health(str(peer.get("ip")), self.spark_if)
                           for peer in peers}
        refreshed = []
        for peer in peers:
            key = str(peer.get("node_id"))
            if neighbor_states[key].get("refreshable"):
                self.clear_neighbor(str(peer.get("ip")), self.spark_if)
                refreshed.append(key)
        if refreshed:
            retry_results = [self.confirm_probe(str(peer.get("ip")), self.spark_if) for peer in peers]
            retry_ok = [item for item in retry_results if item.get("ok")]
            if retry_ok:
                self._gnode_all_failures = 0
                self._gnode_stall_signature_failures = 0
                self._set_dataplane_summary("ALIVE" if len(retry_ok) == len(peers) else "DEGRADED",
                                            "%d/%d radio peers" % (len(retry_ok), len(peers)), 0,
                                            probe=retry_ok[0], recovery_action="NEIGHBOR_REFRESH")
                self.event("dataplane_neighbor_refresh_recovered", peers=peers,
                           refreshed=refreshed, neighbor_states=neighbor_states)
                return {"ok": True, "state": "ALIVE", "recovered": "neighbor_refresh",
                        "neighbor_states": neighbor_states}

        # Confirm the *same* vendor failure signature seen on G3.  Probe failure
        # alone is not sufficient to reboot: a peer daemon might simply be down.
        rssi = self.read_rssi()
        mcs = self.view_mcs_health()
        min_users = max(1, int(cfg.get("gnode_auto_reboot_min_users", 1)))
        signature = bool(user_num >= min_users and len(peers) >= min_users and
                         not rssi.get("ok") and not mcs.get("ok"))
        if signature:
            self._gnode_stall_signature_failures += 1
        else:
            self._gnode_stall_signature_failures = 0
        signature_required = max(1, int(cfg.get("gnode_stall_signature_consecutive", 2)))
        confirmed = bool(signature and self._gnode_stall_signature_failures >= signature_required)

        state = "DEAD" if confirmed else "SUSPECT"
        self._set_dataplane_summary(state, "0/%d radio peers" % len(peers),
                                    self._gnode_all_failures,
                                    error="associated users listed but user data path is unreachable")
        self.event("gnode_dataplane_dead", peers=peers, users=users, rssi=rssi, mcs=mcs,
                   signature=signature, signature_count=self._gnode_stall_signature_failures,
                   confirmed_global_stall=confirmed)
        if confirmed and bool(cfg.get("gnode_auto_reboot", True)):
            self.request_safe_reboot("GF61_GLOBAL_DATAPLANE_STALL",
                                     {"peers": peers, "users": users, "rssi": rssi, "mcs": mcs,
                                      "signature_count": self._gnode_stall_signature_failures})
        return {"ok": False, "state": state, "confirmed_global_stall": confirmed,
                "signature_count": self._gnode_stall_signature_failures}

    def tnode_dataplane_cycle(self) -> Dict[str, Any]:
        """Probe the currently selected G and use a conservative recovery ladder."""
        cfg = self.dataplane_cfg()
        candidate = next((c for c in ordered_candidates(self.cfg)
                          if str(c.get("g_id")) == str(self.active_g_id)), None)
        if not candidate:
            self._set_dataplane_summary("UNKNOWN", None, 0, error="no active G candidate")
            return {"ok": False, "error": "no active G candidate"}
        host = str(candidate.get("sparklink_ip"))
        result = self.probe_peer(host, self.spark_if)
        key = str(candidate.get("g_id"))
        count = 0 if result.get("ok") else self._dp_peer_failures.get(key, 0) + 1
        self._dp_peer_failures[key] = count
        if result.get("ok"):
            self._set_dataplane_summary("ALIVE", key, 0, probe=result)
            return {"ok": True, "candidate": candidate, "failures": 0, "probe": result}

        threshold = max(1, int(cfg.get("failure_threshold", 3)))
        self._set_dataplane_summary("SUSPECT", key, count, probe=result, error=result.get("error"))
        if count < threshold:
            return {"ok": False, "candidate": candidate, "failures": count, "probe": result,
                    "state": "SUSPECT"}

        # Before any recovery action, confirm the suspected outage with a
        # load-tolerant burst.  RSSI fast failover remains a separate <1 s path;
        # this watchdog is deliberately conservative to avoid false switching
        # while video traffic is busy.
        confirm = self.confirm_probe(host, self.spark_if)
        if confirm.get("ok"):
            self._dp_peer_failures[key] = 0
            self._set_dataplane_summary("ALIVE", key, 0, probe=confirm)
            self.event("tnode_transient_probe_recovered", g_id=key, confirm=confirm)
            return {"ok": True, "candidate": candidate, "failures": 0, "probe": confirm,
                    "recovered": "confirm_probe"}

        neighbor = self.neighbor_health(host, self.spark_if)
        if neighbor.get("refreshable"):
            self.clear_neighbor(host, self.spark_if)
            retry = self.confirm_probe(host, self.spark_if)
            if retry.get("ok"):
                self._dp_peer_failures[key] = 0
                self._set_dataplane_summary("ALIVE", key, 0, probe=retry,
                                            recovery_action="NEIGHBOR_REFRESH")
                self.event("tnode_neighbor_refresh_recovered", g_id=key, neighbor=neighbor)
                return {"ok": True, "candidate": candidate, "failures": 0, "probe": retry,
                        "recovered": "neighbor_refresh"}

        candidates = ordered_candidates(self.cfg)
        alternative = self.select_failover_candidate(self.active_g_id)
        cooldown = max(2.0, float(cfg.get("tnode_recovery_cooldown_sec", 8.0)))
        if monotonic() - self._last_dp_recovery_attempt < cooldown:
            self._set_dataplane_summary("DEAD", key, count, error="data-plane probe failed; recovery cooldown")
            return {"ok": False, "state": "DEAD", "cooldown": True}
        self._last_dp_recovery_attempt = monotonic()

        if alternative and bool(cfg.get("tnode_auto_failover", True)):
            switched = self.fast_switch(alternative, reason="data_plane_unreachable")
            if switched.get("ok"):
                self._dp_peer_failures[key] = 0
                self._set_dataplane_summary("RECOVERING", str(alternative.get("g_id")), 0,
                                            recovery_action="FAST_FAILOVER")
                return {"ok": True, "state": "RECOVERING", "recovered": "fast_failover",
                        "switch": switched}

        # Single-candidate endpoints (T2/Tr) cannot fail over.  One direct rejoin
        # is safe and does not scan; if the G itself is rebooting/stalled, leave
        # the link marked DEAD and let the next cooldown interval retry.  Never
        # reload kernel modules here.
        if bool(cfg.get("tnode_rejoin_same_g", True)):
            rejoin = self.direct_join(candidate,
                                      float(self.fast_cfg().get("fast_join_verify_timeout_sec", 0.65)),
                                      float(self.fast_cfg().get("fast_join_command_timeout_sec", 0.6)))
            if rejoin.get("ok"):
                self._dp_peer_failures[key] = 0
                self._set_dataplane_summary("RECOVERING", key, 0,
                                            recovery_action="DIRECT_REJOIN")
                self.event("tnode_dataplane_rejoin_recovered", g_id=key, result=rejoin)
                return {"ok": True, "state": "RECOVERING", "recovered": "direct_rejoin"}

        self._set_dataplane_summary("DEAD", key, count,
                                    error="current G is associated but data plane is unreachable")
        self.event("tnode_dataplane_dead", g_id=key, failures=count)
        return {"ok": False, "state": "DEAD", "failures": count}

    def dataplane_watchdog_loop(self) -> None:
        cfg = self.dataplane_cfg()
        if not cfg.get("enabled", True):
            return
        # All boards can boot together; startup scan/join is intentionally slow.
        # Do not interpret peers that are still booting as a data-plane fault.
        grace = max(0.0, float(cfg.get("boot_grace_sec", 45.0)))
        remaining = grace - max(0.0, monotonic() - self.started_monotonic)
        if remaining > 0 and self.stop_event.wait(remaining):
            return
        interval = max(0.5, float(cfg.get("probe_interval_sec", 1.0)))
        role = str(self.cfg.get("role", ""))
        while not self.stop_event.is_set():
            started = monotonic()
            try:
                if self.radio_ready() and not self._auto_reboot_requested:
                    if role == "gnode":
                        self.gnode_dataplane_cycle()
                    elif role == "tnode" and self.cfg.get("selection_enabled", True) and self.active_g_id:
                        self.tnode_dataplane_cycle()
            except Exception as exc:
                self.event("dataplane_watchdog_error", error=str(exc))
            elapsed = monotonic() - started
            self.stop_event.wait(max(0.1, interval - elapsed))

    # ---------- wired ----------
    def wired_policy_cfg(self) -> Dict[str, Any]:
        value = self.global_cfg.get("wired_network", {})
        return dict(value) if isinstance(value, dict) else {}

    def nm_device_snapshot(self, dev: str) -> Dict[str, Any]:
        """Best-effort NetworkManager state without making configuration changes."""
        result = run(["nmcli", "-t", "-f", "GENERAL.STATE,GENERAL.CONNECTION",
                      "device", "show", dev], timeout=0.7)
        state: Dict[str, Any] = {
            "available": bool(result.get("ok")),
            "state": "unknown",
            "connection": None,
            "raw": result.get("stdout", ""),
        }
        if not result.get("ok"):
            return state
        for line in str(result.get("stdout", "")).splitlines():
            if line.startswith("GENERAL.STATE:"):
                text = line.split(":", 1)[1].strip().lower()
                state["state_raw"] = text
                if text.startswith("100") or "connected" in text:
                    state["state"] = "connected"
                elif text.startswith("70") or "connecting" in text:
                    state["state"] = "connecting"
                elif text.startswith("20") or "unavailable" in text:
                    state["state"] = "unavailable"
                elif text.startswith("10") or "unmanaged" in text:
                    state["state"] = "unmanaged"
                elif text.startswith("30") or "disconnected" in text:
                    state["state"] = "disconnected"
            elif line.startswith("GENERAL.CONNECTION:"):
                value = line.split(":", 1)[1].strip()
                state["connection"] = None if value in ("", "--") else value
        return state

    def _set_nm_managed(self, dev: str, managed: bool) -> Dict[str, Any]:
        result = run(["nmcli", "device", "set", dev, "managed",
                      "yes" if managed else "no"], timeout=1.0)
        if result.get("ok"):
            self._wired_nm_forced_unmanaged = not managed
        return result

    def wired_snapshot(self) -> Dict[str, Any]:
        wired = self.cfg.get("wired", {})
        if not isinstance(wired, dict) or not wired.get("enabled"):
            return {"enabled": False}
        dev = str(wired.get("interface", "eth0"))
        addresses = interface_ipv4(dev)
        return {
            "enabled": True,
            "interface": dev,
            "local_cidr": wired.get("local_cidr"),
            "peer_ip": wired.get("peer_ip"),
            "carrier": carrier(dev),
            "addresses": addresses,
            "management_addresses": non_mesh_ipv4(addresses, str(wired.get("local_cidr", ""))),
            "mode": self._wired_mode,
            "last_action": self._wired_last_action,
            "networkmanager": dict(self._wired_nm_state),
        }

    def ensure_wired(self) -> Dict[str, Any]:
        wired = self.cfg.get("wired", {})
        if not isinstance(wired, dict) or not wired.get("enabled"):
            return {"ok": True, "enabled": False}
        dev = str(wired.get("interface", "eth0"))
        cidr = str(wired.get("local_cidr", ""))
        if not cidr:
            return {"ok": False, "error": "wired.local_cidr missing"}

        policy = self.wired_policy_cfg()
        probe_sec = max(1.0, float(policy.get("management_probe_sec", 15.0)))
        current_carrier = carrier(dev)
        current = interface_ipv4(dev)
        nm = self.nm_device_snapshot(dev)
        self._wired_nm_state = nm
        now_mono = monotonic()

        # Start a new DHCP/management probe only on daemon startup or a new
        # carrier-up event.  If this daemon itself previously classified the
        # cable as P2P and set NetworkManager runtime-unmanaged, keep that mode
        # across brief carrier flaps so the internal backbone recovers quickly.
        if current_carrier is True and self._wired_last_carrier is not True:
            if not self._wired_nm_forced_unmanaged:
                self._wired_probe_until = now_mono + probe_sec
                self._wired_mode = "PROBING_MANAGEMENT"
                self.event("wired_carrier_up", interface=dev, probe_sec=probe_sec)
        elif current_carrier is False:
            self._wired_mode = "WAIT_CARRIER"
        self._wired_last_carrier = current_carrier

        probe_remaining = 0.0
        if self._wired_probe_until is not None:
            probe_remaining = max(0.0, self._wired_probe_until - now_mono)

        action = wired_action(current_carrier, current, cidr,
                              str(nm.get("state", "unknown")), probe_remaining)
        self._wired_last_action = action

        # Critical safety rule: never write eth0 while there is no physical
        # carrier.  This is the exact condition that existed in the captured G3
        # failure snapshot and prevents creation of an NM "assumed" external
        # connection from our 172.20.x address.
        if action == "wait_carrier":
            return {"ok": True, "enabled": True, "waiting": "carrier",
                    "carrier": current_carrier, "addresses": current}

        if action == "wait_management":
            self._wired_mode = "PROBING_MANAGEMENT"
            return {"ok": True, "enabled": True, "waiting": "management_dhcp",
                    "probe_remaining_sec": round(probe_remaining, 3),
                    "carrier": current_carrier, "addresses": current, "nm": nm}

        if action == "existing":
            if non_mesh_ipv4(current, cidr):
                self._wired_mode = "DUAL_MANAGEMENT_MESH"
            elif self._wired_nm_forced_unmanaged:
                self._wired_mode = "P2P_MESH"
            else:
                self._wired_mode = "MESH_ADDRESS_PRESENT"
        elif action == "add_secondary":
            # Management/DHCP is already alive.  Append the Mesh address only;
            # never flush/replace an existing address, default route or NM profile.
            add = run(["ip", "addr", "add", cidr, "dev", dev], timeout=0.8)
            if not add.get("ok") and "File exists" not in str(add.get("stderr", "")):
                return {"ok": False, "error": add.get("stderr"), "action": action}
            self._wired_mode = "DUAL_MANAGEMENT_MESH"
            self.event("wired_mesh_address_added", interface=dev, cidr=cidr,
                       mode=self._wired_mode, preserved=non_mesh_ipv4(current, cidr))
        elif action == "add_p2p":
            # No management IPv4 appeared during the full probe window.  Before
            # creating an external static address, detach NetworkManager at
            # runtime so it cannot assume/overwrite this P2P configuration.
            if bool(policy.get("networkmanager_safe", True)) and nm.get("available"):
                unmanaged = self._set_nm_managed(dev, False)
                if not unmanaged.get("ok"):
                    return {"ok": False, "error": "failed to set NetworkManager unmanaged",
                            "detail": unmanaged}
                self.stop_event.wait(0.2)
            add = run(["ip", "addr", "add", cidr, "dev", dev], timeout=0.8)
            if not add.get("ok") and "File exists" not in str(add.get("stderr", "")):
                return {"ok": False, "error": add.get("stderr"), "action": action}
            self._wired_mode = "P2P_MESH"
            self.event("wired_p2p_mode", interface=dev, cidr=cidr,
                       probe_sec=probe_sec, nm_unmanaged=self._wired_nm_forced_unmanaged)

        # Overlay forwarding does not depend on kernel forwarding, but keep the
        # diagnostic routed-IP behavior from the four-board POC.  These sysctls
        # do not alter DHCP addresses or routes.
        run(["sysctl", "-w", "net.ipv4.ip_forward=1"], timeout=0.5)
        run(["sysctl", "-w", "net.ipv4.conf.all.rp_filter=0"], timeout=0.5)
        run(["sysctl", "-w", "net.ipv4.conf.default.rp_filter=0"], timeout=0.5)
        run(["sysctl", "-w", "net.ipv4.conf.%s.rp_filter=0" % dev], timeout=0.5)
        return {"ok": True, "enabled": True, "carrier": current_carrier,
                "addresses": interface_ipv4(dev), "mode": self._wired_mode,
                "action": action, "nm": self.nm_device_snapshot(dev)}

    def wired_loop(self) -> None:
        interval = max(0.5, float(self.wired_policy_cfg().get("poll_interval_sec", 1.0)))
        while not self.stop_event.is_set():
            try:
                result = self.ensure_wired()
                if not result.get("ok"):
                    self.event("wired_error", result=result)
            except Exception as exc:
                self.event("wired_exception", error=str(exc))
            self.stop_event.wait(interval)

    # ---------- radio ----------
    def vendor_integrity(self) -> Dict[str, Any]:
        """Verify known-good /data files before touching GF61 kernel modules."""
        cfg = self.global_cfg.get("vendor_integrity", {})
        manifest_path = str(cfg.get("manifest", "/opt/slb-mesh/vendor/vendor_manifest.json"))
        result: Dict[str, Any] = {"ok": False, "manifest": manifest_path, "timestamp": now(), "files": {}}
        try:
            manifest = load_json(manifest_path)
        except Exception as exc:
            result["reason"] = "manifest_unreadable"; result["error"] = str(exc); self._vendor_integrity_cache = result; return result
        failures=[]
        for name, spec in manifest.get("files", {}).items():
            path=str(spec.get("path") or ("/data/"+name)); expected_hash=str(spec.get("sha256", "")).lower(); expected_size=int(spec.get("size", -1))
            entry={"path":path,"expected_sha256":expected_hash,"expected_size":expected_size,"exists":os.path.isfile(path)}
            if not entry["exists"]:
                entry["ok"]=False; entry["reason"]="missing"; failures.append(name+":missing")
            else:
                try:
                    size=os.path.getsize(path); entry["size"]=size; h=hashlib.sha256()
                    with open(path,"rb") as handle:
                        for chunk in iter(lambda:handle.read(1024*1024),b""): h.update(chunk)
                    actual=h.hexdigest(); entry["sha256"]=actual; entry["ok"]=(size==expected_size and actual==expected_hash)
                    if not entry["ok"]: entry["reason"]="size_or_hash_mismatch"; failures.append(name+":mismatch")
                except Exception as exc:
                    entry["ok"]=False; entry["reason"]="read_error"; entry["error"]=str(exc); failures.append(name+":read_error")
            result["files"][name]=entry
        result["ok"]=not failures; result["failures"]=failures; result["reason"]="ready" if result["ok"] else "vendor_data_corrupt"; self._vendor_integrity_cache=result; return result

    def radio_loader_script(self) -> str:
        loaders=self.global_cfg.get("radio_loaders", {}); role=str(self.cfg.get("role", ""))
        if role=="tnode": return str(loaders.get("tnode", "/data/load_gt.sh"))
        if role=="gnode": return str(loaders.get("gnode", "/data/load_gt_gext.sh"))
        return ""

    def private_ioctl_snapshot(self) -> Dict[str, Any]:
        """Return GF61 WEXT private-ioctl capabilities.

        A critical hardware observation from G3 is that vap0 can exist and
        already carry its configured IP while ``iwpriv vap0`` still reports
        ``no private ioctls``.  Such an interface is *not* usable.  Readiness
        therefore requires the real cfg/alg control plane, not merely an IP.
        """
        if not interface_exists(self.spark_if):
            return {"available": False, "cfg": False, "alg": False, "raw": "interface missing"}
        result = run(["iwpriv", self.spark_if], timeout=0.6)
        raw = (str(result.get("stdout", "")) + "\n" + str(result.get("stderr", ""))).strip()
        caps = set()
        for line in raw.splitlines():
            text = line.strip()
            if not text or "(" not in text:
                continue
            name = text.split(None, 1)[0].strip().lower()
            if name in ("cfg", "alg", "cali"):
                caps.add(name)
        return {
            "available": "cfg" in caps and "alg" in caps,
            "cfg": "cfg" in caps,
            "alg": "alg" in caps,
            "cali": "cali" in caps,
            "command_ok": bool(result.get("ok")),
            "raw": raw,
        }

    def radio_health(self) -> Dict[str, Any]:
        expected_ip = str(self.cfg.get("sparklink_ip", ""))
        expected_mac = normalize_mac(self.cfg.get("sparklink_mac"))
        result: Dict[str, Any] = {
            "ready": False,
            "interface": self.spark_if,
            "exists": interface_exists(self.spark_if),
            "expected_ip": expected_ip,
            "expected_mac": expected_mac,
            "timestamp": now(),
            "failures": [],
        }
        if not result["exists"]:
            result["failures"].append("interface_missing")
            result["reason"] = "interface_missing"
            self._radio_health_cache = result
            return result

        addresses = interface_ipv4(self.spark_if)
        actual_mac = normalize_mac(interface_mac(self.spark_if))
        result["addresses"] = addresses
        result["actual_mac"] = actual_mac
        result["ip_ok"] = any(value.split("/")[0] == expected_ip for value in addresses)
        result["mac_ok"] = bool(expected_mac and actual_mac == expected_mac)
        if not result["ip_ok"]:
            result["failures"].append("expected_ip_missing")
        if not result["mac_ok"]:
            result["failures"].append("expected_mac_mismatch")

        private = self.private_ioctl_snapshot()
        result["private_ioctl"] = {k: v for k, v in private.items() if k != "raw"}
        result["private_ioctl_raw"] = private.get("raw", "")
        result["private_ioctl_ok"] = bool(private.get("available"))
        if not result["private_ioctl_ok"]:
            result["failures"].append("private_ioctl_unavailable")

        iw = run(["iwconfig", self.spark_if], timeout=0.45)
        parsed = parse_iwconfig(iw.get("stdout", ""))
        result["iwconfig"] = parsed
        if str(self.cfg.get("role", "")) == "gnode":
            expected_ssid = str(self.cfg.get("ssid", ""))
            result["expected_ssid"] = expected_ssid or None
            if expected_ssid:
                result["ssid_ok"] = parsed.get("essid") == expected_ssid
                if not result["ssid_ok"]:
                    result["failures"].append("expected_ssid_mismatch")

        result["ready"] = not result["failures"]
        result["reason"] = "ready" if result["ready"] else ",".join(result["failures"])
        self._radio_health_cache = result
        return result

    def radio_snapshot(self, quick: bool = False) -> Dict[str, Any]:
        if quick:
            cached = dict(self._radio_health_cache)
            cached.setdefault("interface", self.spark_if)
            cached.setdefault("expected_ip", self.cfg.get("sparklink_ip"))
            cached.setdefault("expected_mac", self.cfg.get("sparklink_mac"))
            cached["exists"] = interface_exists(self.spark_if)
            cached["addresses"] = interface_ipv4(self.spark_if) if cached["exists"] else []
            return cached
        return self.radio_health()

    def radio_ready(self) -> bool:
        return bool(self.radio_health().get("ready"))

    def uspd_running(self) -> bool:
        return bool(run(["pgrep", "-x", "uspd"], timeout=0.3).get("ok"))

    def ensure_uspd(self) -> bool:
        """Ensure the vendor userspace control daemon exists without touching KOs.

        systemd stops all processes in the service cgroup, so a manual service
        restart can leave a perfectly healthy vap0/private-ioctl stack while
        ``uspd`` is gone.  Re-running load_gt.sh in that state is unnecessary
        and riskier than restarting only this userspace daemon.
        """
        if self.uspd_running():
            return True
        uspd = "/data/uspd"
        if not os.path.isfile(uspd):
            self.event("uspd_missing", path=uspd)
            return False
        command = [
            "bash", "-lc",
            "if ! pgrep -x uspd >/dev/null 2>&1; then "
            "nohup ./uspd >>/var/log/slb-mesh/uspd.log 2>&1 </dev/null & fi"
        ]
        launch = run_logged(command, "/var/log/slb-mesh/uspd-launch.log",
                            timeout=2.0, cwd="/data")
        deadline = monotonic() + 2.0
        while monotonic() < deadline and not self.stop_event.is_set():
            if self.uspd_running():
                self.event("uspd_started", command=launch)
                return True
            time.sleep(0.05)
        self.event("uspd_start_failed", command=launch)
        return False

    def start_radio(self) -> Dict[str, Any]:
        health = self.radio_health()
        if health.get("ready"):
            return {"ok": True, "already_ready": True, "health": health}
        if self._radio_start_attempted or self._radio_fault_latched:
            return {"ok": False, "error": "radio startup fault latched; manual service restart/reboot required", "health": health}

        integrity=self.vendor_integrity()
        if not integrity.get("ok"):
            self._radio_start_attempted=True; self._radio_fault_latched=True; self.link_state="VENDOR_DATA_CORRUPT"
            self.last_error="vendor data integrity failed: "+str(integrity.get("failures")); self.event("vendor_data_corrupt", integrity=integrity)
            return {"ok":False,"error":"vendor data integrity failed","integrity":integrity,"health":health}

        profile = str(self.cfg.get("profile", ""))
        script = self.radio_loader_script()
        transport = str(self.global_cfg.get("radio_transport", "usb"))
        if not profile or not os.path.isfile(script):
            self._radio_start_attempted=True; self._radio_fault_latched=True
            return {"ok": False, "error": "radio profile/load script invalid", "script": script, "health": health}

        # First boot is the only time the vendor KOs and USB control plane race
        # systemd.  Give the kernel/USB stack a bounded grace period.  This has
        # no effect on sub-second failover because failover occurs after radio
        # initialization and never invokes this startup path.
        if self._radio_first_start_attempt:
            self._radio_first_start_attempt = False
            grace = max(0.0, float(self.global_cfg.get("radio_boot_grace_sec", 6.0)))
            remaining = grace - max(0.0, monotonic() - self.started_monotonic)
            if remaining > 0:
                self.link_state = "RADIO_BOOT_GRACE"
                self.stop_event.wait(remaining)
                if self.stop_event.is_set():
                    return {"ok": False, "error": "stopped during radio boot grace"}

        self.link_state = "RADIO_STARTING"
        self._radio_start_attempted = True
        # Do NOT capture vendor-loader stdout/stderr with PIPE here.  The original
        # load_gt.sh backgrounds uspd; that child inherits the capture pipe and
        # keeps it open, which made subprocess.run() hit the 30 s timeout even
        # though vap0 was already strictly healthy.  T2 exposed the exact
        # signature: 6 s boot grace + 30 s launcher timeout, followed by
        # "vendor radio start failed: ready" and an empty scan cache.
        launcher_log = "/var/log/slb-mesh/vendor-radio-start.log"
        result = run_logged(["bash", script, profile, transport], launcher_log,
                            timeout=30.0, cwd="/data")
        self.radio_started_at = now()
        if not result.get("ok"):
            # A vendor launcher may still return/timeout oddly after the hardware
            # has reached a valid state.  Strict hardware health is authoritative:
            # correct vap0/IP/MAC/private cfg+alg (and SSID for G nodes) means the
            # radio is usable, so do not latch a false RADIO_ERROR.
            post = self.radio_health()
            if post.get("ready"):
                self.event("radio_launcher_warning_but_ready", profile=profile,
                           command=result, health=post, launcher_log=launcher_log)
                return {"ok": True, "command": result, "health": post,
                        "launcher_warning": True, "launcher_log": launcher_log}
            self._radio_fault_latched = True
            self.event("radio_vendor_start_failed", profile=profile, command=result, health=post,
                       launcher_log=launcher_log)
            return {"ok": False, "error": "vendor radio start failed", "command": result,
                    "health": post, "launcher_log": launcher_log}

        deadline = monotonic() + float(self.global_cfg.get("radio_ready_timeout_sec", 8.0))
        last_health: Dict[str, Any] = {}
        while monotonic() < deadline and not self.stop_event.is_set():
            last_health = self.radio_health()
            if last_health.get("ready"):
                self.event("radio_started", profile=profile, elapsed_ms=result.get("elapsed_ms"), health=last_health)
                return {"ok": True, "command": result, "health": last_health}
            time.sleep(0.1)
        self._radio_fault_latched = True
        self.event("radio_health_timeout", profile=profile, health=last_health)
        return {"ok": False, "error": "vap0 strict health check failed", "command": result, "health": last_health}

    def ensure_radio(self) -> bool:
        if self.radio_ready():
            if self.ensure_uspd():
                return True
            with self.lock:
                self.link_state = "RADIO_ERROR"
                self.last_error = "radio hardware ready but uspd is not running"
            self.event("radio_uspd_missing_after_ready")
            return False
        result = self.start_radio()
        if not result.get("ok"):
            with self.lock:
                self.link_state = "RADIO_ERROR"
                health = result.get("health") or self._radio_health_cache
                self.last_error = "%s: %s" % (str(result.get("error")), str(health.get("reason")))
            self.event("radio_start_failed", result=result)
            return False
        if not self.ensure_uspd():
            with self.lock:
                self.link_state = "RADIO_ERROR"
                self.last_error = "radio started but uspd is not running"
            self.event("radio_uspd_missing_after_start", result=result)
            return False
        return True

    def iw_peer(self) -> Dict[str, Any]:
        result = run(["iwconfig", self.spark_if], timeout=0.25)
        parsed = parse_iwconfig(result.get("stdout", ""))
        parsed["command_ok"] = result.get("ok")
        return parsed

    def view_users(self) -> Dict[str, Any]:
        result = run(["iwpriv", self.spark_if, "cfg", "view_users"], timeout=0.3)
        parsed = parse_view_users(result.get("stdout", ""))
        parsed["command_ok"] = result.get("ok")
        return parsed

    def read_rssi(self) -> Dict[str, Any]:
        result = run(["iwpriv", self.spark_if, "cfg", "get_rssi"], timeout=0.25)
        parsed = parse_get_rssi((result.get("stdout", "") + "\n" + result.get("stderr", "")).strip())
        parsed["command_ok"] = result.get("ok")
        parsed["elapsed_ms"] = result.get("elapsed_ms")
        return parsed

    def current_candidate(self, bssid: Optional[str]) -> Optional[Dict[str, Any]]:
        if not bssid:
            return None
        return candidate_map(self.cfg).get(str(bssid).lower())

    def _candidate_evidence(self, candidate: Dict[str, Any], peer: Dict[str, Any],
                            users: Dict[str, Any]) -> Dict[str, Any]:
        """Evaluate GF61 association using vendor control-plane evidence.

        On the real GF61 firmware ``iwconfig`` may temporarily report
        ``Access Point: Not-Associated`` even after ``join_bssid`` was accepted.
        The vendor's reliable evidence is ``view_users``.  Because that command
        masks middle MAC octets (for example ``88:xx:xx:xx:33:00``), the target
        candidate is identified by any of: exact iwconfig BSSID, candidate SSID,
        or a masked-MAC match.  A positive ``view_users user_num`` is required.
        """
        expected_bssid = normalize_mac(candidate.get("bssid"))
        expected_ssid = str(candidate.get("ssid", ""))
        peer_bssid = normalize_mac(peer.get("bssid"))
        users_present = bool(users.get("command_ok") and int(users.get("user_num", 0)) > 0)
        exact_bssid = bool(expected_bssid and peer_bssid == expected_bssid)
        ssid_match = bool(expected_ssid and str(peer.get("essid") or "") == expected_ssid)
        user_rows = [row for row in users.get("users", []) if row.get("mac")]
        masked_match = bool(expected_bssid and any(
            masked_mac_matches(row.get("mac"), expected_bssid) for row in user_rows
        ))
        # If vendor user rows are available, they are stronger than iwconfig/ESSID
        # and prevent an early ESSID update from being mistaken for completed join.
        if user_rows:
            matched = bool(users_present and masked_match)
        else:
            matched = bool(users_present and (exact_bssid or ssid_match))
        return {
            "matched": matched,
            "users_present": users_present,
            "exact_bssid": exact_bssid,
            "ssid_match": ssid_match,
            "masked_mac_match": masked_match,
            "user_rows_present": bool(user_rows),
            "expected_bssid": expected_bssid,
            "expected_ssid": expected_ssid,
        }

    def update_association(self) -> Dict[str, Any]:
        peer = self.iw_peer()
        users = self.view_users()
        candidate = None
        evidence = None
        for item in ordered_candidates(self.cfg):
            ev = self._candidate_evidence(item, peer, users)
            if ev.get("matched"):
                candidate = item
                evidence = ev
                break
        with self.lock:
            if candidate:
                self.active_g_id = str(candidate.get("g_id"))
                self.active_bssid = normalize_mac(candidate.get("bssid"))
                self.link_state = "CONNECTED"
            elif not bool(users.get("command_ok") and int(users.get("user_num", 0)) > 0):
                self.active_g_id = None
                self.active_bssid = None
        return {"peer": peer, "users": users, "candidate": candidate, "evidence": evidence}

    def scan_candidates(self) -> Dict[str, Any]:
        scan_cfg = self.global_cfg.get("scan", {})
        bands = str(scan_cfg.get("bands", "5.2G 5.4G 5.8G"))
        wait_sec = float(scan_cfg.get("wait_sec", 15.0))
        self.link_state = "SCANNING"
        trigger = run(["iwpriv", self.spark_if, "cfg", "scan %s" % bands], timeout=1.0)
        if not trigger.get("ok"):
            return {"ok": False, "error": trigger.get("stderr") or trigger.get("stdout")}
        self.stop_event.wait(wait_sec)
        show = run(["iwpriv", self.spark_if, "cfg", "show_bss"], timeout=1.5)
        rows = parse_scan_output(show.get("stdout", ""))
        by_ssid = {str(c.get("ssid")): c for c in ordered_candidates(self.cfg)}
        enriched: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            candidate = by_ssid.get(str(row.get("ssid")))
            if candidate:
                item.update({
                    "g_id": candidate.get("g_id"),
                    "bssid": candidate.get("bssid"),
                    "sparklink_ip": candidate.get("sparklink_ip"),
                    "priority": candidate.get("priority"),
                })
                enriched.append(item)
        self.scan_cache = {"timestamp": now(), "results": enriched}
        self.event("scan_complete", results=enriched)
        return {"ok": show.get("ok"), "results": enriched, "raw": show.get("stdout", "")}

    def _verify_candidate(self, candidate: Dict[str, Any], timeout_sec: float) -> Dict[str, Any]:
        deadline = monotonic() + max(0.05, timeout_sec)
        last: Dict[str, Any] = {}
        while monotonic() < deadline and not self.stop_event.is_set():
            peer = self.iw_peer()
            users = self.view_users()
            evidence = self._candidate_evidence(candidate, peer, users)
            last = {"peer": peer, "users": users, "evidence": evidence}
            if evidence.get("matched"):
                return {"ok": True, **last}
            time.sleep(0.025)
        return {"ok": False, **last}

    def direct_join(self, candidate: Dict[str, Any], verify_timeout_sec: float,
                    command_timeout_sec: float = 0.6) -> Dict[str, Any]:
        # All join/rejoin operations share one lock.  The RSSI state machine and
        # the slower data-plane watchdog may independently request recovery; the
        # GF61 private ioctl path must never receive two join commands at once.
        with self._radio_action_lock:
            bssid = normalize_mac(candidate.get("bssid"))
            if not bssid:
                return {"ok": False, "error": "candidate BSSID invalid"}
            started = monotonic()
            command = run(["iwpriv", self.spark_if, "cfg", "join_bssid %s" % bssid],
                          timeout=max(0.1, command_timeout_sec))
            verification = self._verify_candidate(candidate, verify_timeout_sec)
            joined = bool(verification.get("ok"))
            elapsed_ms = (monotonic() - started) * 1000.0
            if joined:
                with self.lock:
                    self.active_g_id = str(candidate.get("g_id"))
                    self.active_bssid = bssid
                    self.link_state = "CONNECTED"
                    self.last_error = None
            return {
                "ok": joined,
                "command_ok": command.get("ok"),
                "joined": joined,
                "g_id": candidate.get("g_id"),
                "bssid": bssid,
                "elapsed_ms": round(elapsed_ms, 3),
                "command": command,
                "verification": verification,
            }

    def startup_join(self) -> bool:
        candidates = ordered_candidates(self.cfg)
        if not candidates:
            return True
        existing = self.update_association()
        if existing.get("candidate"):
            with self.lock:
                self.link_state = "CONNECTED"
            return True
        fast = self.fast_cfg()
        startup_verify = float(fast.get("startup_join_verify_timeout_sec",
                                        fast.get("startup_direct_join_timeout_sec", 3.0)))
        startup_command = float(fast.get("startup_join_command_timeout_sec", 10.0))

        # Real GF61 behavior measured on T2: even a single-candidate T node must
        # scan once before its first join.  This both follows the vendor workflow
        # and primes the BSS cache.  Runtime failover never performs this scan.
        visible_ids = set()
        if bool(fast.get("prime_candidate_scan_on_boot", True)):
            scan = self.scan_candidates()
            if scan.get("ok"):
                visible_ids = {str(r.get("g_id")) for r in scan.get("results", [])}
                self.event("candidate_cache_primed", visible_g_ids=sorted(visible_ids))

        # Policy priority still wins over RSSI.  If a candidate was not seen in
        # the prime scan we try it only after the seen candidates; this allows
        # boot to proceed when one G powers up slightly late.
        ordered = [c for c in candidates if not visible_ids or str(c.get("g_id")) in visible_ids]
        ordered += [c for c in candidates if c not in ordered]
        for candidate in ordered:
            if self.stop_event.is_set():
                return False
            self.link_state = "STARTUP_JOIN"
            result = self.direct_join(candidate, startup_verify, startup_command)
            self.event("startup_direct_join", result=result)
            if result.get("ok"):
                return True

        # Slow fallback after all direct joins fail.  This full scan is outside
        # the sub-second degradation-switch critical path.
        scan = self.scan_candidates()
        if scan.get("ok"):
            visible = {str(r.get("g_id")): r for r in scan.get("results", [])}
            for candidate in candidates:
                if str(candidate.get("g_id")) not in visible:
                    continue
                result = self.direct_join(candidate, startup_verify, startup_command)
                self.event("startup_scan_join", result=result)
                if result.get("ok"):
                    return True
        return False

    def select_failover_candidate(self, current_g: Optional[str]) -> Optional[Dict[str, Any]]:
        candidates = ordered_candidates(self.cfg)
        if not candidates:
            return None
        # Preferred behavior: move down the ordered list when the preferred link
        # degrades; if already on the last candidate and it fails, try any other
        # configured candidate as an emergency recovery path.
        ids = [str(c.get("g_id")) for c in candidates]
        if current_g in ids:
            index = ids.index(str(current_g))
            if index + 1 < len(candidates):
                return candidates[index + 1]
        for candidate in candidates:
            if str(candidate.get("g_id")) != str(current_g):
                return candidate
        return None

    def fast_switch(self, candidate: Dict[str, Any], reason: str,
                    trigger_time: Optional[float] = None) -> Dict[str, Any]:
        # Serialize the complete switch transaction, not only the final join
        # ioctl.  This prevents the RSSI trigger and data-plane watchdog from
        # issuing back-to-back contradictory switches.
        with self._radio_action_lock:
            fast = self.fast_cfg()
            verify = float(fast.get("fast_join_verify_timeout_sec", 0.65))
            previous_g = self.active_g_id
            previous_bssid = self.active_bssid
            started = monotonic()
            with self.lock:
                self.link_state = "FAST_SWITCHING"
            result = self.direct_join(
                candidate, verify, float(fast.get("fast_join_command_timeout_sec", 0.6))
            )
            duration_ms = (monotonic() - started) * 1000.0
            total_trigger_ms = None
            if trigger_time is not None:
                total_trigger_ms = (monotonic() - trigger_time) * 1000.0
            event = {
                "timestamp": now(),
                "reason": reason,
                "from_g": previous_g,
                "from_bssid": previous_bssid,
                "to_g": candidate.get("g_id"),
                "to_bssid": candidate.get("bssid"),
                "join_duration_ms": round(duration_ms, 3),
                "trigger_to_connected_ms": round(total_trigger_ms, 3) if total_trigger_ms is not None else None,
                "success": bool(result.get("ok")),
            }
            with self.lock:
                self.last_switch = event
                self.switch_history.append(event)
                self.switch_history = self.switch_history[-50:]
                if not result.get("ok"):
                    self.link_state = "DEGRADED"
                    self.last_error = "fast switch to %s failed" % candidate.get("g_id")
            self.event("fast_switch", **event)
            return {"ok": bool(result.get("ok")), "switch": event, "join": result}

    def slow_recover(self) -> bool:
        if self.stop_event.is_set():
            return False
        scan = self.scan_candidates()
        if not scan.get("ok"):
            return False
        visible = {str(r.get("g_id")): r for r in scan.get("results", [])}
        for candidate in ordered_candidates(self.cfg):
            if str(candidate.get("g_id")) not in visible:
                continue
            result = self.direct_join(candidate, 3.0, 10.0)
            if result.get("ok"):
                self.event("slow_recovery_success", g_id=candidate.get("g_id"))
                return True
        return False

    def force_switch(self, g_id: str) -> Dict[str, Any]:
        for candidate in ordered_candidates(self.cfg):
            if str(candidate.get("g_id")) == str(g_id):
                return self.fast_switch(candidate, reason="manual_force_switch")
        return {"ok": False, "error": "G is not a configured candidate: %s" % g_id}

    def probe_preferred_failback(self) -> Dict[str, Any]:
        """Optional direct-BSSID failback probe.

        The current GF61 interface cannot measure a non-associated G without a
        disruptive scan. Therefore this function probes the preferred BSSID
        directly, then immediately rolls back if it fails. It is implemented so
        the feature exists, but topology.json keeps it disabled for the demo
        until measured on hardware.
        """
        candidates = ordered_candidates(self.cfg)
        if len(candidates) < 2 or self.active_g_id == candidates[0].get("g_id"):
            return {"ok": True, "skipped": True}
        old = next((c for c in candidates if c.get("g_id") == self.active_g_id), None)
        preferred = candidates[0]
        result = self.fast_switch(preferred, reason="automatic_failback_probe")
        if result.get("ok"):
            return result
        if old:
            rollback = self.fast_switch(old, reason="failback_probe_rollback")
            result["rollback"] = rollback
        return result

    def link_loop(self) -> None:
        role = str(self.cfg.get("role", ""))
        if not self.ensure_radio():
            # Stable-base policy: one vendor startup attempt per daemon process.
            # Never layer repeated module starts on top of a failed initialization.
            return
        if self.stop_event.is_set():
            return
        if role == "gnode":
            with self.lock:
                self.active_g_id = self.node_id
                self.active_bssid = normalize_mac(self.cfg.get("sparklink_mac"))
                self.link_state = "G_READY"
            while not self.stop_event.wait(0.5):
                if not self.radio_ready():
                    with self.lock:
                        self.link_state = "RADIO_ERROR"
                        self.last_error = "radio health lost after successful startup; automatic driver reload disabled"
                    self.event("radio_health_lost", health=self.radio_health())
                    return
            return
        if role != "tnode":
            return
        if not self.cfg.get("selection_enabled", True) or not ordered_candidates(self.cfg):
            with self.lock:
                self.link_state = "T_IDLE_READY"
            while not self.stop_event.wait(1.0):
                if not self.radio_ready():
                    with self.lock:
                        self.link_state = "RADIO_ERROR"
                        self.last_error = "radio health lost after successful startup; automatic driver reload disabled"
                    self.event("radio_health_lost", health=self.radio_health())
                    return
            return

        while not self.stop_event.is_set() and not self.startup_join():
            with self.lock:
                self.link_state = "WAITING_G"
                self.last_error = "startup join failed"
            self.stop_event.wait(2.0)
        if self.stop_event.is_set():
            return

        fast = self.fast_cfg()
        interval = float(fast.get("poll_interval_sec", 0.10))
        alpha = float(fast.get("rssi_ema_alpha", 0.45))
        low = int(fast.get("rssi_low_dbm", -78))
        consecutive_required = int(fast.get("rssi_low_consecutive", 3))
        missing_required = int(fast.get("missing_metric_consecutive", 2))
        health_every = float(fast.get("association_check_interval_sec", 0.20))
        low_count = 0
        missing_count = 0
        last_health = 0.0
        last_failback = monotonic()
        backup_since: Optional[float] = None

        while not self.stop_event.is_set():
            cycle_started = monotonic()
            current_before = self.active_g_id
            metric = self.read_rssi()
            rssi = metric.get("rssi_dbm") if metric.get("ok") else None
            with self.lock:
                self.current_rssi_dbm = int(rssi) if rssi is not None else None
                self.current_rsrp_dbm = metric.get("rsrp_dbm")
                self.current_snr_db = metric.get("snr_db")
                if rssi is not None:
                    self.rssi_ema_dbm = ema(self.rssi_ema_dbm, float(rssi), alpha)
            if rssi is None:
                missing_count += 1
            else:
                missing_count = 0
                if self.rssi_ema_dbm is not None and self.rssi_ema_dbm <= low:
                    low_count += 1
                else:
                    low_count = 0

            hard_down = False
            users_ok = True
            if monotonic() - last_health >= health_every:
                assoc = self.update_association()
                users = assoc.get("users", {})
                last_health = monotonic()
                users_ok = bool(users.get("command_ok") and int(users.get("user_num", 0)) > 0)
                # GF61 vendor truth is view_users + target evidence.  Do not let a
                # transient iwconfig Not-Associated string veto a live link.
                if not assoc.get("candidate") or not users_ok:
                    hard_down = True

            trigger_reason = None
            # Missing RSSI by itself is not a switch trigger: the exact GF61
            # get_rssi text format varies by firmware.  We only treat it as a
            # hard failure when association/view_users also says the peer is gone.
            if hard_down:
                trigger_reason = "link_lost_or_peer_missing"
            elif low_count >= consecutive_required:
                trigger_reason = "rssi_below_threshold"

            if trigger_reason:
                trigger_time = monotonic()
                candidate = self.select_failover_candidate(current_before)
                if candidate:
                    result = self.fast_switch(candidate, trigger_reason, trigger_time=trigger_time)
                    low_count = 0
                    missing_count = 0
                    if not result.get("ok"):
                        # Slow scan is deliberately outside the sub-second path.
                        self.slow_recover()
                else:
                    with self.lock:
                        self.link_state = "DEGRADED"
                        self.last_error = "no failover candidate"

            candidates = ordered_candidates(self.cfg)
            preferred_id = str(candidates[0].get("g_id")) if candidates else None
            if self.active_g_id and preferred_id and self.active_g_id != preferred_id:
                backup_since = backup_since or monotonic()
            else:
                backup_since = None
            failback = fast.get("failback", {})
            if isinstance(failback, dict) and failback.get("enabled") and backup_since is not None:
                interval_fb = float(failback.get("interval_sec", 15.0))
                dwell = float(failback.get("minimum_backup_dwell_sec", 5.0))
                if monotonic() - backup_since >= dwell and monotonic() - last_failback >= interval_fb:
                    last_failback = monotonic()
                    self.probe_preferred_failback()

            elapsed = monotonic() - cycle_started
            self.stop_event.wait(max(0.01, interval - elapsed))

    # ---------- PPT topology branch guard (G1 primary T1 / detour T2) ----------
    def branch_cfg(self) -> Dict[str, Any]:
        base = dict(self.global_cfg.get("branch_guard", {}))
        local = self.cfg.get("branch_guard", {})
        if isinstance(local, dict):
            base.update(local)
        return base

    def branch_effective_mode(self) -> str:
        with self.lock:
            override = self.branch_status.get("override")
            mode = str(override or self.branch_status.get("mode") or "primary")
            self.branch_status["effective_mode"] = mode
            return mode if mode in ("primary", "backup") else "primary"

    def set_branch_override(self, mode: str) -> Dict[str, Any]:
        if not (isinstance(self.cfg.get("branch_guard"), dict) and self.cfg.get("branch_guard", {}).get("enabled")):
            return {"ok": False, "error": "branch guard is not configured on this node"}
        requested = str(mode).lower()
        if requested not in ("primary", "backup", "auto"):
            return {"ok": False, "error": "mode must be primary, backup, or auto"}
        with self.lock:
            old = self.branch_effective_mode()
            self.branch_status["override"] = None if requested == "auto" else requested
            new = self.branch_effective_mode()
            self.branch_status["reason"] = "manual_%s" % requested if requested != "auto" else "auto_guard"
            if new != old:
                self.branch_status["last_change_at"] = now()
                self.branch_status["switch_count"] = int(self.branch_status.get("switch_count", 0)) + 1
        self.event("branch_override", requested=requested, effective=new)
        return {"ok": True, "requested": requested, "effective_mode": new, "branch": dict(self.branch_status)}

    def _apply_branch_report(self, report: Dict[str, Any]) -> None:
        cfg = self.branch_cfg()
        healthy_needed = max(1, int(cfg.get("healthy_consecutive", 10)))
        unhealthy_needed = max(1, int(cfg.get("unhealthy_consecutive", 2)))
        healthy = bool(report.get("healthy"))
        with self.lock:
            old_mode = str(self.branch_status.get("mode") or "backup")
            self.branch_status["last_report_at"] = now()
            self.branch_status["last_report"] = dict(report)
            if healthy:
                self.branch_status["healthy_consecutive"] = int(self.branch_status.get("healthy_consecutive", 0)) + 1
                self.branch_status["unhealthy_consecutive"] = 0
                if self.branch_status["healthy_consecutive"] >= healthy_needed:
                    self.branch_status["mode"] = "primary"
                    self.branch_status["reason"] = str(report.get("reason") or "primary_healthy")
            else:
                self.branch_status["unhealthy_consecutive"] = int(self.branch_status.get("unhealthy_consecutive", 0)) + 1
                self.branch_status["healthy_consecutive"] = 0
                if self.branch_status["unhealthy_consecutive"] >= unhealthy_needed:
                    self.branch_status["mode"] = "backup"
                    self.branch_status["reason"] = str(report.get("reason") or "primary_unhealthy")
            new_mode = str(self.branch_status.get("mode") or "backup")
            self.branch_status["effective_mode"] = str(self.branch_status.get("override") or new_mode)
            if new_mode != old_mode:
                self.branch_status["last_change_at"] = now()
                self.branch_status["switch_count"] = int(self.branch_status.get("switch_count", 0)) + 1
                self.event("branch_auto_switch", from_mode=old_mode, to_mode=new_mode,
                           report=report, effective=self.branch_status["effective_mode"])

    def branch_guard_loop(self) -> None:
        local = self.cfg.get("branch_guard", {})
        if not isinstance(local, dict) or not local.get("enabled"):
            return
        cfg = self.branch_cfg()
        listen_ip = str(local.get("listen_ip", "0.0.0.0"))
        port = int(local.get("port", cfg.get("port", 6321)))
        device = str(local.get("device", "")).strip() or None
        expected_source = str(local.get("source_node_id", ""))
        stale_sec = max(0.10, float(cfg.get("stale_sec", 0.25)))
        while not self.stop_event.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                set_socket_buffers(sock, 262144)
                bind_to_device(sock, device)
                sock.settimeout(min(0.10, stale_sec / 2.0))
                sock.bind((listen_ip, port))
                with self.lock:
                    self.branch_status["reason"] = "waiting_for_primary_health"
                self.event("branch_guard_running", listen="%s:%d" % (listen_ip, port), source=expected_source)
                while not self.stop_event.is_set():
                    got = False
                    try:
                        data, _peer = sock.recvfrom(4096)
                        got = True
                    except socket.timeout:
                        data = b""
                    except OSError:
                        if self.stop_event.is_set():
                            break
                        raise
                    if got and data.startswith(BRANCH_MAGIC):
                        try:
                            report = json.loads(data[len(BRANCH_MAGIC):].decode("utf-8"))
                        except Exception:
                            report = None
                        if isinstance(report, dict) and (not expected_source or str(report.get("source")) == expected_source):
                            self._apply_branch_report(report)
                    with self.lock:
                        last = self.branch_status.get("last_report_at")
                        stale = last is None or now() - float(last) > stale_sec
                        if stale and self.branch_status.get("mode") != "backup":
                            old = str(self.branch_status.get("mode"))
                            self.branch_status["mode"] = "backup"
                            self.branch_status["effective_mode"] = str(self.branch_status.get("override") or "backup")
                            self.branch_status["reason"] = "primary_report_stale"
                            self.branch_status["last_change_at"] = now()
                            self.branch_status["switch_count"] = int(self.branch_status.get("switch_count", 0)) + 1
                            self.event("branch_auto_switch", from_mode=old, to_mode="backup", reason="primary_report_stale")
                        elif stale:
                            self.branch_status["reason"] = "primary_report_stale"
            except OSError as exc:
                with self.lock:
                    self.branch_status["mode"] = "backup"
                    self.branch_status["effective_mode"] = str(self.branch_status.get("override") or "backup")
                    self.branch_status["reason"] = "branch_guard_waiting_interface: %s" % exc
                self.event("branch_guard_waiting_interface", error=str(exc), listen="%s:%d" % (listen_ip, port))
                self.stop_event.wait(0.5)
            finally:
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def branch_report_loop(self) -> None:
        local = self.cfg.get("branch_report", {})
        if not isinstance(local, dict) or not local.get("enabled"):
            return
        cfg = dict(self.global_cfg.get("branch_guard", {}))
        interval = max(0.03, float(cfg.get("report_interval_sec", 0.05)))
        low = float(cfg.get("rssi_low_dbm", self.fast_cfg().get("rssi_low_dbm", -78)))
        watched = str(local.get("watched_g_id", ""))
        host = str(local.get("target_ip", ""))
        port = int(local.get("port", cfg.get("port", 6321)))
        device = str(local.get("device", "")).strip() or None
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        set_socket_buffers(sock, 262144)
        bind_to_device(sock, device)
        while not self.stop_event.is_set():
            with self.lock:
                active = self.active_g_id
                rssi = self.rssi_ema_dbm if self.rssi_ema_dbm is not None else self.current_rssi_dbm
                link_state = self.link_state
                dp_state = str(self.dataplane_stats.get("state") or "UNKNOWN")
            associated = bool(active == watched and link_state not in ("WAITING_G", "RADIO_ERROR", "VENDOR_DATA_CORRUPT"))
            metric_ok = rssi is None or float(rssi) > low
            healthy = bool(associated and metric_ok and dp_state != "DEAD")
            if not associated:
                reason = "primary_not_associated"
            elif rssi is not None and float(rssi) <= low:
                reason = "primary_rssi_low"
            elif dp_state == "DEAD":
                reason = "primary_dataplane_dead"
            else:
                reason = "primary_healthy"
            report = {"source": self.node_id, "watched_g_id": watched, "healthy": healthy,
                      "reason": reason, "active_g_id": active, "link_state": link_state,
                      "rssi_ema_dbm": round(float(rssi), 2) if rssi is not None else None,
                      "dataplane_state": dp_state}
            try:
                sock.sendto(BRANCH_MAGIC + json.dumps(report, separators=(",", ":")).encode("utf-8"), (host, port))
            except OSError:
                pass
            self.stop_event.wait(interval)
        sock.close()

    # ---------- next-hop resolver shared by video/control ----------
    def resolve_next(self, spec: Dict[str, Any]) -> Optional[Tuple[str, int, Optional[str]]]:
        if not isinstance(spec, dict):
            return None
        mode = str(spec.get("mode", "fixed"))
        if mode == "branch_guard":
            selected = spec.get(self.branch_effective_mode(), {})
            return self.resolve_next(selected) if isinstance(selected, dict) else None
        port = int(spec.get("port", 0))
        device = str(spec.get("device", "")).strip() or None
        if port <= 0:
            return None
        if mode == "active_g":
            active = self.active_g_id
            if not active:
                return None
            candidate = next((c for c in ordered_candidates(self.cfg) if str(c.get("g_id")) == str(active)), None)
            if not candidate:
                return None
            host = str(candidate.get("sparklink_ip", ""))
        elif mode == "fixed_node_sparklink":
            target = node_by_id(self.topology, str(spec.get("node_id")))
            host = str(target.get("sparklink_ip", ""))
        elif mode == "fixed":
            host = str(spec.get("ip", ""))
        else:
            return None
        if not host:
            return None
        return host, port, device

    # ---------- raw UDP business plane ----------
    def business_loop(self) -> None:
        cfg = self.cfg.get("business", {})
        if not isinstance(cfg, dict) or not cfg.get("enabled"):
            with self.lock:
                self.business_stats["state"] = "DISABLED"
            return
        listen = cfg.get("listen", {})
        listen_ip = str(listen.get("ip", "0.0.0.0"))
        listen_port = int(listen.get("port", 0))
        listen_device = str(listen.get("device", "")).strip() or None
        next_spec = cfg.get("next", {})
        max_datagram = int(self.global_cfg.get("udp", {}).get("max_datagram_bytes", 65507))
        buffer_bytes = int(self.global_cfg.get("udp", {}).get("socket_buffer_bytes", 4194304))
        while not self.stop_event.is_set():
            recv_sock: Optional[socket.socket] = None
            send_sock: Optional[socket.socket] = None
            try:
                recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                set_socket_buffers(recv_sock, buffer_bytes)
                bind_to_device(recv_sock, listen_device)
                recv_sock.settimeout(0.5)
                recv_sock.bind((listen_ip, listen_port))
                send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                set_socket_buffers(send_sock, buffer_bytes)
                bound_device: Optional[str] = None
                with self.lock:
                    self.business_stats["state"] = "RUNNING"
                    self.business_stats["last_error"] = None
                self.event("business_relay_running", listen="%s:%d" % (listen_ip, listen_port))
                while not self.stop_event.is_set():
                    try:
                        payload, _source = recv_sock.recvfrom(max_datagram)
                    except socket.timeout:
                        continue
                    packet_now = now()
                    with self.lock:
                        previous_packet_at = self.business_stats.get("last_packet_at")
                        if isinstance(previous_packet_at, (int, float)):
                            gap_ms = max(0.0, (packet_now - float(previous_packet_at)) * 1000.0)
                            self.business_stats["last_interarrival_ms"] = round(gap_ms, 3)
                            self.business_stats["max_interarrival_ms"] = round(max(float(self.business_stats.get("max_interarrival_ms", 0.0)), gap_ms), 3)
                        self.business_stats["packets_rx"] += 1
                        self.business_stats["bytes_rx"] += len(payload)
                        self.business_stats["last_packet_at"] = packet_now
                    target = self.resolve_next(next_spec)
                    if not target:
                        with self.lock:
                            self.business_stats["drops"] += 1
                            self.business_stats["last_error"] = "target unavailable"
                        continue
                    host, port, device = target
                    if device != bound_device:
                        if send_sock:
                            send_sock.close()
                        send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        set_socket_buffers(send_sock, buffer_bytes)
                        bind_to_device(send_sock, device)
                        bound_device = device
                    try:
                        sent = send_sock.sendto(payload, (host, port))
                        with self.lock:
                            self.business_stats["packets_tx"] += 1
                            self.business_stats["bytes_tx"] += sent
                            self.business_stats["last_target"] = "%s:%d" % (host, port)
                            self.business_stats["last_error"] = None
                    except OSError as exc:
                        with self.lock:
                            self.business_stats["drops"] += 1
                            self.business_stats["last_error"] = str(exc)
            except OSError as exc:
                with self.lock:
                    self.business_stats["state"] = "WAITING_INTERFACE"
                    self.business_stats["last_error"] = str(exc)
                self.stop_event.wait(0.5)
            finally:
                if recv_sock:
                    recv_sock.close()
                if send_sock:
                    send_sock.close()
        with self.lock:
            self.business_stats["state"] = "STOPPED"

    # ---------- control plane / automatic route tracing ----------
    def control_encode(self, packet: Dict[str, Any]) -> bytes:
        return CONTROL_MAGIC + json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def control_decode(self, data: bytes) -> Optional[Dict[str, Any]]:
        if not data.startswith(CONTROL_MAGIC):
            return None
        try:
            value = json.loads(data[len(CONTROL_MAGIC):].decode("utf-8"))
            return value if isinstance(value, dict) else None
        except (UnicodeDecodeError, ValueError, TypeError):
            return None

    def control_append_hop(self, packet: Dict[str, Any]) -> bool:
        visited = packet.setdefault("visited", [])
        if not isinstance(visited, list) or self.node_id in visited:
            return False
        visited.append(self.node_id)
        hops = packet.setdefault("hops", [])
        if not isinstance(hops, list):
            return False
        hops.append(self.brief())
        packet["ttl"] = int(packet.get("ttl", 16)) - 1
        return int(packet["ttl"]) >= 0

    def control_send(self, packet: Dict[str, Any]) -> bool:
        spec = self.cfg.get("control_next", {})
        target = self.resolve_next(spec) if isinstance(spec, dict) else None
        if not target:
            return False
        host, port, device = target
        data = self.control_encode(packet)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            set_socket_buffers(sock, 262144)
            bind_to_device(sock, device)
            sock.sendto(data, (host, port))
            with self.lock:
                self.control_stats["packets_tx"] += 1
                self.control_stats["last_packet_at"] = now()
                self.control_stats["last_error"] = None
            return True
        except OSError as exc:
            with self.lock:
                self.control_stats["drops"] += 1
                self.control_stats["last_error"] = str(exc)
            return False
        finally:
            sock.close()

    def make_control_packet(self, packet_type: str) -> Dict[str, Any]:
        packet = {
            "protocol": "SLB-CONTROL-4",
            "type": packet_type,
            "packet_id": uuid.uuid4().hex,
            "origin": self.node_id,
            "created_at": now(),
            "ttl": 16,
            "visited": [],
            "hops": [],
            "origin_status": self.brief(),
        }
        self.control_append_hop(packet)
        return packet

    def heartbeat_loop(self) -> None:
        interval = float(self.global_cfg.get("control", {}).get("heartbeat_interval_sec", 1.0))
        # Tr is the sink; it records itself directly instead of forwarding.
        while not self.stop_event.is_set():
            packet = self.make_control_packet("heartbeat")
            if self.node_id == "Tr":
                self.accept_control_sink(packet)
            else:
                self.control_send(packet)
            self.stop_event.wait(max(0.2, interval))

    def trace_source_loop(self) -> None:
        if not self.cfg.get("trace_source"):
            return
        interval = float(self.global_cfg.get("control", {}).get("trace_interval_sec", 0.25))
        while not self.stop_event.is_set():
            packet = self.make_control_packet("route_trace")
            self.control_send(packet)
            self.stop_event.wait(max(0.10, interval))

    def accept_control_sink(self, packet: Dict[str, Any]) -> None:
        origin = str(packet.get("origin", ""))
        packet_type = str(packet.get("type", ""))
        with self.lock:
            if packet_type == "heartbeat" and origin:
                received = now()
                origin_status = packet.get("origin_status", {})
                try:
                    origin_ts = float(origin_status.get("timestamp"))
                    skew = received - origin_ts
                except (AttributeError, TypeError, ValueError):
                    skew = None
                self.live_nodes[origin] = {
                    "received_at": received,
                    "origin_status": origin_status,
                    "clock_skew_sec": round(skew, 3) if skew is not None else None,
                    "clock_warning": bool(skew is not None and abs(skew) > 2.0),
                    "transit_path": packet.get("visited", []),
                    "hops": packet.get("hops", []),
                }
            elif packet_type == "route_trace":
                received = now()
                try:
                    raw_latency = (received - float(packet.get("created_at", received))) * 1000.0
                except (TypeError, ValueError):
                    raw_latency = 0.0
                latency_valid = -50.0 <= raw_latency <= 10000.0
                self.latest_trace = {
                    "received_at": received,
                    "trace_id": packet.get("packet_id"),
                    "created_at": packet.get("created_at"),
                    "latency_ms": round(raw_latency, 3) if latency_valid else None,
                    "clock_warning": None if latency_valid else "origin/sink clocks are not synchronized",
                    "path": packet.get("visited", []),
                    "hops": packet.get("hops", []),
                }

    def control_receiver_loop(self) -> None:
        port = int(self.global_cfg.get("control", {}).get("port", 6300))
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        set_socket_buffers(sock, 1048576)
        sock.settimeout(0.5)
        sock.bind(("0.0.0.0", port))
        try:
            while not self.stop_event.is_set():
                try:
                    data, _peer = sock.recvfrom(65507)
                except socket.timeout:
                    continue
                packet = self.control_decode(data)
                if not packet:
                    with self.lock:
                        self.control_stats["drops"] += 1
                    continue
                with self.lock:
                    self.control_stats["packets_rx"] += 1
                    self.control_stats["last_packet_at"] = now()
                    self.control_stats["last_error"] = None
                if not self.control_append_hop(packet):
                    with self.lock:
                        self.control_stats["drops"] += 1
                    continue
                if self.node_id == "Tr":
                    self.accept_control_sink(packet)
                else:
                    self.control_send(packet)
        finally:
            sock.close()

    # ---------- HTTP control ----------
    def start_http(self) -> None:
        runtime = self
        port = int(self.global_cfg.get("http", {}).get("port", 8765))
        token = str(self.global_cfg.get("http", {}).get("token", "slb-poc-change-me"))

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                supplied = self.headers.get("X-SLB-Token", "")
                return not token or supplied == token

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path == "/status":
                    self._json(200, runtime.snapshot())
                elif parsed.path == "/topology" and runtime.node_id == "Tr":
                    self._json(200, {
                        "trace": runtime.latest_trace,
                        "nodes": runtime.live_nodes,
                        "timestamp": now(),
                    })
                else:
                    self._json(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorized():
                    self._json(403, {"ok": False, "error": "forbidden"})
                    return
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if parsed.path == "/switch":
                    g_id = str((query.get("g_id") or [""])[0])
                    self._json(200, runtime.force_switch(g_id))
                elif parsed.path == "/recover":
                    ok = runtime.slow_recover()
                    self._json(200, {"ok": ok})
                elif parsed.path == "/failback":
                    self._json(200, runtime.probe_preferred_failback())
                elif parsed.path == "/branch":
                    mode = str((query.get("mode") or [""])[0])
                    self._json(200, runtime.set_branch_override(mode))
                else:
                    self._json(404, {"ok": False, "error": "not found"})

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        self.http_server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        self.http_server.daemon_threads = True
        self.http_server.serve_forever(poll_interval=0.25)

    # ---------- lifecycle ----------
    def thread(self, target: Any, name: str) -> None:
        value = threading.Thread(target=target, name=name, daemon=True)
        self.threads.append(value)
        value.start()

    def run(self) -> int:
        self.event("daemon_start", version=VERSION, config=self.topology_path)
        self.enforce_usb_power_guard()
        self.ensure_wired()
        self.thread(self.probe_responder_loop, "slb-probe-rx")
        self.thread(self.dataplane_watchdog_loop, "slb-dataplane-watchdog")
        self.thread(self.wired_loop, "slb-wired")
        self.thread(self.link_loop, "slb-link")
        if isinstance(self.cfg.get("branch_guard"), dict) and self.cfg.get("branch_guard", {}).get("enabled"):
            self.thread(self.branch_guard_loop, "slb-branch-guard")
        if isinstance(self.cfg.get("branch_report"), dict) and self.cfg.get("branch_report", {}).get("enabled"):
            self.thread(self.branch_report_loop, "slb-branch-report")
        self.thread(self.business_loop, "slb-business")
        self.thread(self.control_receiver_loop, "slb-control-rx")
        self.thread(self.heartbeat_loop, "slb-heartbeat")
        if self.cfg.get("trace_source"):
            self.thread(self.trace_source_loop, "slb-route-trace-source")
        self.thread(self.state_writer_loop, "slb-state-writer")
        self.thread(self.start_http, "slb-http")
        while not self.stop_event.wait(1.0):
            pass
        if self.http_server:
            try:
                self.http_server.shutdown()
            except Exception:
                pass
        for thread in self.threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2.0)
        try:
            atomic_write_json(STATE_PATH, self.snapshot())
        except Exception:
            pass
        self.event("daemon_stop")
        return 0

    def stop(self) -> None:
        self.stop_event.set()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Unified SLB Mesh POC daemon")
    parser.add_argument("--topology", default=DEFAULT_TOPOLOGY)
    parser.add_argument("--node-id-file", default=DEFAULT_NODE_ID)
    parser.add_argument("--check-config", action="store_true")
    return parser


def validate_topology(topology: Dict[str, Any]) -> None:
    nodes = topology.get("nodes")
    if not isinstance(nodes, dict):
        raise ValueError("nodes must be an object")
    required = {"Tt", "G1", "T1", "G2", "T2", "G3", "T3", "Tr"}
    if set(nodes) != required:
        raise ValueError("topology must contain exactly: %s" % sorted(required))
    ips: Dict[str, str] = {}
    macs: Dict[str, str] = {}
    for node_id in sorted(nodes):
        cfg = node_by_id(topology, node_id)
        ip = str(cfg.get("sparklink_ip", ""))
        mac = normalize_mac(cfg.get("sparklink_mac"))
        if not ip or not mac:
            raise ValueError("%s missing sparklink_ip/mac" % node_id)
        if ip in ips:
            raise ValueError("duplicate sparklink IP %s: %s/%s" % (ip, ips[ip], node_id))
        if mac in macs:
            raise ValueError("duplicate sparklink MAC %s: %s/%s" % (mac, macs[mac], node_id))
        ips[ip] = node_id
        macs[mac] = node_id
        for candidate in cfg.get("candidates", []):
            target = str(candidate.get("g_id", ""))
            if target not in nodes or nodes[target].get("role") != "gnode":
                raise ValueError("%s has invalid G candidate %s" % (node_id, target))


def main() -> int:
    args = build_parser().parse_args()
    topology = load_json(args.topology)
    validate_topology(topology)
    if args.check_config:
        print(json.dumps({"ok": True, "version": VERSION, "nodes": sorted(topology["nodes"])}, indent=2))
        return 0
    runtime = MeshRuntime(args.topology, args.node_id_file)

    def handle_signal(signum: int, frame: Any) -> None:
        del signum, frame
        runtime.stop()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    return runtime.run()


if __name__ == "__main__":
    sys.exit(main())
