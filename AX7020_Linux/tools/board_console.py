import os
import argparse
import sys
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent/'AX7020_Gesture_Control_merged_20261103/python_deps'))
import serial
parser=argparse.ArgumentParser()
parser.add_argument('command')
parser.add_argument('--seconds',type=float,default=5)
parser.add_argument('--until',help='Stop on an exact output line, ignoring echoed commands')
parser.add_argument('--log',type=Path,default=ROOT/'results/board_session.log')
args=parser.parse_args()
s=serial.Serial(port=None,baudrate=115200,timeout=.1)
s.dtr=False;s.rts=False;s.port=os.environ.get('AX7020_PORT','COM11');s.open()
try:
 s.write((args.command+'\r\n').encode())
 raw=bytearray();end=time.monotonic()+args.seconds
 while time.monotonic()<end:
  data=s.read(s.in_waiting or 1)
  if data:
   raw.extend(data)
   if args.until and any(line.strip()==args.until.encode() for line in raw.splitlines()):break
 print(raw.decode('utf-8',errors='replace').encode('ascii',errors='backslashreplace').decode())
 with args.log.open('ab') as f:f.write(raw)
finally:s.close()
