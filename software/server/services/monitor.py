"""实时可观测与指标监控服务（延迟拆解、识别率、丢帧、ASR/TTS 与画面元信息）。"""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
import time
from collections import Counter, OrderedDict, deque
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Deque, Dict, List, Optional, Tuple

_MONITOR_LOGGER = logging.getLogger("disablewatch.monitor")
if not _MONITOR_LOGGER.handlers:
    _stream = logging.StreamHandler()
    _stream.setFormatter(logging.Formatter("%(message)s"))
    _MONITOR_LOGGER.addHandler(_stream)
    _MONITOR_LOGGER.setLevel(logging.INFO)
    _MONITOR_LOGGER.propagate = False

_JPEG_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
}


def inspect_image_meta(data: bytes, content_type: str = "") -> Dict[str, Any]:
    """解析上传图片的格式、字节数与像素宽高（支持 JPEG / PNG / WEBP）。"""
    size_bytes = len(data or b"")
    meta: Dict[str, Any] = {
        "bytes": size_bytes,
        "kb": round(size_bytes / 1024.0, 1),
        "format": "unknown",
        "width": 0,
        "height": 0,
        "content_type": str(content_type or "").split(";")[0].strip().lower(),
    }
    if size_bytes < 12:
        return meta

    if data[:8] == b"\x89PNG\r\n\x1a\n" and size_bytes >= 24 and data[12:16] == b"IHDR":
        meta["format"] = "png"
        w, h = struct.unpack("!II", data[16:24])
        meta["width"], meta["height"] = int(w), int(h)
        if not meta["content_type"]:
            meta["content_type"] = "image/png"
        return meta

    if data[:2] == b"\xff\xd8":
        meta["format"] = "jpeg"
        if not meta["content_type"]:
            meta["content_type"] = "image/jpeg"
        w, h = _parse_jpeg_size(data)
        meta["width"], meta["height"] = w, h
        return meta

    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        meta["format"] = "webp"
        if not meta["content_type"]:
            meta["content_type"] = "image/webp"
        w, h = _parse_webp_size(data)
        meta["width"], meta["height"] = w, h
        return meta

    return meta


