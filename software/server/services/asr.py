"""语音识别（ASR）通道。

小程序默认用 wx.getRecorderManager 录音后上传本接口。
mock 模式不编一句用户没说过的话，只说明这台听不到。
真实通道走 OpenAI 兼容 /audio/transcriptions（如硅基流动 SenseVoice）。
"""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import os
import time
import uuid
import urllib.error
import urllib.request
from typing import Any, Dict

MOCK_ASR_TEXT = ""


class ASRServiceError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _upstream_error(status: int) -> ASRServiceError:
    if status in {401, 403}:
        return ASRServiceError("asr_auth_failed", "语音识别服务鉴权失败，请检查服务平台、密钥和权限。")
    if status == 429:
        return ASRServiceError("asr_rate_limited", "语音识别服务繁忙，请稍后再试。")
    return ASRServiceError("asr_unavailable", "语音识别服务暂时不可用，请稍后再试。")


class ASRHandler:
    def __init__(
        self,
        mock: bool = False,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        timeout: int = 8,
        provider: str = "",
    ) -> None:
        self.mock = mock
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip() or "whisper-1"
        self.timeout = timeout
        self.provider = (provider or "").strip()

    @property
    def enabled(self) -> bool:
        return self.mock or bool(self.base_url)

    async def transcribe(self, audio: bytes, filename: str = "audio.mp3") -> Dict[str, Any]:
        started = time.perf_counter()
        if self.mock:
            return {"text": "", "latency_ms": _elapsed_ms(started)}
        if not self.base_url:
            raise RuntimeError("ASR 服务未配置，请设置 ASR_API_BASE_URL。")
        transcribe = _transcribe_mimo if self.provider == "mimo" else _transcribe_remote
        async def request():
            for attempt in range(2):
                try:
                    return await asyncio.to_thread(transcribe, self.base_url, self.api_key, self.model,
                                                   audio, filename, min(self.timeout, 4))
                except ASRServiceError as exc:
                    if attempt or exc.code not in {"asr_timeout", "asr_network", "asr_unavailable"}:
                        raise
        try:
            text = await asyncio.wait_for(request(), timeout=self.timeout)
        except asyncio.TimeoutError as exc:
            raise ASRServiceError("asr_timeout", "语音识别超时，请再说一次。") from exc
        return {"text": text, "latency_ms": _elapsed_ms(started)}


def _transcribe_mimo(
    base_url: str,
    api_key: str,
    model: str,
    audio: bytes,
    filename: str,
    timeout: int,
) -> str:
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload = {
        "model": model or "mimo-v2.5-asr",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_audio",
                        "input_audio": {"data": _audio_data_url(audio, filename)},
                    }
                ],
            }
        ],
        "asr_options": {"language": "zh"},
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["api-key"] = api_key
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise _upstream_error(exc.code) from exc
    except TimeoutError as exc:
        raise ASRServiceError("asr_timeout", "语音识别超时，请再说一次。") from exc
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise ASRServiceError("asr_network", "语音识别连接失败，请重试。") from exc
    try:
        body = json.loads(raw)
        content = body["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("ASR 服务返回的内容无法读取。") from exc
    text = content.strip() if isinstance(content, str) else str(content or "").strip()
    if not text:
        raise ASRServiceError("asr_no_speech", "未听到语音输入，请重新说话。")
    return text


def _audio_data_url(audio: bytes, filename: str) -> str:
    lower = (filename or "").lower()
    if lower.endswith(".wav"):
        mime = "audio/wav"
    elif lower.endswith(".mp3"):
        mime = "audio/mpeg"
    else:
        raise RuntimeError("语音识别只接受 wav 或 mp3。")
    encoded = base64.b64encode(audio).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _transcribe_remote(
    base_url: str,
    api_key: str,
    model: str,
    audio: bytes,
    filename: str,
    timeout: int,
) -> str:
    endpoint = (
        base_url
        if base_url.endswith("/audio/transcriptions")
        else f"{base_url}/audio/transcriptions"
    )
    body, content_type = _encode_multipart(
        {"model": model, "language": "zh"},
        {"file": (filename or "audio.mp3", audio, "application/octet-stream")},
    )
    headers = {"Content-Type": content_type}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise _upstream_error(exc.code) from exc
    except TimeoutError as exc:
        raise ASRServiceError("asr_timeout", "语音识别超时，请再说一次。") from exc
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise ASRServiceError("asr_network", "语音识别连接失败，请重试。") from exc
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("ASR 服务返回的不是合法 JSON。") from exc
    text = str((payload or {}).get("text") or "").strip()
    if not text:
        raise ASRServiceError("asr_no_speech", "未听到语音输入，请重新说话。")
    return text


def _encode_multipart(fields: Dict[str, str], files: Dict[str, tuple]) -> tuple:
    boundary = uuid.uuid4().hex
    chunks = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"'.encode("utf-8"))
        chunks.append(b"")
        chunks.append(str(value).encode("utf-8"))
    for name, (filename, content, content_type) in files.items():
        safe_name = os.path.basename(str(filename or "audio.mp3")).replace('"', "").replace("\r", "").replace("\n", "") or "audio.mp3"
        chunks.append(f"--{boundary}".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{safe_name}"'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}".encode("utf-8"))
        chunks.append(b"")
        chunks.append(content)
    chunks.append(f"--{boundary}--".encode("utf-8"))
    chunks.append(b"")
    return b"\r\n".join(chunks), f"multipart/form-data; boundary={boundary}"


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
