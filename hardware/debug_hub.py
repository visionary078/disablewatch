"""Local hardware bench, without a model or Android install. No synthetic readings.

python hardware/debug_hub.py                  # localhost preview
python hardware/debug_hub.py --host 0.0.0.0   # trusted hotspot; point firmware at PC:8788
"""
import argparse
import json
import threading
import time
import collections
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ASSETS = Path(__file__).resolve().parents[1] / "software/android/app/src/main/assets/debug"
MAX_JPEG = 2_000_000


class BenchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address):
        super().__init__(address, Handler)
        self.lock = threading.Lock()
        self.frame = None
        self.frame_at = None
        self.frame_seq = 0
        self.tof_mm = None
        self.tof_at = None
        self.button = None
        self.button_at = None
        self.serial_manager = None
        self.device_enabled = True
        self.control_action = ""
        self.precise_active = False
        self.tof_error = ""
        self.tof_quality = None
        self.tof_quality_at = None
        self.tof_source = "HTTP"
        self.button_source = "HTTP"
        self.tof_samples = collections.deque(maxlen=100)

    def snapshot(self):
        def age(stamp):
            return -1 if stamp is None else int((time.monotonic() - stamp) * 1000)
        with self.lock:
            b = self.button or {}
            result = {
                "has_frame": self.frame is not None, "frame_bytes": len(self.frame or b""),
                "frame_seq": self.frame_seq, "frame_age_ms": age(self.frame_at),
                "tof_mm": self.tof_mm, "tof_age_ms": age(self.tof_at),
                "tof_fresh": 0 <= age(self.tof_at) <= 3000,
                "button_boot_id": b.get("boot_id", ""), "button_seq": b.get("seq", -1),
                "button_pressed": b.get("pressed", False), "button_presses": b.get("presses", 0),
                "button_age_ms": age(self.button_at), "button_fresh": 0 <= age(self.button_at) <= 3000,
                "voice_status": "电脑硬件调试模式；语音输入请使用手机应用", "busy": False,
                "camera_on": False, "speech": "此模式只调试硬件，不调用云端识别",
                "bench_mode": True, "device_enabled": self.device_enabled,
                "control_action": self.control_action, "precise_active": self.precise_active, "tof_error": self.tof_error,
                "tof_quality": self.tof_quality, "tof_source": self.tof_source,
                "tof_data_age_ms": age(self.tof_quality_at), "tof_data_fresh": 0 <= age(self.tof_quality_at) <= 3000,
                "button_source": self.button_source,
                "tof_history": [{"age_ms": int((time.monotonic()-s["at"])*1000), "mm": s["mm"]} for s in self.tof_samples],
            }
        if self.serial_manager: result["serial"] = self.serial_manager.snapshot()
        return result

    def server_close(self):
        if self.serial_manager: self.serial_manager.close()
        super().server_close()


def validate_button(b):
    if not isinstance(b, dict):
        raise ValueError("需要按钮 JSON 对象")
    if not isinstance(b.get("boot_id"), str) or not b["boot_id"].strip() or len(b["boot_id"]) > 64:
        raise ValueError("boot_id 无效")
    if type(b.get("pressed")) is not bool:
        raise ValueError("pressed 必须是布尔值")
    for field in ("seq", "presses", "event_age_ms"):
        if type(b.get(field)) is not int or not 0 <= b[field] <= 2**63 - 1:
            raise ValueError(f"{field} 必须是非负整数")
    if b["presses"] > b["seq"]:
        raise ValueError("presses 不能大于 seq")
    return b


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # The page polls twice per second; keep background stderr from filling up.
        pass

    def reply(self, code, body=b"", content_type="application/json; charset=utf-8"):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/status":
            return self.reply(200, self.server.snapshot())
        if path == "/ports":
            return self.reply(200, {"ports": self.server.serial_manager.ports() if self.server.serial_manager else []})
        if path == "/frame.jpg":
            with self.server.lock:
                frame = self.server.frame
            return self.reply(200, frame, "image/jpeg") if frame else self.reply(404, {"error": "还没有画面"})
        files = {"/": ("index.html", "text/html"), "/debug": ("index.html", "text/html"),
                 "/debug/": ("index.html", "text/html"), "/debug/app.js": ("app.js", "text/javascript"),
                 "/debug/style.css": ("style.css", "text/css")}
        if path in files:
            name, mime = files[path]
            return self.reply(200, (ASSETS / name).read_bytes(), mime + "; charset=utf-8")
        self.reply(404, {"error": "找不到"})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/frame", "/tof", "/button", "/say", "/serial/control"):
            return self.reply(404, {"error": "找不到"})
        if self.headers.get("Transfer-Encoding"):
            return self.reply(400, {"error": "需要 Content-Length，不接受分块传输"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = MAX_JPEG if path == "/frame" else 4096
            if not 0 < length <= limit:
                return self.reply(413 if length > limit else 400, {"error": "正文长度无效"})
            self.connection.settimeout(5)
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("正文不完整")
            if path == "/frame":
                if not (body.startswith(b"\xff\xd8") and body.endswith(b"\xff\xd9")):
                    raise ValueError("需要原始 JPEG 正文")
                with self.server.lock:
                    self.server.frame = body
                    self.server.frame_at = time.monotonic()
                    self.server.frame_seq += 1
                return self.reply(204)
            if path == "/say":
                return self.reply(501, {"error": "电脑模式只调试硬件；语音和云端识别请用手机应用"})
            value = json.loads(body)
            if path == "/serial/control":
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self.reply(403, {"error": "请在电脑本机选择串口"})
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    return self.reply(403, {"error": "串口操作来源无效"})
                if not self.server.serial_manager: raise ValueError("串口功能尚未启用")
                if not isinstance(value, dict) or not isinstance(value.get("port"), str): raise ValueError("需要模块和串口名称")
                self.server.serial_manager.configure(value.get("role"), value["port"])
                return self.reply(200, {"status": "ok"})
            if path == "/tof":
                mm = value.get("mm") if isinstance(value, dict) else value
                if type(mm) is not int or not 1 <= mm <= 8000:
                    raise ValueError("需要 1 到 8000 的整数毫米数")
                with self.server.lock:
                    self.server.tof_mm, self.server.tof_at = mm, time.monotonic()
                    self.server.tof_source = "HTTP"; self.server.tof_error = ""
                    self.server.tof_quality = None; self.server.tof_quality_at = self.server.tof_at
                    self.server.tof_samples.append({"at": self.server.tof_at, "mm": mm})
            else:
                event = validate_button(value)
                with self.server.lock:
                    old = self.server.button
                    if old and old["boot_id"] == event["boot_id"]:
                        if event["seq"] < old["seq"] or event["presses"] < old["presses"]:
                            return self.reply(200, {"status": "ignored"})
                        if event["seq"] == old["seq"] and (event["pressed"] != old["pressed"] or event["presses"] != old["presses"]):
                            raise ValueError("同一序号的按钮状态不一致")
                    self.server.button, self.server.button_at = event, time.monotonic()
            self.reply(200, {"status": "ok"})
        except (ValueError, UnicodeError, TimeoutError) as exc:
            self.reply(400, {"error": str(exc)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8788, type=int)
    parser.add_argument("--touch-port", default="")
    parser.add_argument("--tof-port", default="")
    args = parser.parse_args()
    server = BenchServer((args.host, args.port))
    from serial_bench import SerialManager
    server.serial_manager = SerialManager(server)
    for role, port in (("touch", args.touch_port), ("tof", args.tof_port)):
        if port: server.serial_manager.configure(role, port)
    print(f"Hardware bench: http://127.0.0.1:{args.port}/debug/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