def _parse_jpeg_size(data: bytes) -> Tuple[int, int]:
    pos = 2
    n = len(data)
    while pos + 3 < n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack("!H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        if marker in _JPEG_SOF_MARKERS and seg_len >= 7:
            h, w = struct.unpack("!HH", data[pos + 3 : pos + 7])
            return int(w), int(h)
        pos += seg_len
    return 0, 0


def _parse_webp_size(data: bytes) -> Tuple[int, int]:
    n = len(data)
    if n < 30:
        return 0, 0
    chunk = data[12:16]
    if chunk == b"VP8X" and n >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return w, h
    if chunk == b"VP8 " and n >= 30 and data[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", data[26:30])
        return int(w & 0x3FFF), int(h & 0x3FFF)
    if chunk == b"VP8L" and n >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return w, h
    return 0, 0


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * frac


def _latency_stats(values: Deque[float]) -> Dict[str, Any]:
    items = list(values)
    if not items:
        return {"count": 0, "avg": 0, "p50": 0, "p95": 0, "max": 0}
    return {
        "count": len(items),
        "avg": round(sum(items) / len(items)),
        "p50": round(_percentile(items, 50)),
        "p95": round(_percentile(items, 95)),
        "max": round(max(items)),
    }


def _rate(num: int, den: int) -> float:
    if den <= 0:
        return 0.0
    return round((num / den) * 100.0, 1)


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class MonitorStore:
    """线程安全的实时指标聚合、最近事件与画面内存环缓存、可选 JSONL 落盘。"""

    def __init__(
        self,
        log_path: str = "",
        max_events: int = 300,
        max_frames: int = 12,
        max_frame_bytes: int = 2 * 1024 * 1024,
    ) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._max_frames = max(1, int(max_frames))
        self._max_frame_bytes = max(1024, int(max_frame_bytes))
        self._seq = 0
        self._frame_seq = 0

        self._events: Deque[Dict[str, Any]] = deque(maxlen=max(20, int(max_events)))
        self._frames: "OrderedDict[str, Tuple[bytes, str, Dict[str, Any]]]" = OrderedDict()

        # 计数器
        self._infer_total = 0
        self._infer_ok = 0
        self._infer_unparsed = 0
        self._infer_error = 0
        self._infer_dropped_429 = 0
        self._direction_known = 0
        self._visual_infer_count = 0

        self._asr_total = 0
        self._asr_ok = 0
        self._tts_total = 0
        self._tts_ok = 0
        self._cancel_total = 0

        self._confidence_counts: Counter[str] = Counter()
        self._risk_counts: Counter[str] = Counter()
        self._mode_counts: Counter[str] = Counter()
        self._resolution_counts: Counter[str] = Counter()

        # 延迟窗口（最近 200 次）
        self._lat_total: Deque[float] = deque(maxlen=200)
        self._lat_vlm: Deque[float] = deque(maxlen=200)
        self._lat_classify: Deque[float] = deque(maxlen=200)
        self._lat_asr: Deque[float] = deque(maxlen=200)
        self._lat_tts: Deque[float] = deque(maxlen=200)

        # 画面统计
        self._frame_kb: Deque[float] = deque(maxlen=200)
        self._latest_frame_id = ""
        self._latest_frame_meta: Dict[str, Any] = {}

        # Token 累计
        self._tokens_prompt = 0
        self._tokens_completion = 0
        self._tokens_total = 0

        self._file_handler: Optional[RotatingFileHandler] = None
        clean_path = str(log_path or "").strip()
        if clean_path:
            parent = os.path.dirname(os.path.abspath(clean_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            handler = RotatingFileHandler(
                clean_path,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._file_handler = handler

    def close(self) -> None:
        with self._lock:
            handler, self._file_handler = self._file_handler, None
        if handler is not None:
            handler.close()

    def store_frame(self, content: bytes, meta: Dict[str, Any]) -> str:
        if not content or len(content) > self._max_frame_bytes:
            return ""
        fmt = str(meta.get("format") or "")
        if fmt not in {"jpeg", "png", "webp"}:
            return ""
        mime = f"image/{fmt}"
        with self._lock:
            self._frame_seq += 1
            frame_id = f"f{self._frame_seq}"
            self._frames[frame_id] = (bytes(content), mime, dict(meta))
            while len(self._frames) > self._max_frames:
                self._frames.popitem(last=False)
            self._latest_frame_id = frame_id
            self._latest_frame_meta = dict(meta)
            return frame_id

    def get_frame(self, frame_id: str) -> Optional[Tuple[bytes, str, Dict[str, Any]]]:
        with self._lock:
            return self._frames.get(str(frame_id or ""))

    def record_infer(
        self,
        *,
        status: str,
        mode: str,
        kind: str,
        route: str,
        model: str,
        direction: str,
        confidence: str,
        risk_level: str,
        found: bool,
        spoken_text: str,
        speech: str,
        error: str,
        total_ms: int,
        classify_ms: int,
        vlm_ms: int,
        usage: Optional[Dict[str, Any]] = None,
        image_meta: Optional[Dict[str, Any]] = None,
        frame_id: str = "",
        session_id: str = "",
        client: str = "",
    ) -> Dict[str, Any]:
        usage_map = dict(usage or {})
        meta = dict(image_meta or {})
        res_label = (
            f"{meta.get('width', 0)}x{meta.get('height', 0)}"
            if meta.get("width") and meta.get("height")
            else "unknown"
        )
        known_dir = bool(direction) and direction != "未确定"
        with self._lock:
            self._infer_total += 1
            if status == "ok":
                self._infer_ok += 1
            elif status == "unparsed":
                self._infer_unparsed += 1
            else:
                self._infer_error += 1

            if kind != "chat":
                self._visual_infer_count += 1
                if known_dir:
                    self._direction_known += 1
                if meta.get("kb"):
                    self._frame_kb.append(float(meta["kb"]))
                self._resolution_counts[res_label] += 1

            self._confidence_counts[confidence or "unknown"] += 1
            self._risk_counts[risk_level or "unknown"] += 1
            self._mode_counts[f"{mode}:{kind}"] += 1

            self._lat_total.append(float(max(0, total_ms)))
            if vlm_ms > 0:
                self._lat_vlm.append(float(vlm_ms))
            if classify_ms > 0:
                self._lat_classify.append(float(classify_ms))

            self._tokens_prompt += int(usage_map.get("prompt_tokens") or 0)
            self._tokens_completion += int(usage_map.get("completion_tokens") or 0)
            self._tokens_total += int(usage_map.get("total_tokens") or 0)

            event = self._append_event_locked(
                {
                    "type": "infer",
                    "status": status,
                    "mode": mode,
                    "kind": kind,
                    "route": route,
                    "model": model,
                    "direction": direction,
                    "confidence": confidence,
                    "risk_level": risk_level,
                    "found": bool(found),
                    "spoken_text": str(spoken_text or "")[:80],
                    "speech": str(speech or "")[:120],
                    "error": str(error or "")[:160],
                    "total_ms": int(total_ms),
                    "classify_ms": int(classify_ms),
                    "vlm_ms": int(vlm_ms),
                    "tokens": int(usage_map.get("total_tokens") or 0),
                    "image_kb": meta.get("kb", 0),
                    "resolution": res_label,
                    "frame_id": frame_id,
                    "session_id": str(session_id or "")[:32],
                    "client": str(client or "")[:24],
                }
            )
        self._emit_log(
            event,
            f"[MONITOR] infer {status} mode={mode}/{kind} route={route} model={model or '-'} "
            f"total={total_ms}ms vlm={vlm_ms}ms cls={classify_ms}ms img={res_label}/{meta.get('kb', 0)}KB "
            f"dir={direction or '-'} conf={confidence or '-'} risk={risk_level or '-'} "
            f"speech={str(speech or error or '')[:48]!r}",
        )
        return event

    def record_drop(self, *, reason: str, mode: str, spoken_text: str, image_meta: Dict[str, Any], session_id: str = "") -> Dict[str, Any]:
        with self._lock:
            self._infer_dropped_429 += 1
            event = self._append_event_locked(
                {
                    "type": "drop_429",
                    "status": "429",
                    "mode": mode,
                    "reason": reason,
                    "spoken_text": str(spoken_text or "")[:60],
                    "image_kb": image_meta.get("kb", 0),
                    "resolution": (
                        f"{image_meta.get('width', 0)}x{image_meta.get('height', 0)}"
                        if image_meta.get("width")
                        else "unknown"
                    ),
                    "session_id": str(session_id or "")[:32],
                }
            )
        self._emit_log(event, f"[MONITOR] drop_429 mode={mode} reason={reason}")
        return event

    def record_asr(self, *, status: str, latency_ms: int, text: str = "", audio_kb: float = 0.0, error: str = "") -> Dict[str, Any]:
        with self._lock:
            self._asr_total += 1
            if status == "ok":
                self._asr_ok += 1
            self._lat_asr.append(float(max(0, latency_ms)))
            event = self._append_event_locked(
                {
                    "type": "asr",
                    "status": status,
                    "total_ms": int(latency_ms),
                    "audio_kb": round(audio_kb, 1),
                    "text": str(text or "")[:80],
                    "error": str(error or "")[:120],
                }
            )
        self._emit_log(event, f"[MONITOR] asr {status} {latency_ms}ms text={str(text or error)[:40]!r}")
        return event

    def record_tts(self, *, status: str, latency_ms: int, text_len: int = 0, audio_kb: float = 0.0, error: str = "") -> Dict[str, Any]:
        with self._lock:
            self._tts_total += 1
            if status == "ok":
                self._tts_ok += 1
            self._lat_tts.append(float(max(0, latency_ms)))
            event = self._append_event_locked(
                {
                    "type": "tts",
                    "status": status,
                    "total_ms": int(latency_ms),
                    "text_len": int(text_len),
                    "audio_kb": round(audio_kb, 1),
                    "error": str(error or "")[:120],
                }
            )
        self._emit_log(event, f"[MONITOR] tts {status} {latency_ms}ms chars={text_len} audio={round(audio_kb, 1)}KB")
        return event

    def record_cancel(self, *, session_id: str = "") -> Dict[str, Any]:
        with self._lock:
            self._cancel_total += 1
            event = self._append_event_locked(
                {"type": "cancel", "status": "ok", "session_id": str(session_id or "")[:32]}
            )
        self._emit_log(event, f"[MONITOR] cancel session={str(session_id or '')[:16]}")
        return event

    def _append_event_locked(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        self._seq += 1
        event = {"seq": self._seq, "ts": _iso_now(), **fields}
        self._events.append(event)
        return event

    def _emit_log(self, event: Dict[str, Any], line: str) -> None:
        _MONITOR_LOGGER.info(line)
        with self._lock:
            handler = self._file_handler
            if handler is None:
                return
            record = logging.LogRecord(
                name="disablewatch.monitor",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg=json.dumps(event, ensure_ascii=False),
                args=(),
                exc_info=None,
            )
            handler.handle(record)

    def recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        count = max(1, min(int(limit), 300))
        with self._lock:
            items = list(self._events)
        return list(reversed(items[-count:]))

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            infer_attempts = self._infer_total + self._infer_dropped_429
            kb_list = list(self._frame_kb)
            return {
                "uptime_s": int(time.time() - self._started_at),
                "counts": {
                    "infer_total": self._infer_total,
                    "infer_ok": self._infer_ok,
                    "infer_unparsed": self._infer_unparsed,
                    "infer_error": self._infer_error,
                    "infer_dropped_429": self._infer_dropped_429,
                    "asr_total": self._asr_total,
                    "tts_total": self._tts_total,
                    "cancel_total": self._cancel_total,
                },
                "rates": {
                    "infer_success_rate": _rate(self._infer_ok, self._infer_total),
                    "direction_hit_rate": _rate(self._direction_known, self._visual_infer_count),
                    "drop_429_rate": _rate(self._infer_dropped_429, infer_attempts),
                    "asr_success_rate": _rate(self._asr_ok, self._asr_total),
                    "tts_success_rate": _rate(self._tts_ok, self._tts_total),
                },
                "latency_ms": {
                    "total": _latency_stats(self._lat_total),
                    "vlm": _latency_stats(self._lat_vlm),
                    "classify": _latency_stats(self._lat_classify),
                    "asr": _latency_stats(self._lat_asr),
                    "tts": _latency_stats(self._lat_tts),
                },
                "distributions": {
                    "confidence": dict(self._confidence_counts),
                    "risk": dict(self._risk_counts),
                    "modes": dict(self._mode_counts),
                    "resolutions": dict(self._resolution_counts),
                },
                "visual": {
                    "avg_kb": round(sum(kb_list) / len(kb_list), 1) if kb_list else 0.0,
                    "max_kb": round(max(kb_list), 1) if kb_list else 0.0,
                    "latest_frame_id": self._latest_frame_id,
                    "latest_frame_meta": dict(self._latest_frame_meta),
                    "buffered_frames": len(self._frames),
                },
                "tokens": {
                    "prompt": self._tokens_prompt,
                    "completion": self._tokens_completion,
                    "total": self._tokens_total,
                },
            }
