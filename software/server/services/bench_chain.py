"""测试页收下摄像头和测距，方便硬件还没焊好时先看链路。

用户听到的远近仍是刚好半臂、一臂远、较近、较远。毫米数只留在这条测试链上。
"""

import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from services.sensing import band_from_tof_mm

MAX_JPEG_BYTES = 2_000_000
TOF_FRESH_S = 3.0
HEARD_BAND = {
    "半臂": "刚好半臂",
    "一臂": "一臂远",
    "较近": "较近",
    "较远": "较远",
}


class ChainDesk:
    def __init__(self, now: Optional[Callable[[], float]] = None):
        self._now = now or time.time
        self._lock = threading.Lock()
        self.jpeg: Optional[bytes] = None
        self.jpeg_at = 0.0
        self.tof_mm = 0
        self.tof_at = 0.0

    def put_frame(self, body: bytes, content_type: str = "") -> Tuple[int, Dict[str, Any]]:
        jpeg = extract_jpeg(body, content_type)
        if jpeg is None:
            return 400, {"error": "需要 JPEG"}
        if len(jpeg) > MAX_JPEG_BYTES:
            return 400, {"error": "图片太大"}
        with self._lock:
            self.jpeg = jpeg
            self.jpeg_at = self._now()
        return 202, {"status": "forward"}

    def put_tof(self, body: bytes) -> Tuple[int, Dict[str, Any]]:
        mm = parse_mm(body)
        if mm is None:
            return 400, {"error": "需要 1 到 8000 的毫米数"}
        with self._lock:
            self.tof_mm = mm
            self.tof_at = self._now()
        return 200, {"status": "ok", "mm": mm}

    def latest_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self.jpeg

    def status(self) -> Dict[str, Any]:
        now = self._now()
        with self._lock:
            jpeg = self.jpeg
            jpeg_at = self.jpeg_at
            mm = self.tof_mm
            tof_at = self.tof_at
        frame_age = -1 if not jpeg else int((now - jpeg_at) * 1000)
        tof_age = -1 if tof_at <= 0 else int((now - tof_at) * 1000)
        fresh = bool(mm) and 0 <= (now - tof_at) <= TOF_FRESH_S
        band = band_from_tof_mm(mm) if fresh else ""
        return {
            "has_frame": jpeg is not None,
            "frame_bytes": len(jpeg or b""),
            "frame_age_ms": frame_age,
            "tof_mm": mm if mm else None,
            "tof_fresh": fresh,
            "tof_age_ms": tof_age,
            "tof_band": HEARD_BAND.get(band, ""),
        }


def extract_jpeg(body: bytes, content_type: str = "") -> Optional[bytes]:
    data = body or b""
    if not data:
        return None
    if data.startswith(b"\xff\xd8"):
        return data
    kind = (content_type or "").lower()
    start = data.find(b"\xff\xd8")
    if start < 0:
        return None
    if "multipart/" not in kind and "image/" not in kind:
        return None
    end = data.rfind(b"\xff\xd9")
    if end < start:
        return data[start:]
    return data[start : end + 2]


def parse_mm(body: bytes) -> Optional[int]:
    text = (body or b"").decode("utf-8", errors="replace").strip()
    if not text:
        return None
    if text.startswith("{"):
        import json

        try:
            raw = json.loads(text).get("mm")
        except (TypeError, ValueError):
            return None
        text = "" if raw is None else str(raw).strip()
    try:
        value = int(float(text))
    except (TypeError, ValueError, OverflowError):
        return None
    if value <= 0 or value > 8000:
        return None
    return value
