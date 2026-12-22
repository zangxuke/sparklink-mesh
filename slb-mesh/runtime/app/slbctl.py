#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict

STATE="/var/lib/slb-mesh/state.json"
TOKEN="slb-poc-change-me"
BASE="http://127.0.0.1:8765"


def request(path: str, method: str="GET") -> Dict[str, Any]:
    req=urllib.request.Request(BASE+path, method=method)
    req.add_header("X-SLB-Token", TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            value=json.loads(r.read().decode("utf-8"))
            return value if isinstance(value,dict) else {"ok":False,"error":"invalid response"}
    except Exception as exc:
        return {"ok":False,"error":str(exc)}


def compact(status: Dict[str, Any]) -> str:
    link=status.get("link",{})
    biz=status.get("business",{})
    wired=status.get("wired",{})
    radio=status.get("radio",{})
    vendor=status.get("vendor_integrity",{})
    dp=status.get("dataplane",{})
    usb=status.get("usb_power_guard",{})
    branch=status.get("branch",{})
    lines=[
      "node=%s role=%s profile=%s"%(status.get("node_id"),status.get("role"),status.get("profile")),
      "link=%s active_g=%s bssid=%s rssi=%s ema=%s"%(link.get("state"),link.get("active_g_id"),link.get("active_bssid"),link.get("rssi_dbm"),link.get("rssi_ema_dbm")),
      "radio_ready=%s reason=%s private_ioctl=%s"%(radio.get("ready"),radio.get("reason"),radio.get("private_ioctl_ok")),
      "vendor_integrity=%s reason=%s"%(vendor.get("ok"),vendor.get("reason")),
      "dataplane=%s peer=%s failures=%s rtt_ms=%s recovery=%s last_recovery=%s recovery_count=%s"%(dp.get("state"),dp.get("peer"),dp.get("consecutive_failures"),dp.get("last_rtt_ms"),dp.get("recovery_action"),dp.get("last_recovery_action"),dp.get("recovery_count")),
      "usb_power_guard=%s"%(usb.get("ok")),
      "udp=%s rx=%s tx=%s drop=%s target=%s"%(biz.get("state"),biz.get("packets_rx"),biz.get("packets_tx"),biz.get("drops"),biz.get("last_target")),
    ]
    if branch.get("source_node_id"):
      lines.append("branch=%s auto=%s override=%s reason=%s switches=%s"%(branch.get("effective_mode"),branch.get("mode"),branch.get("override"),branch.get("reason"),branch.get("switch_count")))
    if wired.get("enabled"):
      lines.append("wired=%s carrier=%s addr=%s peer=%s"%(wired.get("interface"),wired.get("carrier"),wired.get("addresses"),wired.get("peer_ip")))
    sw=link.get("last_switch")
    if sw:
      lines.append("last_switch=%s->%s success=%s trigger_to_connected_ms=%s reason=%s"%(sw.get("from_g"),sw.get("to_g"),sw.get("success"),sw.get("trigger_to_connected_ms"),sw.get("reason")))
    return "\n".join(lines)


def main()->int:
    p=argparse.ArgumentParser(description="SLB Mesh local control CLI")
    sp=p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("status")
    sp.add_parser("status-json")
    s=sp.add_parser("switch"); s.add_argument("g_id")
    sp.add_parser("recover")
    sp.add_parser("failback")
    b=sp.add_parser("branch"); b.add_argument("mode", choices=["primary","backup","auto"])
    sp.add_parser("topology")
    args=p.parse_args()
    if args.cmd in ("status","status-json"):
      value=request("/status")
      print(json.dumps(value,ensure_ascii=False,indent=2) if args.cmd=="status-json" else compact(value))
      return 0 if value.get("node_id") else 1
    if args.cmd=="switch":
      value=request("/switch?g_id="+urllib.parse.quote(args.g_id),"POST")
    elif args.cmd=="recover": value=request("/recover","POST")
    elif args.cmd=="failback": value=request("/failback","POST")
    elif args.cmd=="branch": value=request("/branch?mode="+urllib.parse.quote(args.mode),"POST")
    else: value=request("/topology")
    print(json.dumps(value,ensure_ascii=False,indent=2))
    return 0 if value.get("ok",True) else 1

if __name__=="__main__":
    raise SystemExit(main())
