import os
import subprocess
import sys
import time
import argparse
from pathlib import Path

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root.parent/'AX7020_Gesture_Control_merged_20261103/python_deps'))
import serial

parser=argparse.ArgumentParser()
parser.add_argument('--script',type=Path,default=root/'boot/linux_jtag_probe.tcl')
parser.add_argument('--prefix',default='jtag')
args=parser.parse_args()
s=serial.Serial(port=None,baudrate=115200,timeout=.1)
s.dtr=False;s.rts=False;s.port=os.environ.get('AX7020_PORT','COM11');s.open()
raw=bytearray()
with (root/'results'/f'{args.prefix}_download.log').open('wb') as log:
 p=subprocess.Popen(['cmd','/c',os.environ.get('XILINX_XSCT',r'D:\Xilinx\SDK\2019.1\bin\xsct.bat'),str(args.script)],stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
 deadline=time.monotonic()+100
 try:
  while time.monotonic()<deadline:
   data=s.read(s.in_waiting or 1)
   if data:
    raw.extend(data)
    print(data.decode('utf-8',errors='replace'),end='',flush=True)
    if b'Hit any key' in raw[-300:]:s.write(b' ')
   if p.poll() is not None and p.returncode:
    print('JTAG_DOWNLOAD_FAILED',p.returncode,flush=True)
    break
   if b'Zynq>' in raw or b'ZynqMP>' in raw or b'zynq>' in raw or b'U-Boot>' in raw:
    break
 finally:
  s.close()
  (root/'results'/f'{args.prefix}_boot_uart.log').write_bytes(raw)
 print('\nJTAG_EXIT=',p.poll(),'UART_BYTES=',len(raw),flush=True)
print((root/'results'/f'{args.prefix}_download.log').read_text(errors='replace')[-6000:])
if not any(prompt in raw for prompt in (b'Zynq>',b'ZynqMP>',b'zynq>',b'U-Boot>')):
 raise RuntimeError('No U-Boot prompt; inspect the saved JTAG/UART logs')
