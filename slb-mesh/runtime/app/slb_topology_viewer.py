#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Real-time topology viewer for Tr.

Starts a local HTTP server and opens the Ubuntu desktop browser.  The browser
renders the live path, all eight nodes, heartbeat health, RSSI and the latest
measured switch latency.  No Graphviz/Tk/third-party Python package is needed.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict
from urllib.parse import urlparse

DEFAULT_STATE = "/var/lib/slb-mesh/live_topology.json"
DEFAULT_TOPOLOGY = "/etc/slb-mesh/topology.json"

HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SLB Mesh 实时拓扑</title>
<style>
body{margin:0;background:#0b1020;color:#e9eefc;font-family:Arial,"Microsoft YaHei",sans-serif;overflow:hidden}
#top{height:78px;padding:12px 20px;box-sizing:border-box;background:#111a30;border-bottom:1px solid #2d3957}
#title{font-size:24px;font-weight:700}.sub{font-size:13px;color:#9fb0d0;margin-top:6px}
#wrap{display:flex;height:calc(100vh - 78px)}
#canvasWrap{flex:1;position:relative}canvas{width:100%;height:100%}
#panel{width:330px;background:#10182a;border-left:1px solid #2d3957;padding:14px;box-sizing:border-box;overflow:auto}
.card{background:#151f36;border:1px solid #2c3a5a;border-radius:10px;margin-bottom:12px;padding:12px}
.h{font-size:15px;font-weight:700;margin-bottom:8px}.v{font-family:Consolas,monospace;font-size:13px;line-height:1.55;white-space:pre-wrap}
.good{color:#68e09c}.warn{color:#ffd166}.bad{color:#ff6b6b}.muted{color:#93a4c5}
</style>
</head><body>
<div id="top"><div id="title">星闪 Mesh 八板实时拓扑</div><div class="sub" id="headline">等待 Tr 路由状态…</div></div>
<div id="wrap"><div id="canvasWrap"><canvas id="c"></canvas></div><div id="panel">
<div class="card"><div class="h">当前业务路径</div><div class="v" id="path">--</div></div>
<div class="card"><div class="h">切换与链路</div><div class="v" id="switch">--</div></div>
<div class="card"><div class="h">节点状态</div><div class="v" id="nodes">--</div></div>
<div class="card"><div class="h">UDP 业务统计</div><div class="v" id="udp">--</div></div>
</div></div>
<script>
const canvas=document.getElementById('c'),ctx=canvas.getContext('2d');
const pos={Tt:[0.08,0.48],G1:[0.26,0.28],T1:[0.43,0.28],G2:[0.26,0.68],T2:[0.43,0.68],G3:[0.66,0.48],T3:[0.66,0.76],Tr:[0.88,0.48]};
const edges=[['Tt','G1','wireless'],['Tt','G2','wireless'],['G1','T1','wired'],['G1','T2','wireless'],['T1','G3','wireless'],['T2','G2','wired'],['G2','T3','wireless'],['T3','G3','wired'],['G3','Tr','wireless']];
let state={};
function resize(){const r=canvas.parentElement.getBoundingClientRect();canvas.width=Math.floor(r.width*devicePixelRatio);canvas.height=Math.floor(r.height*devicePixelRatio);ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);draw()}
function xy(id){return [pos[id][0]*canvas.clientWidth,pos[id][1]*canvas.clientHeight]}
function liveNode(id){return state.nodes&&state.nodes[id]}
function originStatus(id){const n=liveNode(id);return n&&n.origin_status?n.origin_status:null}
function age(id){const n=liveNode(id);if(!n)return 999;return Date.now()/1000-(n.received_at||0)}
function freshness(id){return age(id)<3.2}
function dpState(id){const s=originStatus(id)||{};return String(s.dataplane_state||'UNKNOWN')}
function healthClass(id){
  if(!freshness(id)) return 'offline';
  const s=originStatus(id)||{}, dp=dpState(id), link=String(s.link_state||'');
  if(dp==='DEAD'||link==='AUTO_RECOVER_REBOOT'||link==='RADIO_ERROR'||link==='VENDOR_DATA_CORRUPT') return 'bad';
  if(['SUSPECT','DEGRADED','RECOVERING','UNMAPPED_RADIO_USERS'].includes(dp)||['DEGRADED','FAST_SWITCHING','WAITING_G'].includes(link)) return 'warn';
  return 'good';
}
function isAlive(id){return freshness(id)}
function isHealthy(id){return healthClass(id)==='good'}
function activePairs(){const p=(state.trace&&state.trace.path)||[];const s=new Set();for(let i=0;i<p.length-1;i++){s.add([p[i],p[i+1]].sort().join('|'))}return s}
function drawBlock(ids,label){const a=xy(ids[0]),b=xy(ids[1]);const x=Math.min(a[0],b[0])-55,y=Math.min(a[1],b[1])-58,w=Math.abs(a[0]-b[0])+110,h=Math.abs(a[1]-b[1])+116;ctx.strokeStyle='#42547c';ctx.lineWidth=1.5;ctx.setLineDash([7,6]);ctx.strokeRect(x,y,w,h);ctx.setLineDash([]);ctx.fillStyle='#8193b8';ctx.font='14px Arial';ctx.fillText(label,x+8,y+20)}
function draw(){const w=canvas.clientWidth,h=canvas.clientHeight;ctx.clearRect(0,0,w,h);drawBlock(['G1','T1'],'B1');drawBlock(['G2','T2'],'B2');drawBlock(['G3','T3'],'B3');const ap=activePairs();
for(const [a,b,t] of edges){const A=xy(a),B=xy(b),key=[a,b].sort().join('|'),active=ap.has(key),freshTrace=state.trace&&(Date.now()/1000-(state.trace.received_at||0)<3.2);ctx.beginPath();ctx.moveTo(A[0],A[1]);ctx.lineTo(B[0],B[1]);ctx.lineWidth=(active&&freshTrace)?6:2;ctx.strokeStyle=(active&&freshTrace)?'#3ce6a3':(t==='wired'?'#60769e':'#364866');ctx.setLineDash((active&&freshTrace)?[]:(t==='wireless'?[7,6]:[]));ctx.stroke();ctx.setLineDash([]);const mx=(A[0]+B[0])/2,my=(A[1]+B[1])/2;ctx.fillStyle=(active&&freshTrace)?'#bfffe6':'#7183a6';ctx.font='12px Arial';ctx.fillText(t==='wired'?'ETH':'SL',mx+5,my-5)}
for(const id of Object.keys(pos)){const [x,y]=xy(id),hc=healthClass(id),s=originStatus(id)||{};ctx.beginPath();ctx.arc(x,y,31,0,Math.PI*2);ctx.fillStyle=hc==='good'?'#1e7d59':(hc==='warn'?'#6d5620':'#552d3a');ctx.fill();ctx.lineWidth=3;ctx.strokeStyle=hc==='good'?'#69e7a5':(hc==='warn'?'#ffd166':'#ff6b6b');ctx.stroke();ctx.fillStyle='#fff';ctx.textAlign='center';ctx.font='bold 16px Arial';ctx.fillText(id,x,y+5);ctx.font='12px Arial';ctx.fillStyle='#aab9d7';let label='';if(s.active_g_id&&id[0]==='T')label='→ '+s.active_g_id;if(s.rssi_dbm!==null&&s.rssi_dbm!==undefined)label+='  '+s.rssi_dbm+' dBm';ctx.fillText(label,x,y+50);ctx.textAlign='left'}
}
function textUpdate(){const traceAge=state.trace?Date.now()/1000-(state.trace.received_at||0):999;const path=(state.trace&&traceAge<3.2&&state.trace.path)||[];document.getElementById('path').textContent=path.length?path.join('  →  '):(state.trace?'路由追踪已过期，等待新路径…':'尚未收到 Tt 自动路由追踪');let sw=[];for(const id of ['Tt','T1','T2','Tr']){const s=originStatus(id);if(s&&s.last_switch){const x=s.last_switch;sw.push(`${id}: ${x.from_g||'?'}→${x.to_g||'?'}  ${x.trigger_to_connected_ms??x.join_duration_ms} ms  ${x.reason}`)}}const g1=originStatus('G1')||{},bm=g1.branch_mode||'-',br=g1.branch_reason||'-';sw.push(`G1分支: ${bm}  ${br}`);document.getElementById('switch').textContent=sw.join('\n');let ns=[];for(const id of ['Tt','G1','T1','G2','T2','G3','T3','Tr']){const s=originStatus(id)||{},hc=healthClass(id),mark=hc==='good'?'●':(hc==='warn'?'▲':'○');const n=liveNode(id)||{},clock=n.clock_warning?` CLOCK_SKEW=${n.clock_skew_sec}s`:'';ns.push(`${mark} ${id.padEnd(2)}  ${String(s.link_state||'OFFLINE').padEnd(18)} DP=${dpState(id).padEnd(14)} ${s.active_g_id||'-'} RSSI=${s.rssi_dbm??'-'}${clock}`)}document.getElementById('nodes').textContent=ns.join('\n');let us=[];for(const id of ['Tt','G1','T1','G2','T2','G3','Tr']){const s=originStatus(id)||{};us.push(`${id}: RX=${s.business_rx||0} TX=${s.business_tx||0} DROP=${s.business_drops||0} MAX_GAP=${s.business_max_gap_ms??'-'}ms`)}document.getElementById('udp').textContent=us.join('\n');document.getElementById('headline').textContent=`实时刷新 200 ms ｜ 路由年龄 ${traceAge<999?traceAge.toFixed(2):'--'} s ｜ 绿=在线且数据面健康 黄=恢复/可疑 红=离线/数据面故障 ｜ ${new Date().toLocaleTimeString()}`}
async function poll(){try{const r=await fetch('/state?ts='+Date.now(),{cache:'no-store'});state=await r.json();draw();textUpdate()}catch(e){document.getElementById('headline').textContent='读取实时状态失败: '+e}setTimeout(poll,200)}
window.addEventListener('resize',resize);resize();poll();
</script></body></html>'''


def read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="SLB Mesh real-time topology viewer")
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--topology", default=DEFAULT_TOPOLOGY)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path == "/state":
                payload = read_json(args.state)
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers(); self.wfile.write(body)
        def log_message(self, fmt: str, *values: Any) -> None:
            return

    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    url = "http://%s:%d/" % ("127.0.0.1" if args.bind in ("0.0.0.0", "::") else args.bind, args.port)
    print("SLB topology viewer: %s" % url, flush=True)
    if not args.no_open and os.environ.get("DISPLAY"):
        def opener() -> None:
            try:
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        threading.Timer(0.5, opener).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
