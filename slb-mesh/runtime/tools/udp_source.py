#!/usr/bin/env python3
import argparse
import socket
import struct
import time

p=argparse.ArgumentParser()
p.add_argument('--host',default='127.0.0.1')
p.add_argument('--port',type=int,default=7001)
p.add_argument('--pps',type=float,default=100)
p.add_argument('--size',type=int,default=1200)
p.add_argument('--seconds',type=float,default=10)
a=p.parse_args()
if a.pps <= 0 or a.seconds <= 0 or a.size < 16:
    raise SystemExit('pps/seconds must be >0 and size must be >=16')

s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
interval=1.0/a.pps
start=time.monotonic()
end=start+a.seconds
seq=0
while True:
    target=start+seq*interval
    if target >= end:
        break
    wait=target-time.monotonic()
    if wait > 0.001:
        time.sleep(wait-0.0005)
    while time.monotonic() < target:
        pass
    body=struct.pack('!Qd',seq,time.time())+bytes(a.size-16)
    s.sendto(body,(a.host,a.port))
    seq+=1
elapsed=time.monotonic()-start
print('sent %d elapsed=%.3fs actual_pps=%.2f payload_mbps=%.3f' %
      (seq,elapsed,seq/elapsed,seq*a.size*8/elapsed/1e6))
