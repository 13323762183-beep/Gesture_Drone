"""Local AX7020/WeAct/drone panel. Existing inference and firmware stay authoritative."""
import codecs
from contextlib import contextmanager
import ctypes
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

HERE = Path(__file__).resolve().parent
FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
IMU_PARAMS = ("IMU_ROT_ROLL", "IMU_ROT_PITCH")
THROTTLE_NAMES = ("FLIGHT_TAKEOFF_THROTTLE", "FLIGHT_HOVER_THROTTLE", "FLIGHT_LAND_THROTTLE", "FLIGHT_THROTTLE_RATE")


def config_path(settings, key):
    value = Path(settings[key])
    return value.resolve() if value.is_absolute() else (HERE / value).resolve()


@contextmanager
def compilation_paths(bundle_root=None):
    """Old GCC exceeds MAX_PATH internally with ../ chains, even for existing headers."""
    if bundle_root is None:
        yield lambda path: str(path)
        return
    root = Path(bundle_root).resolve()
    drives = ctypes.windll.kernel32.GetLogicalDrives()
    letter = next((chr(i + 65) for i in range(25, 3, -1) if not drives & (1 << i)), None)
    if letter is None:
        raise RuntimeError("没有可用临时盘符；请释放一个盘符后再编译")
    subst = str(Path(os.environ['SystemRoot']) / 'System32/subst.exe')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run([subst, letter + ':', str(root)], capture_output=True, creationflags=flags)
    if result.returncode:
        raise RuntimeError("无法建立编译兼容路径")
    def mapped(path):
        return letter + ':\\' + str(Path(path).resolve().relative_to(root))
    try:
        yield mapped
    finally:
        # Remove only the temporary drive alias created above; no files are deleted.
        subprocess.run([subst, letter + ':', '/D'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)


def parse_fields(line):
    return dict(re.findall(r"\b([a-z_]+)=([A-Za-z0-9_]+)", line))


def enable_ready(status):
    try:
        return (status["wifi"] == "1" and status["hb"] == "1" and status["armed"] == "0"
                and status["configured"] == "1" and int(status["ax_age"]) < 350)
    except (KeyError, ValueError):
        return False


def throttle_values(values):
    result = tuple(float(x) for x in values)
    if len(result) != 4 or not all(math.isfinite(x) for x in result):
        raise ValueError("油门参数必须是有限数值")
    takeoff, hover, land, rate = result
    if not (0 <= land <= hover <= takeoff <= 100 and 0 < rate <= 100):
        raise ValueError("要求 0≤下降≤悬停≤上升≤100%，变化率须大于0且不超过100%/秒")
    return result


def landing_ms(seconds):
    value = float(seconds)
    if not math.isfinite(value) or not .1 <= value <= 60:
        raise ValueError("缓降时长须为0.1到60秒；立即锁机请使用STOP")
    return round(value * 1000)


def throttle_source(source, values, land_seconds):
    for name, value in zip(THROTTLE_NAMES, throttle_values(values)):
        pattern = r"(?m)^(#define\s+" + name + r"\s+)\S+.*$"
        suffix = " // normalized throttle per second" if name.endswith("RATE") else ""
        source, count = re.subn(pattern, lambda m: m[1] + f"{value / 100:.6f}f" + suffix, source)
        if count != 1:
            raise ValueError(f"配置项不是唯一值：{name}")
    duration = landing_ms(land_seconds)
    source, count = re.subn(r"(?m)^(#define\s+FLIGHT_LAND_MS\s+)\S+.*$", lambda m: m[1] + f"{duration}U", source)
    if count != 1:
        raise ValueError("配置项不是唯一值：FLIGHT_LAND_MS")
    return source


def imu_commands(values):
    result = []
    for name, text in zip(IMU_PARAMS, values):
        value = float(text)
        if not math.isfinite(value) or abs(value) > math.pi:
            raise ValueError("IMU补偿使用弧度，数值范围为 -π 到 π")
        result.append(f"p {name} {value:.7g}")
    if len(result) != 2:
        raise ValueError("需要读取并填写两项IMU补偿值")
    return result


def atomic_text(path, text):
    path = Path(path)
    temporary = path.with_name(path.name + ".panel.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


class SerialLink:
    """Exactly one owner per port; readers also keep a short buffer for acknowledgements."""
    def __init__(self, role, factory, callback):
        self.role, self.factory, self.callback = role, factory, callback
        self.handle = None
        self.thread = None
        self.condition = threading.Condition(threading.RLock())
        self.recent = ""

    @property
    def connected(self):
        return self.handle is not None

    def open(self, port):
        if self.connected:
            return
        handle = self.factory(port=None, baudrate=115200, timeout=.1, write_timeout=.5)
        handle.dtr, handle.rts, handle.port = self.role != "AX7020", False, port
        try:
            handle.open()
        except Exception:
            handle.close()
            raise
        self.handle = handle
        self.recent = ""
        self.thread = threading.Thread(target=self._reader, args=(handle,), daemon=True)
        self.thread.start()

    def _reader(self, handle):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending = ""
        try:
            while self.handle is handle:
                data = handle.read(handle.in_waiting or 1)
                if not data:
                    continue
                text = decoder.decode(data).replace("\r", "\n")
                with self.condition:
                    self.recent = (self.recent + text)[-16000:]
                    self.condition.notify_all()
                pending += text
                while "\n" in pending:
                    line, pending = pending.split("\n", 1)
                    if line.strip():
                        self.callback(self.role, line.strip())
                pending = pending[-16000:]
        except Exception as error:
            if self.handle is handle:
                self.callback(self.role, "串口读取失败：" + str(error))
        finally:
            with self.condition:
                if self.handle is handle:
                    self.handle = None
                self.condition.notify_all()
            handle.close()

    def send_bytes(self, data):
        with self.condition:
            if self.handle is None:
                raise RuntimeError(f"{self.role}串口尚未连接")
            self.handle.write(data)

    def send(self, command):
        if "\n" in command or "\r" in command:
            raise ValueError("每次仅发送一条命令")
        self.send_bytes((command + "\r\n").encode())

    def clear(self):
        with self.condition:
            self.recent = ""

    def wait_for(self, predicate, timeout):
        with self.condition:
            return self.condition.wait_for(lambda: predicate(self.recent), timeout)

    def close(self):
        with self.condition:
            handle, self.handle = self.handle, None
            self.condition.notify_all()
        if handle:
            handle.close()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(.5)


class Panel:
    def __init__(self, root, settings=None, serial_factory=None):
        self.root = root
        self.settings = settings or json.loads((HERE / "settings.json").read_text(encoding="utf-8"))
        self.project = config_path(self.settings, "project")
        sys.path.insert(0, str(config_path(self.settings, "serial_dependency")))
        import serial
        from serial.tools import list_ports
        self.list_ports = list_ports.comports
        self.events = queue.Queue()
        self.lock = threading.RLock()
        self.links = {name: SerialLink(name, serial_factory or serial.Serial, self.on_line)
                      for name in ("AX7020", "WeAct", "飞控")}
        self.status, self.status_at, self.mode = {}, 0, None
        self.imu_loaded = set()
        self.busy = False
        self.closing = False
        self.logger = logging.getLogger("gesture_panel." + str(id(self)))
        (HERE / "logs").mkdir(exist_ok=True)
        handler = RotatingFileHandler(HERE / "logs/session.log", maxBytes=2_000_000, backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        self.logger.addHandler(handler)
        self.logger.setLevel(logging.INFO)
        self.ports = {role: tk.StringVar(value=self.settings["ports"].get(role, "")) for role in self.links}
        self.port_boxes, self.link_labels = {}, {}
        self.maintenance = tk.BooleanVar(value=False)
        self.ps_live = tk.BooleanVar(value=False)
        self.activity = tk.StringVar(value="未连接；准备不会自动启用飞行")
        self.flight_status = tk.StringVar(value="无人机链路：未读取")
        self.gesture_status = tk.StringVar(value="手势：未启动")
        self.attitude = tk.StringVar(value="姿态：未读取（ps 单位：度）")
        self.imu_vars = {name: tk.StringVar() for name in IMU_PARAMS}
        self.oil_vars = [tk.StringVar(value=x) for x in ("27", "18", "15", "15")]
        self.land_seconds = tk.StringVar(value="3")
        self.build_ui()
        self.load_oil()
        self.refresh_ports()
        root.after(100, self.pump)
        root.after(1000, self.tick)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_ui(self):
        self.root.title("AX7020 手势无人机控制面板")
        self.root.geometry("1060x820")
        self.root.minsize(940, 760)
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)
        toolbar = ttk.Frame(outer)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="① 一键准备：连接＋识别预览＋相机", command=lambda: self.job(self.prepare, self.port_selection())).pack(side="left")
        ttk.Button(toolbar, text="打开摄像头预览", command=self.camera).pack(side="left", padx=8)
        ttk.Button(toolbar, text="刷新串口", command=self.refresh_ports).pack(side="left")
        ttk.Button(toolbar, text="初始化 AX7020", command=lambda: self.job(self.initialize_ax, self.maintenance.get(), self.port_selection())).pack(side="right")
        ports_frame = ttk.LabelFrame(outer, text="串口连接（请关闭 Mixly 和旧串口监视器）", padding=8)
        ports_frame.pack(fill="x", pady=8)
        for row, role in enumerate(self.links):
            ttk.Label(ports_frame, text=role, width=10).grid(row=row, column=0, sticky="w", pady=3)
            box = ttk.Combobox(ports_frame, textvariable=self.ports[role], width=12, state="readonly")
            box.grid(row=row, column=1)
            self.port_boxes[role] = box
            ttk.Button(ports_frame, text="连接", command=lambda r=role: self.job(self.connect, r, self.port_selection())).grid(row=row, column=2, padx=5)
            ttk.Button(ports_frame, text="断开", command=lambda r=role: self.job(self.disconnect, r)).grid(row=row, column=3)
            label = ttk.Label(ports_frame, text="未连接")
            label.grid(row=row, column=4, sticky="w", padx=12)
            self.link_labels[role] = label
        self.port_description = ttk.Label(ports_frame, text="", wraplength=830)
        self.port_description.grid(row=3, column=0, columnspan=5, sticky="w", pady=(6, 0))
        command = ttk.LabelFrame(outer, text="手势控制", padding=8)
        command.pack(fill="x")
        ttk.Label(command, textvariable=self.flight_status).pack(anchor="w")
        ttk.Label(command, textvariable=self.gesture_status).pack(anchor="w", pady=4)
        buttons = ttk.Frame(command)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="STATUS", command=lambda: self.job(self.weact_status)).pack(side="left")
        ttk.Button(buttons, text="② ENABLE / 启用手势控制", command=lambda: self.job(self.enable_control, self.port_selection())).pack(side="left", padx=8)
        ttk.Button(buttons, text="缓降 LAND", command=lambda: self.immediate("LAND")).pack(side="left")
        tk.Button(buttons, text="STOP 急停 / 锁机", bg="#b42318", fg="white", command=lambda: self.immediate("STOP")).pack(side="right")
        ttk.Button(buttons, text="停止识别", command=lambda: self.job(self.stop_ax)).pack(side="right", padx=8)
        ttk.Label(command, text="V：上升；张掌：悬停/移动；握拳：缓降。无手 STOP ≠ 锁机。停止识别可能触发原失联锁机。", wraplength=970).pack(anchor="w", pady=(6, 0))
        maintenance = ttk.Frame(outer)
        maintenance.pack(fill="x", pady=8)
        ttk.Checkbutton(maintenance, text="维护操作：我已断开无人机电池（初始化、烧录、写姿态参数前勾选）", variable=self.maintenance).pack(anchor="w")
        notebook = ttk.Notebook(outer)
        notebook.pack(fill="x")
        oil = ttk.Frame(notebook, padding=10)
        imu = ttk.Frame(notebook, padding=10)
        notebook.add(oil, text="油门调参 / 烧录 WeAct")
        notebook.add(imu, text="飞控姿态 / IMU 在线调参")
        for i, text in enumerate(("上升 %", "悬停 %", "下降 %", "变化率 %/秒")):
            ttk.Label(oil, text=text).grid(row=0, column=i * 2, padx=(0, 4))
            ttk.Entry(oil, textvariable=self.oil_vars[i], width=8).grid(row=0, column=i * 2 + 1, padx=(0, 12))
        ttk.Label(oil, text="缓降时长 秒").grid(row=1, column=0, sticky="w", pady=10)
        ttk.Spinbox(oil, textvariable=self.land_seconds, from_=.1, to=60, increment=.5, width=8).grid(row=1, column=1, sticky="w")
        ttk.Button(oil, text="编译并烧录 WeAct", command=lambda: self.job(self.flash_weact, [v.get() for v in self.oil_vars], self.land_seconds.get(), self.maintenance.get(), self.port_selection())).grid(row=1, column=2, columnspan=4, sticky="w", padx=8, pady=10)
        ttk.Label(oil, text="缓降时长从进入LAND起算，结束后锁机。所有编辑值均须编译烧录后生效；不会自动ENABLE。", wraplength=900).grid(row=2, column=0, columnspan=8, sticky="w")
        ttk.Label(imu, textvariable=self.attitude).grid(row=0, column=0, columnspan=5, sticky="w")
        for row, name in enumerate(IMU_PARAMS, 1):
            ttk.Label(imu, text=name + "（弧度）").grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(imu, textvariable=self.imu_vars[name], width=14).grid(row=row, column=1)
            ttk.Button(imu, text="−0.005", command=lambda n=name: self.bump(n, -.005)).grid(row=row, column=2, padx=3)
            ttk.Button(imu, text="+0.005", command=lambda n=name: self.bump(n, .005)).grid(row=row, column=3)
        row = ttk.Frame(imu)
        row.grid(row=3, column=0, columnspan=6, sticky="w", pady=6)
        ttk.Button(row, text="读取两项参数 + ps", command=lambda: self.job(self.read_imu)).pack(side="left")
        ttk.Button(row, text="应用编辑值", command=lambda: self.job(self.write_imu, [self.imu_vars[n].get() for n in IMU_PARAMS], self.maintenance.get())).pack(side="left", padx=8)
        ttk.Button(row, text="ps", command=lambda: self.job(self.drone_command, "ps")).pack(side="left")
        ttk.Checkbutton(row, text="连续查看 ps", variable=self.ps_live).pack(side="left", padx=8)
        ttk.Label(imu, text="飞控 USB 直连电脑，选择飞控自己的串口。修改自动保存；不发送 preset，不自动计算正负补偿。", wraplength=920).grid(row=4, column=0, columnspan=6, sticky="w")
        ttk.Label(outer, textvariable=self.activity, foreground="#176b43").pack(anchor="w", pady=6)
        log_frame = ttk.Frame(outer)
        log_frame.pack(fill="both", expand=True)
        self.text = tk.Text(log_frame, height=8, state="disabled", font=("Consolas", 9), wrap="word")
        scroll = ttk.Scrollbar(log_frame, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)

    def load_oil(self):
        try:
            source = (config_path(self.settings, "weact_sketch") / "flight_config.h").read_text(encoding="utf-8")
            values = [100 * float(re.search(r"#define\s+" + n + r"\s+(" + FLOAT + r")f?", source)[1]) for n in THROTTLE_NAMES]
            duration = int(re.search(r"#define\s+FLIGHT_LAND_MS\s+(\d+)U?\b", source)[1])
            for variable, value in zip(self.oil_vars, values):
                variable.set(f"{value:g}")
            self.land_seconds.set(f"{duration / 1000:g}")
        except (OSError, TypeError, ValueError):
            self.emit("面板", "无法读取本地配置，暂用27/18/15/15，缓降3秒；请检查工程路径")

    def emit(self, role, line):
        self.logger.info("[%s] %s", role, line)
        self.events.put(("line", role, line))

    def on_line(self, role, line):
        with self.lock:
            if role == "WeAct" and line.startswith("state="):
                self.status.update(parse_fields(line))
                self.status_at = time.monotonic()
            elif role == "WeAct" and line.startswith("session="):
                self.status.update(parse_fields(line))
            elif role == "AX7020":
                if "output=UART" in line or "COMMAND_MODE UART" in line:
                    self.mode = "control"
                elif "output=DRY_RUN" in line or "COMMAND_MODE DRY_RUN" in line:
                    self.mode = "preview"
                elif line.startswith("LIVE_STOPPED"):
                    self.mode = None
        self.emit(role, line)

    def pump(self):
        for _ in range(200):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "close":
                self.closing = True
                self.root.destroy()
                return
            if event[0] == "maintenance_off":
                self.maintenance.set(False)
                continue
            if event[0] == "done":
                self.busy = False
                self.activity.set(event[1])
                continue
            _, role, line = event
            if role == "飞控":
                match = re.fullmatch(r"(IMU_ROT_ROLL|IMU_ROT_PITCH)\s*=\s*(" + FLOAT + r")", line)
                if match:
                    self.imu_vars[match[1]].set(match[2])
                    self.imu_loaded.add(match[1])
                if line.startswith("roll:"):
                    self.attitude.set(line + "（度）")
            if role == "AX7020" and line.startswith(("[LIVE]", "[COMMAND]")):
                self.gesture_status.set(line)
            self.text.configure(state="normal")
            self.text.insert("end", f"[{role}] {line}\n")
            if int(self.text.index("end-1c").split(".")[0]) > 1200:
                self.text.delete("1.0", "201.0")
            self.text.see("end")
            self.text.configure(state="disabled")
        with self.lock:
            status = dict(self.status)
            age = time.monotonic() - self.status_at
        if status:
            self.flight_status.set("  ".join(f"{k}={status.get(k, '?')}" for k in ("state", "wifi", "hb", "armed", "action", "ax_age")) + ("  [状态已过期]" if age > 3 else ""))
        for role, label in self.link_labels.items():
            label.configure(text="已连接" if self.links[role].connected else "未连接")
        if not self.closing:
            self.root.after(100, self.pump)

    def job(self, function, *args):
        if self.busy:
            self.emit("面板", "请等待当前任务完成；急停按钮仍可直接使用")
            return
        self.busy = True
        self.activity.set("处理中……")
        def run():
            try:
                function(*args)
                self.events.put(("done", "完成"))
            except Exception as error:
                self.emit("错误", str(error))
                self.events.put(("done", "操作未完成：" + str(error)))
        threading.Thread(target=run, daemon=True).start()

    def port_selection(self):
        return {role: value.get() for role, value in self.ports.items()}

    def validate_selection(self, selection):
        ports = [p for p in selection.values() if p]
        if len(set(ports)) != len(ports):
            raise ValueError("三个设备不能选择同一个串口")
        for role, link in self.links.items():
            if link.connected and link.handle.port != selection[role]:
                raise ValueError("更换" + role + "端口前先点击断开")

    def refresh_ports(self):
        ports = list(self.list_ports())
        values = [p.device for p in ports]
        for box in self.port_boxes.values():
            box.configure(values=values)
        self.port_description.configure(text="；".join(f"{p.device}: {p.description}" for p in ports) or "未检测到串口")

    def connect(self, role, selection=None):
        selection = selection or self.settings["ports"]
        self.validate_selection(selection)
        port = selection[role]
        if not port:
            raise ValueError("请选择" + role + "串口")
        if any(port == p for r, p in selection.items() if r != role):
            raise ValueError("三个设备不能选择同一个串口")
        if self.links[role].connected:
            return
        try:
            self.links[role].open(port)
        except Exception as error:
            raise RuntimeError(f"{role}/{port}无法连接；请关闭占用它的Mixly或旧监视器。{error}") from error
        self.settings["ports"].update(selection)
        atomic_text(HERE / "settings.json", json.dumps(self.settings, ensure_ascii=False, indent=2))
        self.emit(role, "已连接 " + port)
        if role == "WeAct":
            self.weact_status()
        if role == "飞控":
            self.imu_loaded.clear()

    def disconnect(self, role):
        if role == "AX7020" and self.mode is not None:
            self.stop_ax()
        self.links[role].close()
        if role == "飞控":
            self.imu_loaded.clear()
        self.emit(role, "已断开")

    def weact_status(self):
        link = self.links["WeAct"]
        link.clear()
        link.send("STATUS")
        if not link.wait_for(lambda s: re.search(r"state=[^\n]*configured=\d+\n", s) is not None, 2):
            raise RuntimeError("WeAct未回复STATUS；请确认端口和USB连接")
        with self.lock:
            state = parse_fields(link.recent)
            self.status.update(state)
            self.status_at = time.monotonic()
            return state

    def assert_disarmed(self):
        state = self.weact_status()
        if state.get("armed") != "0":
            raise RuntimeError("当前无人机已解锁，先落地停机再切换或停止识别")

    def stop_ax(self, force=False):
        link = self.links["AX7020"]
        if not link.connected:
            return
        if self.mode == "control" and not force:
            self.assert_disarmed()
        link.clear()
        link.send_bytes(b"\x03\r\n")
        if not link.wait_for(lambda s: "LIVE_STOPPED" in s or "sh-5.1# " in s, 4):
            raise RuntimeError("AX7020未确认退出；请勿直接重开第二个发送器")
        with self.lock:
            self.mode = None

    def start_ax(self, control=False):
        self.stop_ax()
        link = self.links["AX7020"]
        link.clear()
        link.send("test -x /tmp/ncnn/tracking_bench && echo PANEL_READY || echo PANEL_MISSING")
        if not link.wait_for(lambda s: "\nPANEL_READY\n" in s, 3):
            raise RuntimeError("板端程序尚未就绪；断开无人机电池后点击初始化AX7020")
        link.clear()
        link.send("/tmp/ncnn/tracking_bench /tmp/ncnn live 10 1 0 " + ("/dev/ttyPS1" if control else "-"))
        if not link.wait_for(lambda s: "[COMMAND]" in s or "TRACK_ERROR" in s, 8):
            raise RuntimeError("未收到识别结果；查看下方日志")
        if "TRACK_ERROR" in link.recent:
            raise RuntimeError("识别启动失败；查看下方日志")
        with self.lock:
            self.mode = "control" if control else "preview"
        self.emit("面板", "已启动" + ("手势控制发送" if control else "命令预览；不会发送到WeAct"))

    def camera(self):
        try:
            os.startfile("microsoft.windows.camera:")
        except OSError as error:
            self.emit("错误", "无法打开Windows相机：" + str(error))

    def prepare(self, selection):
        self.connect("WeAct", selection)
        self.assert_disarmed()
        self.links["WeAct"].send("RELEASE")
        self.connect("AX7020", selection)
        self.start_ax(False)
        self.camera()
        self.emit("面板", "准备完成。接好无人机后点击ENABLE，面板会切换到实际命令发送。")

    def enable_control(self, selection):
        self.connect("WeAct", selection)
        state = self.weact_status()
        if state.get("hb") != "1" or state.get("armed") != "0":
            raise RuntimeError("需要无人机心跳hb=1且armed=0；检查电池/WiFi")
        self.links["WeAct"].send("RELEASE")
        self.connect("AX7020", selection)
        self.start_ax(True)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if enable_ready(self.weact_status()):
                link = self.links["WeAct"]
                link.clear()
                link.send("ENABLE")
                if not link.wait_for(lambda s: "[SESSION] enabled" in s or "[REFUSED] need fresh AX7020 and disarmed drone heartbeat" in s, 2):
                    raise RuntimeError("未收到ENABLE确认；不要开始起飞")
                if "[SESSION] enabled" not in link.recent:
                    raise RuntimeError("WeAct拒绝ENABLE，查看日志")
                self.events.put(("maintenance_off",))
                self.emit("面板", "ENABLE成功；先移开手，再做V。")
                return
            time.sleep(.2)
        raise RuntimeError("AX命令新鲜度未满足350ms门限；没有发送ENABLE")

    def immediate(self, command):
        try:
            self.links["WeAct"].send(command)
            self.emit("发送", command)
        except Exception as error:
            self.emit("错误", str(error))

    def drone_command(self, command):
        self.links["飞控"].send(command)

    def read_imu(self):
        for command in ("p IMU_ROT_ROLL", "p IMU_ROT_PITCH", "ps"):
            self.drone_command(command)
            time.sleep(.08)

    def bump(self, name, delta):
        try:
            self.imu_vars[name].set(f"{float(self.imu_vars[name].get()) + delta:.7g}")
        except ValueError:
            self.emit("错误", "先读取当前参数，再编辑")

    def write_imu(self, values, maintenance):
        self.require_maintenance(maintenance)
        if self.imu_loaded != set(IMU_PARAMS):
            raise RuntimeError("请先读取飞控的两项当前值，避免覆盖原有补偿")
        for command in imu_commands(values):
            self.drone_command(command)
            time.sleep(.1)
        time.sleep(1.2)
        self.read_imu()

    def run_process(self, args, env=None):
        self.emit("任务", Path(str(args[0])).name + " " + " ".join(str(x) for x in args[1:3]))
        process = subprocess.Popen([str(x) for x in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines, progress, verified = [], -1, 0
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            lines.append(line)
            if "Hash of data verified." in line:
                verified += 1
            if len(lines) > 200:
                lines.pop(0)
            match = re.search(r"Writing.*\((\d+)\s*%\)", line)
            if match:
                value = int(match[1]) // 10
                if value == progress:
                    self.logger.info("[编译/烧录] %s", line)
                    continue
                progress = value
            self.emit("编译/烧录", line)
        if process.wait():
            raise RuntimeError("外部工具执行失败：" + " / ".join(lines[-4:]))
        return verified

    def require_maintenance(self, maintenance):
        if not maintenance:
            raise RuntimeError("先断开无人机电池，并勾选维护操作")
        if self.links["WeAct"].connected:
            self.assert_disarmed()

    def initialize_ax(self, maintenance, selection):
        self.require_maintenance(maintenance)
        self.validate_selection(selection)
        self.settings["ports"].update(selection)
        if self.links["WeAct"].connected:
            self.links["WeAct"].send("RELEASE")
        try:
            self.stop_ax(force=True)
        except RuntimeError as error:
            self.emit("面板", "AX未响应，将通过JTAG重新初始化：" + str(error))
        self.links["AX7020"].close()
        env = dict(os.environ, AX7020_PORT=selection["AX7020"])
        if "xsct" in self.settings:
            for key in list(env):
                if key.startswith(("RDI_", "_RDI_", "XILINX_")):
                    env.pop(key)
            xsct = config_path(self.settings, "xsct")
            env["XILINX_XSCT"] = str(xsct)
            env["XILINX_SDK"] = str(xsct.parent.parent)
            if "hw_server" in self.settings:
                env["XILINX_HW_SERVER"] = str(config_path(self.settings, "hw_server"))
        self.run_process([sys.executable, "-u", "-B", self.project / "tools/start_live_camera.py", "--setup-only"], env=env)
        self.connect("AX7020")
        self.emit("面板", "AX7020初始化完成；可点击一键准备")

    def compile_weact(self, sketch, build):
        bundle = config_path(self.settings, "bundle_root") if "bundle_root" in self.settings else None
        with compilation_paths(bundle) as mapped:
            env = dict(os.environ)
            if "arduino_data" in self.settings:
                data = config_path(self.settings, "arduino_data")
                cli_config = {"directories": {"data": mapped(data), "downloads": mapped(data.parent / "staging"),
                                             "user": mapped(data.parent / "Arduino")},
                              "metrics": {"enabled": False}, "updater": {"enable_notification": False}}
                config_path(self.settings, "arduino_config").parent.mkdir(parents=True, exist_ok=True)
                for name in ("staging", "Arduino"):
                    (data.parent / name).mkdir(parents=True, exist_ok=True)
                atomic_text(config_path(self.settings, "arduino_config"), json.dumps(cli_config, indent=2))
                env['ARDUINO_DIRECTORIES_DATA'] = mapped(data)
                env['ARDUINO_DIRECTORIES_USER'] = mapped(data.parent / 'Arduino')
            if bundle is not None:
                temporary = bundle / 'cache/tmp'
                temporary.mkdir(parents=True, exist_ok=True)
                env['TMP'] = env['TEMP'] = mapped(temporary)
            self.run_process([mapped(config_path(self.settings, "arduino_cli")), "--config-file", mapped(config_path(self.settings, "arduino_config")), "compile",
                              "--fqbn", "esp32:esp32:esp32c3:CDCOnBoot=cdc", "--build-path", mapped(build), mapped(sketch)], env=env)

    def flash_weact(self, values, land_seconds, maintenance, selection):
        values = throttle_values(values)
        duration = landing_ms(land_seconds)
        self.require_maintenance(maintenance)
        self.validate_selection(selection)
        self.settings["ports"].update(selection)
        self.stop_ax(force=True)
        self.links["WeAct"].close()
        sketch = config_path(self.settings, "weact_sketch")
        config = sketch / "flight_config.h"
        source = throttle_source(config.read_text(encoding="utf-8"), values, land_seconds)
        atomic_text(config, source)
        build = self.project / "build_support/weact_low_throttle"
        profile_path = self.project / "results/weact_throttle_profile.json"
        profile = {"target_percent": dict(zip(("takeoff", "hover", "land"), values[:3])),
                   "ramp_percent_per_second": values[3], "land_duration_ms": duration, "compiled": False, "uploaded": False,
                   "config_path": str(config), "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest()}
        atomic_text(profile_path, json.dumps(profile, indent=2))
        self.compile_weact(sketch, build)
        binary = build / "GestureFlightBridge.ino.bin"
        profile.update(compiled=True, firmware_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
        atomic_text(profile_path, json.dumps(profile, indent=2))
        port = self.settings["ports"]["WeAct"]
        common = [config_path(self.settings, "esptool"), "--chip", "esp32c3", "--port", port, "--baud", "115200", "--no-stub"]
        verified = self.run_process(common + ["--before", "default_reset", "--after", "no_reset", "write_flash", "--flash_mode", "dio",
                                  "--flash_freq", "80m", "--flash_size", "4MB", "0x0", build / "GestureFlightBridge.ino.bootloader.bin",
                                  "0x8000", build / "GestureFlightBridge.ino.partitions.bin", "0xe000", config_path(self.settings, "boot_app0"), "0x10000", binary])
        if verified != 4:
            raise RuntimeError("没有收到全部四段Flash校验成功信息，不能确认烧录完成")
        profile.update(uploaded=True, upload_method="ROM --no-stub", boot_status_confirmed=False)
        atomic_text(profile_path, json.dumps(profile, indent=2))
        self.run_process(common + ["--before", "no_reset", "--after", "no_reset", "run"])
        time.sleep(.5)
        self.connect("WeAct")
        self.weact_status()
        profile["boot_status_confirmed"] = True
        atomic_text(profile_path, json.dumps(profile, indent=2))
        self.emit("面板", "烧录及启动确认完成；识别保持停止，不自动ENABLE")

    def tick(self):
        if not self.busy and self.links["WeAct"].connected:
            try:
                self.links["WeAct"].send("STATUS")
            except Exception as error:
                self.emit("错误", str(error))
        if not self.busy and self.ps_live.get() and self.links["飞控"].connected:
            try:
                self.drone_command("ps")
            except Exception as error:
                self.emit("错误", str(error))
        if not self.closing:
            self.root.after(1000, self.tick)

    def on_close(self):
        if self.busy:
            messagebox.showinfo("任务进行中", "请等待当前任务完成后再关闭面板")
            return
        if self.mode == "control":
            with self.lock:
                disarmed = self.status.get("armed") == "0" and time.monotonic() - self.status_at < 3
            if self.status.get("armed") == "1" or (not disarmed and not self.maintenance.get()):
                messagebox.showwarning("请先落地停机", "停止识别会触发原失联锁机。请先用握拳缓降落地，或必要时使用STOP急停，再关闭面板。")
                return
        self.busy = True
        def finish():
            try:
                if self.mode is not None:
                    self.stop_ax(force=True)
            except Exception as error:
                self.emit("错误", "未确认AX退出：" + str(error))
                self.events.put(("done", "关闭未完成，请检查AX7020连接"))
                return
            for link in self.links.values():
                link.close()
            self.events.put(("close",))
        threading.Thread(target=finish, daemon=True).start()


def main():
    root = tk.Tk()
    Panel(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        messagebox.showerror("控制面板启动失败", str(error))
        raise
