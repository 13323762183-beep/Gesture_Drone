"""Serial display only. Inference runs on AX7020; Windows Camera shows HDMI."""
import argparse
import sys
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT.parent/'AX7020_Gesture_Control_merged_20261103/python_deps'))
import serial

def stop_board(s):
    s.reset_input_buffer();s.write(b'\x03\r\n')
    deadline=time.monotonic()+4;reply=bytearray()
    while time.monotonic()<deadline:
        reply.extend(s.read(s.in_waiting or 1))
        if b'LIVE_STOPPED' in reply or b'sh-5.1# ' in reply:return True
    return False

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',default='COM11');parser.add_argument('--command-uart',choices=['-','/dev/ttyPS1'],help='-: display actions only; /dev/ttyPS1: transmit to WeAct');args=parser.parse_args()
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    print('AX7020 LIVE GESTURES | COM11 115200 | Ctrl+C: stop',flush=True)
    print('V = V sign; OPEN = open palm; FIST = fist; NONE = no recognized hand.',flush=True)
    print('Inference: AX7020 only. Video: Windows Camera / HDMI capture card.',flush=True)
    s=serial.Serial(port=None,baudrate=115200,timeout=.2,write_timeout=2);s.dtr=False;s.rts=False;s.port=args.port;s.open()
    try:
        if not stop_board(s):raise RuntimeError('Previous board process did not stop; refusing to start another sender')
        s.reset_input_buffer()
        command='/tmp/ncnn/tracking_bench /tmp/ncnn live 10 1'
        if args.command_uart is not None:command+=' 0 '+args.command_uart
        s.write((command+'\r\n').encode())
        with (ROOT/'results/camera_monitor.log').open('ab',buffering=0) as log:
            while True:
                line=s.readline()
                if not line:continue
                log.write(line)
                text=line.decode('utf-8',errors='replace').strip()
                if text.startswith(('[LIVE]','[COMMAND]','COMMAND_MODE','LIVE_SOURCE_READY','LIVE_CAMERA_ERROR','TRACK_ERROR','LIVE_STOPPED')):
                    print(text,flush=True)
                if text.startswith(('LIVE_CAMERA_ERROR','TRACK_ERROR')):raise RuntimeError('Board capture failed; see camera_monitor.log')
    except KeyboardInterrupt:
        print('\nStopping board inference...',flush=True)
    finally:
        if not stop_board(s):print('Stop not confirmed. If transmitting, use WeAct USB STOP.',flush=True)
        s.close()

if __name__=='__main__':main()
