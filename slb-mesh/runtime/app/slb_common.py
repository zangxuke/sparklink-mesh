#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Common helpers for the unified SLB Mesh POC runtime.

Python 3.8+, standard library only.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import subprocess
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

SO_BINDTODEVICE = 25


def now() -> float:
    return time.time()


def monotonic() -> float:
    return time.monotonic()


def load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object: %s" % path)
    return value


def atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".%s." % os.path.basename(path), dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        # State JSON is intentionally readable by the local desktop user so
        # slb-topology-viewer works identically from SSH/root and cat/X11.
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
    finally:
        try:
            if os.path.exists(temporary):
                os.unlink(temporary)
        except OSError:
            pass


def append_jsonl(path: str, payload: Dict[str, Any]) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        handle.write("\n")


def run(command: List[str], timeout: float = 2.0, cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    actual_env = os.environ.copy()
    actual_env["LC_ALL"] = "C"
    if env:
        actual_env.update({str(k): str(v) for k, v in env.items()})
    started = monotonic()
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=max(0.05, float(timeout)),
            cwd=cwd,
            env=actual_env,
            check=False,
        )
        return {
            "ok": result.returncode == 0,
            "return_code": result.returncode,
            "stdout": (result.stdout or "").strip(),
            "stderr": (result.stderr or "").strip(),
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
        }
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {
            "ok": False,
            "return_code": None,
            "stdout": str(stdout).strip(),
            "stderr": (str(stderr).strip() + "\ncommand timeout").strip(),
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
            "timeout": True,
        }
    except OSError as exc:
        return {
            "ok": False,
            "return_code": None,
            "stdout": "",
            "stderr": str(exc),
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
        }



