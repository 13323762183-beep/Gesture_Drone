import os
"""Bootstrap one small helper into board tmpfs; large files use JTAG."""
import hashlib
from pathlib import Path
import sys,time
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'AX7020_Gesture_Control_merged_20261103/python_deps'))
import serial
path=Path(sys.argv[1]);data=path.read_bytes()
if len(data)>32768:raise ValueError('Only small bootstrap helpers are allowed')
s=serial.Serial(port=None,baudrate=115200,timeout=.1,write_timeout=5)
s.dtr=False;s.rts=False;s.port=os.environ.get('AX7020_PORT','COM11');s.open()
def drain(seconds):
    raw=bytearray();end=time.monotonic()+seconds
    while time.monotonic()<end:raw.extend(s.read(s.in_waiting or 1))
    return raw
try:
    s.write(b'stty -echo; : > /tmp/ramcopy\r\n');drain(.3)
    for offset in range(0,len(data),128):
        chunk=data[offset:offset+128]
        encoded=''.join('\\%03o'%byte for byte in chunk)
        s.write(("printf '"+encoded+"' >> /tmp/ramcopy\r\n").encode())
        drain(.1)
    s.write(b'chmod +x /tmp/ramcopy; sha256sum /tmp/ramcopy; stty echo\r\n')
    raw=drain(2)
    expected=hashlib.sha256(data).hexdigest()
    print(raw.decode(errors='replace').encode('ascii',errors='backslashreplace').decode())
    if expected.encode() not in raw:raise RuntimeError('Bootstrap checksum failed')
    print('BOOTSTRAP_CHECKSUM_PASS',len(data))
finally:s.close()
