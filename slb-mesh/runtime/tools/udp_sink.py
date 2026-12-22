#!/usr/bin/env python3
import argparse,socket,time,struct
p=argparse.ArgumentParser();p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=7000);p.add_argument('--seconds',type=float,default=15);a=p.parse_args()
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.bind((a.host,a.port));s.settimeout(.5);end=time.monotonic()+a.seconds;n=0;first=None;last=None;late=[]
while time.monotonic()<end:
  try:d,_=s.recvfrom(65535)
  except socket.timeout:continue
  n+=1
  if len(d)>=16:
    seq,ts=struct.unpack('!Qd',d[:16]);first=seq if first is None else first;last=seq;late.append((time.time()-ts)*1000)
loss=(last-first+1-n) if first is not None else 0
valid=[x for x in late if -50.0 <= x <= 10000.0]
oneway_valid=bool(late) and len(valid)==len(late)
print({'received':n,'sequence_loss_estimate':loss,'oneway_valid':oneway_valid,'avg_oneway_ms':sum(valid)/len(valid) if oneway_valid else None,'max_oneway_ms':max(valid) if oneway_valid else None,'clock_warning':None if oneway_valid or not late else 'sender/receiver clocks are not synchronized'})
