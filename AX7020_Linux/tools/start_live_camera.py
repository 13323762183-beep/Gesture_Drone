"""Reuse compiled camera hardware setup, RAM Linux and the existing gesture model."""
import argparse
import hashlib
import os
import subprocess
import sys
import tarfile
import socket
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
XSCT=os.environ.get('XILINX_XSCT',r'D:\Xilinx\SDK\2019.1\bin\xsct.bat')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--setup-only',action='store_true');args=parser.parse_args()
    required=['deploy/camera_bootstrap.elf','deploy/ncnn/tracking_bench','boot/image.ub','boot/uboot.bin','boot/system.dtb','build_support/ramcopy']
    for file in required:
        if not (ROOT/file).is_file():raise FileNotFoundError(ROOT/file)
    log=(ROOT/'results/camera_setup.log').open('w',encoding='utf-8')
    def run(command):
        result=subprocess.run([str(x) for x in command],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),text=True,encoding='utf-8',errors='replace')
        log.write(result.stdout);log.flush()
        if result.returncode:raise RuntimeError(result.stdout[-3000:])
        return result.stdout
    def python(file,*params):return run([sys.executable,'-B',ROOT/file,*params])
    def console(command,seconds=2,until=None):
        params=[command,'--seconds',str(seconds),'--log',ROOT/'results/camera_live_session.log']
        if until:params.extend(['--until',until])
        return python('tools/board_console.py',*params)
    try:
        print('[1/4] Camera/HDMI initialization and RAM Linux boot...',flush=True)
        if os.environ.get('XILINX_HW_SERVER'):
            def server_ready():
                try:
                    with socket.create_connection(('127.0.0.1',3121),timeout=.3):return True
                except OSError:return False
            if not server_ready():
                with (ROOT/'results/hw_server.log').open('wb') as server_log:
                    subprocess.Popen(['cmd','/d','/c',os.environ['XILINX_HW_SERVER'],'-s','tcp::3121'],stdout=server_log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                deadline=time.monotonic()+8
                while not server_ready():
                    if time.monotonic()>deadline:raise RuntimeError('Bundled hw_server did not start; inspect results/hw_server.log')
                    time.sleep(.2)
        python('tools/prepare_camera_dtb.py')
        python('boot/capture_jtag_boot.py','--script',ROOT/'boot/camera_linux_jtag.tcl','--prefix','camera_jtag')
        console('setenv bootargs console=ttyPS0,115200 rdinit=/bin/sh mem=768M cma=64M clk_ignore_unused; bootm 0x10000000 - 0x00100000',12)
        state=console('mount -t proc proc /proc; mount -t sysfs sysfs /sys; mount -t devtmpfs devtmpfs /dev; mount -t tmpfs tmpfs /tmp; cat /proc/cmdline; cat /proc/iomem | head -4')
        if 'mem=768M' not in state or '00000000-2fffffff : System RAM' not in state:raise RuntimeError('Cannot verify reserved RAM; stopping before JTAG transfer')
        print('[2/4] Reusing existing models and binary...',flush=True)
        python('tools/send_serial_file.py',ROOT/'build_support/ramcopy')
        package=ROOT/'build_support/camera-live.tar.gz'
        files=[ROOT/'deploy/ncnn/tracking_bench',ROOT/'models/palm_detection_mediapipe_2023feb.onnx',ROOT/'deploy/ncnn/handpose_estimation_mediapipe_2023feb.ncnn.param',ROOT/'deploy/ncnn/handpose_estimation_mediapipe_2023feb.ncnn.bin']
        with tarfile.open(package,'w:gz',compresslevel=1) as tar:
            for file in files:tar.add(file,arcname=file.name)
        result=run(['cmd','/c',XSCT,ROOT/'boot/jtag_transfer.tcl',package])
        if 'TRANSFER_READY_AT_0x38000000' not in result:raise RuntimeError(result[-2000:])
        data=console(f'/tmp/ramcopy 0x38000000 {package.stat().st_size} /tmp/camera-live.tar.gz; sha256sum /tmp/camera-live.tar.gz; mkdir -p /tmp/ncnn; tar -xzf /tmp/camera-live.tar.gz -C /tmp/ncnn; chmod +x /tmp/ncnn/tracking_bench',3)
        if hashlib.sha256(package.read_bytes()).hexdigest() not in data:raise RuntimeError('Board package checksum mismatch')
        print('[3/4] Checking three live camera frames...',flush=True)
        result=console('/tmp/ncnn/tracking_bench /tmp/ncnn live 10 1 3; echo LIVE_RC=$?; echo LIVE_CHECK_DONE',20,'LIVE_CHECK_DONE')
        if result.count('[LIVE]')!=3 or 'LIVE_RC=0' not in result:raise RuntimeError(result[-3000:])
        print(result,flush=True)
        print('[4/4] Ready. Windows Camera shows HDMI; serial shows board inference.',flush=True)
        if not args.setup_only:
            os.startfile('microsoft.windows.camera:')
            subprocess.call([sys.executable,'-u','-B',str(ROOT/'tools/live_monitor.py')])
    finally:log.close()

if __name__=='__main__':main()
