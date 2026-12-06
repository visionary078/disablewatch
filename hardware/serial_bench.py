"""Read-only USB serial bridge for the glasses hardware bench. Never flashes devices."""
import json
import re
import threading
import time
import uuid


class SerialManager:
    def __init__(self, server):
        self.server = server
        self.lock = threading.Lock()
        self.control_lock = threading.Lock()
        self.workers = {}
        self.info = {r: {"port": "", "connected": False, "error": "未选择串口", "last_line": "", "lines": []} for r in ("touch", "tof")}

    @staticmethod
    def ports():
        try:
            from serial.tools import list_ports
            return [{"port": p.device, "description": p.description} for p in list_ports.comports()]
        except ImportError:
            return []

    def snapshot(self):
        with self.lock:
            return {role: dict(info, lines=list(info["lines"])) for role, info in self.info.items()}

    def configure(self, role, port):
        with self.control_lock:
            self._configure(role, port)

    def _configure(self, role, port):
        if role not in self.info:
            raise ValueError("模块必须为 touch 或 tof")
        if port and port not in {p["port"] for p in self.ports()}:
            raise ValueError("串口不存在，请刷新串口列表")
        with self.lock:
            if port and any(r != role and i["port"] == port for r, i in self.info.items()):
                raise ValueError("两个模块不能占用同一个串口")
            old = self.workers.pop(role, None)
        if old:
            old[0].set()
            old[1].join(timeout=2)
        with self.lock:
            self.info[role] = {"port": port, "connected": False, "error": "等待连接" if port else "已断开", "last_line": "", "lines": []}
        with self.server.lock:
            if role == "tof": self.server.tof_at = None; self.server.tof_quality_at = None
            else: self.server.button_at = None
        if port:
            stop = threading.Event()
            worker = threading.Thread(target=self._read, args=(role, port, stop), daemon=True)
            with self.lock: self.workers[role] = (stop, worker)
            worker.start()

    def close(self):
        with self.lock: workers = list(self.workers.values()); self.workers.clear()
        for stop, _ in workers: stop.set()
        for _, worker in workers: worker.join(timeout=2)

    def _read(self, role, port, stop):
        try:
            import serial
        except ImportError:
            with self.lock: self.info[role]["error"] = "缺少 pyserial，请安装后重启"
            return
        while not stop.is_set():
            try:
                device = serial.Serial(port=None, baudrate=115200, timeout=0.3)
                device.dtr = False; device.rts = False; device.port = port
                with device:
                    device.open() if not device.is_open else None
                    boot = "usb-" + uuid.uuid4().hex
                    with self.lock: self.info[role].update(connected=True, error="")
                    pending = b""
                    while not stop.is_set():
                        data = device.read(min(max(device.in_waiting, 1), 8192))
                        if not data: continue
                        pending += data
                        while b"\n" in pending:
                            line, pending = pending.split(b"\n", 1)
                            self.ingest(role, line.decode("utf-8", errors="replace").strip(), boot)
                        if len(pending) > 8192: pending = b""
            except (serial.SerialException, OSError) as exc:
                with self.lock: self.info[role].update(connected=False, error=str(exc))
                with self.server.lock:
                    if role == "tof": self.server.tof_at = None; self.server.tof_quality_at = None
                    else: self.server.button_at = None
                stop.wait(2)
        with self.lock: self.info[role]["connected"] = False

    def ingest(self, role, line, boot="usb"):
        if not line: return
        # Existing range firmware scans surrounding SSIDs; omit unrelated network names.
        if re.search(r" ch\d+ -?\d+ dBm$", line): return
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            info = self.info[role]
            info["last_line"] = line[:500]
            info["lines"].append(f"{stamp} {line[:500]}")
            info["lines"] = info["lines"][-60:]
        now = time.monotonic()
        try: event = json.loads(line)
        except ValueError: event = None
        if role == "tof":
            mm = None
            if isinstance(event, dict) and event.get("type") == "tof":
                if event.get("valid") is True and type(event.get("mm")) is int: mm = event["mm"]
                with self.server.lock:
                    self.server.tof_quality = event
                    self.server.tof_quality_at = now
                    if event.get("valid") is not True: self.server.tof_at = None
            else:
                match = re.search(r"(?<![\d.\-])(\d{1,4})\s*mm\b", line)
                if match: mm = int(match[1])
            if mm is not None and 1 <= mm <= 8000:
                with self.server.lock:
                    self.server.tof_mm = mm; self.server.tof_at = now
                    self.server.tof_quality_at = now
                    self.server.tof_source = "USB " + self.info[role]["port"]
                    self.server.tof_samples.append({"at": now, "mm": mm})
            if any(s in line for s in ("初始化失败", "启动失败", "读数失败", "init error", "I2C_NO_ACK", "invalid header")):
                with self.server.lock: self.server.tof_at = None; self.server.tof_error = line[:200]
            elif mm is not None:
                with self.server.lock: self.server.tof_error = ""
            return
        with self.server.lock:
            b = self.server.button or {"boot_id": boot, "seq": 0, "pressed": False, "presses": 0}
            if b["boot_id"] != boot: b = {"boot_id": boot, "seq": 0, "pressed": False, "presses": 0}
            understood = False
            if line == "TOUCH_DOWN":
                if not b["pressed"]: b["presses"] += 1
                b["pressed"] = True; understood = True
            elif line == "TOUCH_UP": b["pressed"] = False; understood = True
            if isinstance(event, dict) and event.get("event") in ("state", "power_on", "power_off", "voice_start", "voice_stop", "precise_start", "precise_cancel", "precise_toggle"):
                if type(event.get("pressed")) is bool: b["pressed"] = event["pressed"]
                if type(event.get("enabled")) is bool: self.server.device_enabled = event["enabled"]
                if event["event"] != "state": self.server.control_action = event["event"]
                if event["event"] == "precise_toggle":
                    self.server.precise_active = not self.server.precise_active
                    self.server.control_action = "precise_start" if self.server.precise_active else "precise_cancel"
                if event["event"] == "precise_start": self.server.precise_active = True
                if event["event"] in ("precise_cancel", "power_off"): self.server.precise_active = False
                understood = True
            status = re.search(r"STATUS GPIO3=([01]) enabled=([01])", line)
            if status:
                b["pressed"] = status[1] == "1"; self.server.device_enabled = status[2] == "1"; understood = True
            if understood:
                b["seq"] += 1
                self.server.button = b; self.server.button_at = now
                self.server.button_source = "USB " + self.info[role]["port"]