def run_logged(command: List[str], log_path: str, timeout: float = 30.0,
               cwd: Optional[str] = None, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run a launcher while redirecting stdout/stderr to a regular file.

    This is intentionally different from :func:`run`, which captures stdout and
    stderr with pipes.  The vendor ``load_gt.sh`` starts ``uspd`` in the
    background.  A background child inherits those pipe file descriptors, so
    ``subprocess.run(..., PIPE)`` can wait for EOF until the timeout even after
    the shell script itself has completed successfully.  Redirecting to a
    regular file lets Python wait only for the launcher process while preserving
    a diagnostic log.
    """
    actual_env = os.environ.copy()
    actual_env["LC_ALL"] = "C"
    if env:
        actual_env.update({str(k): str(v) for k, v in env.items()})
    directory = os.path.dirname(os.path.abspath(log_path))
    os.makedirs(directory, exist_ok=True)
    started = monotonic()
    try:
        with open(log_path, "a", encoding="utf-8", buffering=1) as handle:
            handle.write("\n===== launcher %.3f: %s =====\n" % (time.time(), " ".join(command)))
            handle.flush()
            result = subprocess.run(
                command,
                stdout=handle,
                stderr=subprocess.STDOUT,
                timeout=max(0.05, float(timeout)),
                cwd=cwd,
                env=actual_env,
                check=False,
            )
        return {
            "ok": result.returncode == 0,
            "return_code": result.returncode,
            "stdout": "",
            "stderr": "",
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
            "log_path": log_path,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "return_code": None,
            "stdout": "",
            "stderr": "command timeout; see %s" % log_path,
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
            "timeout": True,
            "log_path": log_path,
        }
    except OSError as exc:
        return {
            "ok": False,
            "return_code": None,
            "stdout": "",
            "stderr": str(exc),
            "elapsed_ms": round((monotonic() - started) * 1000.0, 3),
            "command": command,
            "log_path": log_path,
        }



def non_mesh_ipv4(addresses: Iterable[str], local_cidr: str) -> List[str]:
    """Return non-link-local IPv4 addresses other than this node's Mesh P2P address.

    Used to protect a management/DHCP address on eth0.  The function is pure so
    the boot-time network safety policy can be regression-tested off-board.
    """
    try:
        local_ip = ipaddress.ip_interface(str(local_cidr)).ip
    except ValueError:
        local_ip = None
    values: List[str] = []
    for value in addresses:
        try:
            iface = ipaddress.ip_interface(str(value))
        except ValueError:
            continue
        if iface.version != 4:
            continue
        if local_ip is not None and iface.ip == local_ip:
            continue
        if iface.ip.is_link_local:
            continue
        values.append(str(value))
    return values


def wired_action(carrier_up: Optional[bool], addresses: Iterable[str], local_cidr: str,
                 nm_state: str, probe_remaining_sec: float) -> str:
    """Choose a NetworkManager-safe action for a wired Mesh interface.

    Returns one of:
      existing        - Mesh address already exists; do not touch the interface.
      wait_carrier    - physical link is down; do not create an external config.
      add_secondary   - management IPv4 exists; only append the Mesh address.
      wait_management - give NetworkManager/DHCP time to settle.
      add_p2p         - no management address after the probe window; switch the
                        device runtime-unmanaged before adding the Mesh address.

    This specifically prevents the 2026-08-25 G3 failure where slb-mesh added
    172.20.32.1/30 while NetworkManager was still booting, causing NetworkManager
    to assume an external ``eth0`` connection and the DHCP management address to
    disappear after a carrier transition.
    """
    address_list = list(addresses)
    if str(local_cidr) in address_list:
        return "existing"
    if carrier_up is not True:
        return "wait_carrier"
    if non_mesh_ipv4(address_list, local_cidr):
        return "add_secondary"
    if float(probe_remaining_sec) > 0.0:
        return "wait_management"
    return "add_p2p"

def normalize_mac(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip().lower()
    if re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", text):
        return text
    return None


def masked_mac_matches(masked: Any, expected: Any) -> bool:
    """Match GF61 ``view_users`` masked MACs such as 88:xx:xx:xx:33:00.

    ``xx`` octets are treated as wildcards; every visible octet must match.
    A fully visible MAC is handled as an exact match.
    """
    exp = normalize_mac(expected)
    if exp is None or masked is None:
        return False
    text = str(masked).strip().lower()
    if not re.fullmatch(r"(?:[0-9a-f]{2}|xx)(?::(?:[0-9a-f]{2}|xx)){5}", text):
        return False
    mparts = text.split(":")
    eparts = exp.split(":")
    visible = 0
    for got, want in zip(mparts, eparts):
        if got == "xx":
            continue
        visible += 1
        if got != want:
            return False
    return visible > 0


def interface_exists(name: str) -> bool:
    return run(["ip", "link", "show", "dev", name], timeout=0.4)["ok"]


def interface_ipv4(name: str) -> List[str]:
    result = run(["ip", "-4", "-o", "addr", "show", "dev", name], timeout=0.5)
    values: List[str] = []
    if result["ok"]:
        for line in result["stdout"].splitlines():
            match = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+/\d+)", line)
            if match:
                values.append(match.group(1))
    return values


def interface_mac(name: str) -> Optional[str]:
    try:
        with open("/sys/class/net/%s/address" % name, "r", encoding="ascii") as handle:
            return normalize_mac(handle.read())
    except OSError:
        return None


def carrier(name: str) -> Optional[bool]:
    try:
        with open("/sys/class/net/%s/carrier" % name, "r", encoding="ascii") as handle:
            return handle.read().strip() == "1"
    except OSError:
        return None


def bind_to_device(sock: socket.socket, device: Optional[str]) -> Optional[str]:
    if not device:
        return None
    try:
        sock.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, (str(device) + "\0").encode("ascii"))
        return None
    except OSError as exc:
        return str(exc)


def set_socket_buffers(sock: socket.socket, size: int) -> None:
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, int(size))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, int(size))
    except OSError:
        pass


def parse_iwconfig(text: str) -> Dict[str, Any]:
    essid = re.search(r'ESSID:"([^"]*)"', text)
    ap = re.search(r"Access Point:\s*([^\s]+)", text)
    raw_ap = ap.group(1) if ap else None
    bssid = normalize_mac(raw_ap)
    associated = bool(bssid and str(raw_ap).lower() not in ("not-associated", "not_associated"))
    return {
        "associated": associated,
        "bssid": bssid,
        "essid": essid.group(1) if essid else None,
        "raw": text,
    }


def parse_view_users(text: str) -> Dict[str, Any]:
    count = re.search(r"user_num\[(\d+)\]", text)
    users: List[Dict[str, Any]] = []
    for line in text.splitlines():
        row = re.match(r"\s*(\d+)\s+((?:[0-9a-fA-F]{2}|xx)(?::(?:[0-9a-fA-F]{2}|xx)){5})\s*$", line)
        if row:
            users.append({"user_idx": int(row.group(1)), "mac": row.group(2).lower()})
    return {"user_num": int(count.group(1)) if count else len(users), "users": users, "raw": text}


def parse_scan_output(text: str) -> List[Dict[str, Any]]:
    pattern = re.compile(
        r"DOMAIN_NAME:(?P<ssid>[^,\r\n]+),\s*CELL_ID:(?P<cell>-?\d+),\s*"
        r"CHANNEL:(?P<channel>-?\d+),\s*RSSI:(?P<rssi>-?\d+)"
    )
    rows: List[Dict[str, Any]] = []
    for match in pattern.finditer(text):
        rows.append({
            "ssid": match.group("ssid").strip(),
            "cell_id": int(match.group("cell")),
            "channel": int(match.group("channel")),
            "rssi_dbm": int(match.group("rssi")),
        })
    return rows


def parse_get_rssi(text: str) -> Dict[str, Any]:
    """Parse several known/likely GF61 get_rssi output formats.

    Driver strings contain the header ``user_idx rssi rsrp snr``. Firmware
    revisions may print either a whitespace table or key/value text, so this
    parser deliberately accepts both while rejecting implausible values.
    """
    values: List[Dict[str, Optional[int]]] = []
    for line in text.splitlines():
        low = line.strip().lower()
        if not low or "user_idx" in low and "rssi" in low:
            continue
        m = re.match(r"\s*(\d+)\s+(-?\d+)\s+(-?\d+)?\s*(-?\d+)?\s*$", line)
        if m:
            rssi = int(m.group(2))
            if -130 <= rssi <= 0:
                values.append({
                    "user_idx": int(m.group(1)),
                    "rssi_dbm": rssi,
                    "rsrp_dbm": int(m.group(3)) if m.group(3) else None,
                    "snr_db": int(m.group(4)) if m.group(4) else None,
                })
            continue
        m = re.search(r"\brssi(?:_dbm)?\s*[:=\[]\s*(-?\d+)", low)
        if m:
            rssi = int(m.group(1))
            if -130 <= rssi <= 0:
                rsrp_m = re.search(r"\brsrp(?:_dbm)?\s*[:=\[]\s*(-?\d+)", low)
                snr_m = re.search(r"\bsnr(?:_db)?\s*[:=\[]\s*(-?\d+)", low)
                values.append({
                    "user_idx": None,
                    "rssi_dbm": rssi,
                    "rsrp_dbm": int(rsrp_m.group(1)) if rsrp_m else None,
                    "snr_db": int(snr_m.group(1)) if snr_m else None,
                })
    best = None
    if values:
        best = max(values, key=lambda item: int(item.get("rssi_dbm") or -999))
    return {
        "ok": best is not None,
        "rssi_dbm": best.get("rssi_dbm") if best else None,
        "rsrp_dbm": best.get("rsrp_dbm") if best else None,
        "snr_db": best.get("snr_db") if best else None,
        "rows": values,
        "raw": text,
    }


def ema(previous: Optional[float], value: float, alpha: float) -> float:
    if previous is None:
        return float(value)
    return float(alpha) * float(value) + (1.0 - float(alpha)) * float(previous)


def node_by_id(topology: Dict[str, Any], node_id: str) -> Dict[str, Any]:
    nodes = topology.get("nodes", {})
    if not isinstance(nodes, dict) or node_id not in nodes or not isinstance(nodes[node_id], dict):
        raise KeyError("unknown node_id: %s" % node_id)
    value = dict(nodes[node_id])
    value["node_id"] = node_id
    return value


def candidate_map(node_cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for candidate in node_cfg.get("candidates", []):
        if not isinstance(candidate, dict):
            continue
        bssid = normalize_mac(candidate.get("bssid"))
        if bssid:
            result[bssid] = candidate
    return result


def ordered_candidates(node_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    values = [dict(v) for v in node_cfg.get("candidates", []) if isinstance(v, dict)]
    values.sort(key=lambda item: (int(item.get("priority", 1000)), str(item.get("g_id", ""))))
    return values
