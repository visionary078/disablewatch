import argparse
import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import time
from collections import defaultdict
from typing import Dict, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from minicpmo_runner import (
    InferenceResult,
    MiniCPMOAccessibilityRunner,
    apply_distance_band,
    humanize_search_speech,
    sanitize_chat,
    sanitize_guidance,
)
from services.asr import ASRHandler, ASRServiceError
from services.bench_chain import ChainDesk, MAX_JPEG_BYTES
from services.chat_turns import ChatTurnStore
from services.collab import CONFLICT_LINE, select_route, speak_this_turn
from services.risk_alert import apply_risk_alert
from services.safety_review import SafetyReviewer, UNCONFIRMED, needs_review
from services.detail import detail_topic
from services.tts import SpeechFailed, SpeechUnavailable, synthesize_speech
from services.fusion import directions_conflict, stabilize_live_result
from services.long_memory import (
    LongMemoryService,
    answer_recall,
    blend_recall,
    build_highlights,
    build_long_memory,
    is_cancel,
    is_negation,
    is_recall,
    scrub_speech,
)
from services.monitor import MonitorStore, inspect_image_meta
from services.search_dialogue import search_control, search_stage, stage_speech, spoken_goal, rejects_candidate, REPLIES
from services.sensing import band_from_tof_mm, object_found
from services.task_memory import (
    TaskMemory,
    TaskMemoryStore,
    TaskRevision,
    apply_revision,
    format_task_context,
    revise_main_task,
)
from services.journal import looks_like_journal_question, texts_for_question
from services.utterance import TASK_INTENTS, has_explicit_intent, understand_speech

ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_ASR_BYTES = 10 * 1024 * 1024
INFER_LOCKS: Dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
SECOND_LOCKS: Dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
ASR_LOCKS: Dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
LIVE_LAST: Dict[str, Dict[str, str]] = {}
VISUAL_TURNS: Dict[str, Dict[str, Dict[str, object]]] = {}
TURN_CLOCK: Dict[str, int] = {}
NEXT_ROUTE: Dict[str, str] = {}
TASK_STORE: Optional[TaskMemoryStore] = None
GLASSES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "glasses")
PHONE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "phone")
BENCH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "bench")
MONITOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "monitor")


def _header_token(x_app_token: str, authorization: str) -> str:
    token = (x_app_token or "").strip()
    if token:
        return token
    auth = (authorization or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _tokens_match(expected: str, incoming: str) -> bool:
    if not expected or not incoming:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), incoming.encode("utf-8"))


def _scoped_user(user_id: str, memory_key: str, *, required: bool) -> str:
    """重点按「用户编号 + 记忆钥匙」隔离。只知道编号读不到别人的记录。"""
    uid = str(user_id or "").strip()[:64]
    key = str(memory_key or "").strip()
    if not uid:
        return ""
    if len(key) < 16 or len(key) > 128:
        if required:
            raise HTTPException(status_code=401, detail="缺少记忆钥匙")
        return ""
    return hashlib.sha256(uid.encode() + b"\n" + key.encode()).hexdigest()[:32]


async def _read_limited(upload: UploadFile, limit: int, detail: str) -> bytes:
    chunks = []
    total = 0
    while True:
        block = await upload.read(65536)
        if not block:
            break
        total += len(block)
        if total > limit:
            raise HTTPException(status_code=413, detail=detail)
        chunks.append(block)
    return b"".join(chunks)


async def _read_json(request: Request, limit: int = 65536, detail: str = "需要 JSON") -> dict:
    declared = request.headers.get("content-length", "")
    if declared:
        try:
            size = int(declared)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=detail) from exc
        if size > limit:
            raise HTTPException(status_code=413, detail="请求体过大")
    chunks = []
    total = 0
    async for block in request.stream():
        total += len(block)
        if total > limit:
            raise HTTPException(status_code=413, detail="请求体过大")
        chunks.append(block)
    raw = b"".join(chunks)
    try:
        payload = json.loads(raw) if raw else None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail=detail) from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail=detail)
    return payload


def _device_key(token_id: str, session_id: str) -> str:
    return f"{token_id}:{session_id}"


def _next_turn(key: str) -> int:
    TURN_CLOCK[key] = TURN_CLOCK.get(key, 0) + 1
    return TURN_CLOCK[key]


def _prune_session_maps(max_keys: int = 256) -> None:
    """Bound per-session in-memory state so long-running processes do not leak."""
    active = {
        key for locks in (INFER_LOCKS, SECOND_LOCKS, ASR_LOCKS)
        for key, lock in locks.items() if lock.locked()
    }
    for mapping in (LIVE_LAST, VISUAL_TURNS, TURN_CLOCK, NEXT_ROUTE):
        for key in list(mapping):
            if len(mapping) <= max_keys:
                break
            if key not in active:
                mapping.pop(key, None)
    for lock_map in (INFER_LOCKS, SECOND_LOCKS, ASR_LOCKS):
        if len(lock_map) <= max_keys:
            continue
        for k in list(lock_map.keys()):
            if len(lock_map) <= max_keys:
                break
            if not lock_map[k].locked():
                lock_map.pop(k, None)


def _remember_visual(key: str, route: str, turn: int, direction: str, task_sig: str = "") -> None:
    row = VISUAL_TURNS.setdefault(key, {})
    row[route] = {"turn": turn, "direction": direction, "task_sig": task_sig}


def _other_visual(key: str, route: str):
    row = VISUAL_TURNS.get(key) or {}
    other = "model1" if route == "model2" else "model2"
    return row.get(other)


def _backup_profile(runner) -> str:
    gateway = getattr(runner, "gateway", None)
    profiles = getattr(gateway, "profiles", None) or {}
    backup = profiles.get("backup")
    url = str(getattr(backup, "base_url", "") or "")
    if backup and getattr(backup, "api_key", "") and "example" not in url:
        return "backup"
    return ""


def create_app(
    runner: MiniCPMOAccessibilityRunner,
    app_token: Optional[str] = None,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    asr_handler: Optional[ASRHandler] = None,
    task_store: Optional[TaskMemoryStore] = None,
    long_memory: Optional[LongMemoryService] = None,
    monitor_store: Optional[MonitorStore] = None,
    safety_reviewer: Optional[SafetyReviewer] = None,
) -> FastAPI:
    app = FastAPI(title="看见下一步 API", version="2.3.0")
    if app_token is None:
        required_token = os.getenv("APP_TOKEN", "").strip()
    else:
        required_token = str(app_token).strip()
    upload_limit = int(os.getenv("MAX_UPLOAD_BYTES", max_upload_bytes))
    asr_limit = int(os.getenv("MAX_ASR_BYTES", DEFAULT_MAX_ASR_BYTES))
    asr_service = asr_handler or _build_asr_handler(runner)
    memory_store = task_store or _build_task_store()
    long_term = long_memory if long_memory is not None else build_long_memory()
    monitor = monitor_store if monitor_store is not None else MonitorStore(log_path=os.getenv("MONITOR_LOG_PATH", ""))
    @app.on_event("shutdown")
    def close_monitor():
        monitor.close()

    chat_turns = ChatTurnStore()
    chain = ChainDesk()
    reviewer = safety_reviewer or (SafetyReviewer(runner) if os.getenv("RISK_SECOND_REVIEW", "0") == "1" and not getattr(runner, "mock", False) else None)
    cancelled_turns: Dict[str, int] = {}

    def clear_task(sid: str, key: str, turn: int) -> None:
        cancelled_turns[key] = turn
        VISUAL_TURNS.pop(key, None)
        LIVE_LAST.pop(key, None)
        memory_store.save(TaskMemory(session_id=sid, done=True))

    def verify_token(x_app_token: str = "", authorization: str = "") -> str:
        incoming = _header_token(x_app_token, authorization)
        if not required_token:
            return incoming or "anonymous"
        if not _tokens_match(required_token, incoming):
            raise HTTPException(status_code=401, detail="业务口令无效")
        return incoming

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "model_gateway": runner.status(),
            "asr_enabled": asr_service.enabled,
            "risk_second_review_enabled": reviewer is not None,
            "glasses_ui": os.path.isfile(os.path.join(GLASSES_DIR, "index.html")),
            "bench_ui": os.path.isfile(os.path.join(BENCH_DIR, "index.html")),
        }

    async def chain_body(request: Request, limit: int) -> bytes:
        chunks = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise HTTPException(status_code=413, detail="上传内容过大")
            chunks.append(chunk)
        return b"".join(chunks)

    @app.post("/frame")
    async def bench_frame(request: Request,
                          x_app_token: str = Header(default="", alias="X-App-Token"),
                          authorization: str = Header(default="")):
        verify_token(x_app_token, authorization)
        body = await chain_body(request, MAX_JPEG_BYTES + 65536)
        code, payload = chain.put_frame(body, request.headers.get("content-type", ""))
        return JSONResponse(status_code=code, content=payload)

    @app.post("/tof")
    async def bench_tof(request: Request,
                        x_app_token: str = Header(default="", alias="X-App-Token"),
                        authorization: str = Header(default="")):
        verify_token(x_app_token, authorization)
        body = await chain_body(request, 1024)
        code, payload = chain.put_tof(body)
        return JSONResponse(status_code=code, content=payload)

    @app.get("/status")
    def bench_status(x_app_token: str = Header(default="", alias="X-App-Token"),
                     authorization: str = Header(default="")):
        verify_token(x_app_token, authorization)
        return chain.status()

    @app.get("/frame.jpg")
    def bench_latest_frame(x_app_token: str = Header(default="", alias="X-App-Token"),
                           authorization: str = Header(default="")):
        verify_token(x_app_token, authorization)
        jpeg = chain.latest_jpeg()
        if not jpeg:
            return JSONResponse(status_code=404, content={"error": "还没看到画面"})
        return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/models")
    def models(
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        verify_token(x_app_token, authorization)
        return {
            "default_profile": runner.default_profile,
            "profiles": runner.available_profiles(),
        }

    @app.post("/task/cancel")
    async def cancel_task(
        session_id: str = Form(""),
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        token_id = verify_token(x_app_token, authorization)
        sid = (session_id or "").strip()[:128] or token_id
        key = _device_key(token_id, sid)
        clear_task(sid, key, _next_turn(key))
        monitor.record_cancel(session_id=sid)
        return {"ok": True, "speech": "好，这个不找了。", "main_task": ""}

    @app.post("/infer")
    async def infer(
        image: UploadFile = File(...),
        question: str = Form("请判断当前是否安全，并告诉我目标在哪个方向。"),
        model_profile: str = Form(""),
        model: str = Form(""),
        mode: str = Form("precise"),
        distance_band: str = Form(""),
        tof_mm: str = Form(""),
        session_id: str = Form(""),
        user_id: str = Form(""),
        spoken_text: str = Form(""),
        web_notes: str = Form(""),
        # client=phone：图来自眼镜，这句话来自手机网页。字段和其它端一样。
        frame_age_ms: float = Form(0, ge=0, le=60000),
        client: str = Form(""),
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
        memory_key: str = Header(default="", alias="X-Memory-Key"),
    ):
        token_id = verify_token(x_app_token, authorization)
        infer_mode = mode if mode in {"live", "precise"} else "precise"
        suffix = os.path.splitext(image.filename or "image.jpg")[1].lower() or ".jpg"
        if suffix not in ALLOWED_IMAGE_SUFFIXES:
            raise HTTPException(status_code=400, detail="仅支持 JPG、PNG 或 WEBP 图片")

        content = await _read_limited(image, upload_limit, "图片过大，请降低拍照质量后重试")
        if not content:
            raise HTTPException(status_code=400, detail="图片为空")

        req_started = time.perf_counter()
        image_meta = inspect_image_meta(content, image.content_type or "")
        sid = (session_id or "").strip()[:128] or token_id
        live_key = _device_key(token_id, sid)
        lock = INFER_LOCKS[live_key]
        spoken = str(spoken_text or "").strip()[:120]
        secondary = SECOND_LOCKS[live_key]
        if not spoken and (lock.locked() or secondary.locked()):
            monitor.record_drop(reason="live_busy", mode=infer_mode, spoken_text=spoken, image_meta=image_meta, session_id=sid)
            raise HTTPException(status_code=429, detail="上一帧仍在识别中，已丢弃本帧")
        if not lock.locked() and not secondary.locked():
            VISUAL_TURNS.pop(live_key, None)
        route = select_route(lock.locked(), secondary.locked(), spoken, NEXT_ROUTE.get(live_key, "model1"))
        if route == "drop":
            monitor.record_drop(reason="route_drop", mode=infer_mode, spoken_text=spoken, image_meta=image_meta, session_id=sid)
            raise HTTPException(status_code=429, detail="上一帧仍在识别中，已丢弃本帧")
        held = SECOND_LOCKS[live_key] if route == "model2" else lock
        if held.locked():
            monitor.record_drop(reason="both_busy", mode=infer_mode, spoken_text=spoken, image_meta=image_meta, session_id=sid)
            raise HTTPException(status_code=429, detail="两路识别均忙，请稍后再说")
        await held.acquire()
        if spoken:
            NEXT_ROUTE[live_key] = "model1" if route == "model2" else "model2"
        _prune_session_maps()
        try:
            turn = _next_turn(live_key)
            if spoken:
                chat_turns.begin(live_key, spoken, turn)
            previous = memory_store.get(sid)
            uid = _scoped_user(user_id, memory_key, required=False)
            control = search_control(spoken, previous)
            topic = "" if control else detail_topic(spoken)
            cls_started = time.perf_counter()
            model_text = (
                await asyncio.to_thread(runner.classify_utterance, spoken)
                if spoken and not control and not is_recall(spoken) and not has_explicit_intent(spoken)
                else ""
            )
            classify_ms = int((time.perf_counter() - cls_started) * 1000) if spoken and not control and not is_recall(spoken) else 0
            previous = memory_store.get(sid)
            control = search_control(spoken, previous)
            topic = "" if control else detail_topic(spoken)
            understood = understand_speech(spoken, model_text)
            if control:
                understood = {"kind": "chat" if control == "complete" else "task",
                    "intent": previous.intent, "source": "rule", "label": "寻找确认", "summary": ""}
            if topic:
                understood = dict(understood)
                understood["kind"] = "task"
                if understood.get("intent") not in TASK_INTENTS:
                    understood["intent"] = "read_price"
                    understood["label"] = topic
            model_intent = understood["intent"] if understood.get("source") == "model" else ""
            asking_past = bool(uid) and (is_recall(spoken) or model_intent == "ask_past")
            model_stop = model_intent == "stop" or (understood.get("source") == "model" and model_intent == "stop")
            active_task = bool(
                previous
                and previous.main_task
                and not previous.done
                and previous.intent in TASK_INTENTS
            )
            if spoken:
                kind = understood.get("kind") or "chat"
            elif active_task:
                kind = "task"
            elif infer_mode in {"live", "precise"}:
                kind = "watch"
            else:
                kind = "chat"
            if kind == "chat" or asking_past or model_stop:
                task_spoken = ""
            else:
                task_spoken = spoken
            cancelled = bool(spoken) and (is_cancel(spoken) or model_stop)
            if str(tof_mm or "").strip():
                distance_band = band_from_tof_mm(tof_mm)
            if topic and active_task and previous and previous.intent in {"find_product", "find_entrance", "find_cashier"}:
                override = previous.intent
            elif topic:
                override = "read_price"
            else:
                override = model_intent if model_intent in TASK_INTENTS else ""
            revision = revise_main_task(
                previous if kind != "watch" else None,
                task_spoken,
                intent_override=override,
                target_override=understood.get("target") or "",
            )
            if topic and active_task:
                revision = revise_main_task(previous, "")
            if previous and previous.done and not task_spoken and not cancelled:
                revision.main_task = ""
            if cancelled:
                if turn == TURN_CLOCK.get(live_key):
                    clear_task(sid, live_key, turn)
                revision = TaskRevision(
                    decision="cancel",
                    intent="",
                    target="",
                    main_task="",
                    question="",
                    spoken_text=spoken,
                    reason="使用者取消了这次寻找",
                )
            if kind == "watch":
                question_used = (
                    "请看眼前这一帧。有危险先说注意。"
                    "用一句短话说眼前有什么。不要说正在找什么。"
                )
                extra_prompt = ""
            elif task_spoken:
                question_used = revision.question
                extra_prompt = format_task_context(previous, revision)
            elif active_task and previous and previous.question:
                question_used = previous.question
                extra_prompt = format_task_context(previous, revision)
            else:
                question_used = question or revision.question
                extra_prompt = format_task_context(previous, revision) if kind == "task" else ""
            if topic:
                extra_prompt = (
                    f"{extra_prompt}\n用户在问{topic}。只把这一项写入 text_reading。看不清就留空，不要猜。"
                ).strip()
            if route == "model2" and not str(model_profile or "").strip():
                model_profile = _backup_profile(runner)

            # Publish the new goal before vision yields, so a follow-up sees it.
            if turn == TURN_CLOCK.get(live_key) and kind == "task" and task_spoken:
                memory_store.save(apply_revision(previous, revision, sid))
            tmp_path = ""
            try:
                frame_id = ""
                if kind == "chat":
                    if control == "complete":
                        chat_speech = sanitize_guidance(REPLIES["complete"].format(goal=spoken_goal(previous.target)))
                    elif cancelled:
                        chat_speech = "好，这个不找了。"
                    elif is_negation(spoken):
                        chat_speech = "先停一下，这个先不找。"
                    elif spoken and not asking_past:
                        chat_speech = sanitize_chat(
                            await asyncio.to_thread(
                                runner.chat_reply,
                                spoken,
                                chat_turns.recent(live_key, exclude_turn=turn),
                                str(web_notes or "")[:160],
                            )
                        )
                    else:
                        chat_speech = ""
                    parsed_chat = {
                        "intent": revision.intent or "general_help",
                        "scene": "",
                        "target": revision.target or "",
                        "direction": "未确定",
                        "proximity": "无法判断",
                        "text_reading": "",
                        "obstacles": [],
                        "risk_level": "low",
                        "confidence": "low",
                        "action": chat_speech,
                        "speech": chat_speech,
                        "distance_band": "无法判断",
                        "main_task": revision.main_task or "",
                    }
                    result = InferenceResult(
                        answer=chat_speech,
                        raw_answer=chat_speech,
                        parsed=parsed_chat,
                        latency_ms=0,
                        profile="chat",
                        model="chat",
                    )
                else:
                    frame_id = monitor.store_frame(content, image_meta)
                    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                        tmp.write(content)
                        tmp_path = tmp.name
                    result = await asyncio.to_thread(
                        runner.infer_image,
                        tmp_path,
                        question_used,
                        True,
                        model_profile,
                        model,
                        "watch" if (kind == "watch" and infer_mode == "live") or (revision.intent == "avoid_obstacle" and not topic) else infer_mode,
                        distance_band,
                        extra_prompt,
                    )
                current = turn == TURN_CLOCK.get(live_key)
                in_current_generation = turn >= cancelled_turns.get(live_key, 0)
                if result.parsed:
                    result.parsed["task_decision"] = revision.decision
                    if revision.target:
                        result.parsed["target"] = revision.target
                    elif str(result.parsed.get("target") or "") and "未确定" not in str(
                        result.parsed.get("target")
                    ):
                        revision.target = str(result.parsed.get("target"))
                    result.parsed["main_task"] = revision.main_task or result.parsed.get("target") or ""
                if kind == "watch" and result.parsed:
                    result.parsed["main_task"] = ""
                    result.parsed["intent"] = result.parsed.get("intent") or "general_help"
                rejected_candidate = control == "retry" and rejects_candidate(spoken, previous)
                if rejected_candidate and result.parsed:
                    result.parsed.update(target_visible=False, target_match="absent", candidate_description="", direction="未确定")
                if result.parsed and kind in {"task", "watch"}:
                    result.parsed = humanize_search_speech(
                        result.parsed,
                        intent=revision.intent if kind == "task" else str(result.parsed.get("intent") or ""),
                        target=revision.target if kind == "task" else "",
                        main_task=revision.main_task if kind == "task" else "",
                        detail=topic if kind == "task" else "",
                        fresh=kind == "task" and revision.decision == "new",
                    )
                # 最终语料必须先清洗、再复核；不能在复核后另拼一段未经审核的话。
                if kind == "task" and revision.intent in {"find_product", "find_entrance", "find_cashier"} and not topic and result.parsed:
                    line = stage_speech(result.parsed, revision.target, search_stage(result.parsed, revision.intent))
                    if rejected_candidate:
                        line = ("注意，请先停下。" if result.parsed.get("risk_level") == "high" else "") + "好，这个先排除，我继续帮你找。"
                    result.parsed["speech"] = sanitize_guidance(line)
                    result.parsed["action"] = result.parsed["speech"]
                    if result.parsed.get("distance_band"):
                        result.parsed = apply_distance_band(result.parsed, result.parsed["distance_band"])
                if reviewer is None and kind in {"task", "watch"} and result.parsed:
                    result.parsed = apply_risk_alert(result.parsed)
                safety = {"status": "disabled" if reviewer is None else "not_required", "approved": None}
                if reviewer is not None and result.status == "ok" and result.parsed and needs_review(result.parsed, spoken, model_text):
                    # Release the generating lane before waiting on the opposite
                    # lane: two simultaneous safety replies cannot deadlock.
                    held.release()
                    held = None
                    reviewing_lock = lock if route == "model2" else secondary
                    reviewing_route = "model1" if route == "model2" else "model2"
                    try:
                        await asyncio.wait_for(reviewing_lock.acquire(), timeout=6)
                    except asyncio.TimeoutError:
                        safety = {"status": "unavailable", "approved": False, "reviewer": reviewing_route}
                    else:
                        try:
                            if not tmp_path:
                                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                                    tmp.write(content)
                                    tmp_path = tmp.name
                            safety = await asyncio.to_thread(reviewer.review, tmp_path, dict(result.parsed), spoken, reviewing_route)
                        finally:
                            reviewing_lock.release()
                    if safety.get("approved") is not True:
                        result.parsed.update(speech=UNCONFIRMED, action=UNCONFIRMED,
                                             direction="未确定", confidence="low", target_visible=False,
                                             risk_level="high", target_match="absent", candidate_description="")
                    current = turn == TURN_CLOCK.get(live_key)
                    in_current_generation = turn >= cancelled_turns.get(live_key, 0)
                highlights = []
                if current and uid and result.parsed:
                    rejected = previous.target if previous and (is_negation(spoken) or model_stop) else ""
                    if kind == "task" or model_stop or is_negation(spoken):
                        for key in ("speech", "action"):
                            if result.parsed.get(key):
                                result.parsed[key] = scrub_speech(
                                    str(result.parsed.get(key) or ""),
                                    spoken,
                                    [],
                                    rejected_target=rejected,
                                )
                    if is_negation(spoken):
                        highlight_spoken = spoken
                    elif model_stop and not task_spoken:
                        highlight_spoken = "不要了"
                    else:
                        highlight_spoken = task_spoken
                    highlights = build_highlights(
                        highlight_spoken,
                        revision.decision,
                        revision.target,
                        rejected_target=previous.target if previous else "",
                    )
                    long_term.remember(uid, highlights)
                    if asking_past:
                        local_lines = long_term.list_highlights(uid)
                        past_lines = local_lines or long_term.recall(
                            uid,
                            spoken,
                            revision.decision,
                            spoken,
                        )
                        past = answer_recall(past_lines)
                        for key in ("speech", "action"):
                            result.parsed[key] = blend_recall(
                                past,
                                str(result.parsed.get(key) or ""),
                            )
                if current and infer_mode == "live" and kind in {"task", "watch"} and result.parsed:
                    live_key = _device_key(token_id, sid)
                    prev = LIVE_LAST.get(live_key) or {}
                    result.parsed = stabilize_live_result(
                        result.parsed,
                        prev.get("direction", ""),
                        prev.get("speech", ""),
                    )
                total_ms = int((time.perf_counter() - req_started) * 1000)
                expired = kind in {"task", "watch"} and frame_age_ms + total_ms > (4000 if infer_mode == "live" else 8000)
                if expired:
                    current = False
                    in_current_generation = False
                    result.parsed = None
                    result.raw_answer = ""
                task_sig = "watch" if kind == "watch" else f"{kind}:{revision.intent}:{revision.target or revision.main_task}"
                if in_current_generation and turn and result.parsed is not None:
                    _remember_visual(
                        live_key,
                        route,
                        turn,
                        str(result.parsed.get("direction") or ""),
                        task_sig=task_sig,
                    )
                other = _other_visual(live_key, route)
                same_task = bool(other) and (str(other.get("task_sig") or "") == task_sig)
                conflict = bool(
                    in_current_generation
                    and result.parsed
                    and same_task
                    and directions_conflict(
                        str(result.parsed.get("direction") or ""),
                        str(other.get("direction") or ""),
                    )
                )
                if conflict and result.parsed is not None:
                    result.parsed["speech"] = CONFLICT_LINE
                    result.parsed["action"] = CONFLICT_LINE
                    safety = {**safety, "status": "conflict", "approved": False}
                speak = speak_this_turn(
                    route,
                    turn,
                    int(other.get("turn") or 0) if other else 0,
                    conflict,
                )
                if safety.get("approved") is False and result.parsed is not None:
                    fallback = CONFLICT_LINE if conflict else UNCONFIRMED
                    result.parsed.update(speech=fallback, action=fallback, direction="未确定",
                                         confidence="low", risk_level="high", target_visible=False,
                                         target_match="absent", candidate_description="")
                    result.raw_answer = ""
                # Commit completion and stabilization only after every safety gate.
                found = bool(result.parsed) and kind == "task" and not topic and object_found(result.parsed, revision.intent)
                completed = control == "complete"
                stage = "completed" if completed else (search_stage(result.parsed or {}, revision.intent) if kind == "task" and not topic else "")
                if completed and current:
                    previous.done = True
                    previous.search_status = "completed"
                    memory_store.save(previous)
                if completed:
                    result.parsed["task_decision"] = "done"
                elif found:
                    result.parsed["task_decision"] = "located"
                pending = stage in {"candidate", "located"} or bool(previous and not previous.done
                    and previous.search_status in {"candidate", "located"} and revision.decision == "keep" and not control)
                if safety.get("approved") is False or (result.parsed and result.parsed.get("risk_level") == "high"):
                    pending = False
                if current and kind == "task" and (task_spoken or revision.main_task):
                    remembered = apply_revision(previous, revision, sid)
                    remembered.done = False
                    remembered.search_status = previous.search_status if pending and stage not in {"candidate", "located", "completed"} else (stage or "searching")
                    memory_store.save(remembered)
                if current and infer_mode == "live" and kind in {"task", "watch"} and result.parsed:
                    LIVE_LAST[live_key] = {
                        "direction": str(result.parsed.get("direction") or ""),
                        "speech": str(result.parsed.get("speech") or result.parsed.get("action") or ""),
                    }
                if spoken and in_current_generation and result.status == "ok" and result.parsed:
                    chat_turns.complete(live_key, result.parsed.get("speech") or "", turn)
                parsed_out = result.parsed or {}
                monitor.record_infer(
                    status=result.status,
                    mode=infer_mode,
                    kind=kind,
                    route=route,
                    model=result.model,
                    direction=str(parsed_out.get("direction") or ""),
                    confidence=str(parsed_out.get("confidence") or ""),
                    risk_level=str(parsed_out.get("risk_level") or ""),
                    found=found,
                    spoken_text=spoken,
                    speech=str(parsed_out.get("speech") or parsed_out.get("action") or ""),
                    error=result.error,
                    total_ms=int((time.perf_counter() - req_started) * 1000),
                    classify_ms=classify_ms,
                    vlm_ms=result.latency_ms,
                    usage=result.usage,
                    image_meta=image_meta,
                    frame_id=frame_id,
                    session_id=sid,
                    client=client,
                )
                return {
                    "status": result.status,
                    "safety_review": safety,
                    "expired": expired,
                    "timings": {"server_ms": int((time.perf_counter() - req_started) * 1000), "classify_ms": classify_ms, "vision_ms": result.latency_ms, "frame_age_ms": frame_age_ms + int((time.perf_counter() - req_started) * 1000)},
                    "result": result.parsed,
                    "raw_answer": result.raw_answer,
                    "error": result.error,
                    "latency_ms": result.latency_ms,
                    "profile": result.profile,
                    "model": result.model,
                    "usage": result.usage,
                    "highlights": highlights,
                    "memory": long_term.grouped(uid) if uid else {
                        "kept": [],
                        "finds": [],
                        "corrections": [],
                    },
                    "sensors": {
                        "camera": (not model_stop) and kind in {"task", "watch"},
                        "tof": (not model_stop) and kind == "task" and not completed,
                    },
                    "speak": in_current_generation and speak and (current or conflict),
                    "state_current": current,
                    "understanding": {
                        "kind": kind,
                        "agent": "model2" if route == "model2" or kind == "chat" else "vision",
                        "label": (
                            "看眼前"
                            if kind == "watch"
                            else (
                                "问以前"
                                if asking_past
                                else ("先停下" if model_stop else (understood.get("label") or "闲聊"))
                            )
                        ),
                        "summary": understood.get("summary") or "",
                        "detail": topic,
                        "source": "model" if model_intent else "rule",
                    },
                    "task": {
                        "session_id": sid,
                        "decision": "watch" if kind == "watch" else ("done" if completed else ("located" if found else revision.decision)),
                        "found": completed,
                        "located": found,
                        "stage": stage,
                        "completed": completed,
                        "awaiting_confirmation": pending and not completed,
                        "target": revision.target,
                        "reason": "没有寻找任务，继续看眼前" if kind == "watch" else revision.reason,
                        "main_task": "" if kind == "watch" or completed else revision.main_task,
                        "intent": "general_help" if kind == "watch" else revision.intent,
                        "question": question_used,
                        "spoken_text": spoken,
                        "client": str(client or "").strip()[:32],
                    },
                }
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        finally:
            if held is not None:
                held.release()

    @app.post("/tts")
    async def tts(
        request: Request,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        verify_token(x_app_token, authorization)
        payload = await _read_json(request, detail="请提交 JSON，包含 text 字段")
        text = str((payload or {}).get("text") or "").strip()[:200]
        if not text:
            raise HTTPException(status_code=400, detail="缺少播报文本")
        tts_started = time.perf_counter()
        try:
            audio = await synthesize_speech(text)
        except SpeechUnavailable as exc:
            monitor.record_tts(status="error", latency_ms=int((time.perf_counter() - tts_started) * 1000), text_len=len(text), error="unavailable")
            raise HTTPException(
                status_code=501,
                detail="未安装 edge-tts。可执行 pip install edge-tts，或改用微信同声传译插件。",
            ) from exc
        except SpeechFailed as exc:
            monitor.record_tts(status="error", latency_ms=int((time.perf_counter() - tts_started) * 1000), text_len=len(text), error="failed")
            raise HTTPException(status_code=503, detail="语音合成失败") from exc
        monitor.record_tts(
            status="ok",
            latency_ms=int((time.perf_counter() - tts_started) * 1000),
            text_len=len(text),
            audio_kb=len(audio) / 1024.0,
        )
        return Response(content=audio, media_type="audio/mpeg")

    @app.post("/asr")
    async def transcribe_audio(
        audio: UploadFile = File(...),
        session_id: str = Form(""),
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        token_id = verify_token(x_app_token, authorization)
        if not asr_service.enabled:
            raise HTTPException(
                status_code=501,
                detail="未配置语音识别。请设置 ASR_API_BASE_URL，例如硅基流动 SenseVoice。",
            )
        content = await _read_limited(audio, asr_limit, "音频过大，请缩短录音后重试")
        if not content:
            raise HTTPException(status_code=400, detail="音频为空")
        lock = ASR_LOCKS[_device_key(token_id, session_id[:128]) if session_id else token_id]
        if lock.locked():
            raise HTTPException(status_code=429, detail="上一段语音仍在识别中，请稍后重试")
        async with lock:
            asr_started = time.perf_counter()
            try:
                out = await asr_service.transcribe(content, audio.filename or "audio.mp3")
                monitor.record_asr(
                    status="ok",
                    latency_ms=int(out.get("latency_ms") or (time.perf_counter() - asr_started) * 1000),
                    text=str(out.get("text") or ""),
                    audio_kb=len(content) / 1024.0,
                )
                return out
            except ASRServiceError as exc:
                monitor.record_asr(status="error", latency_ms=int((time.perf_counter() - asr_started) * 1000),
                                   audio_kb=len(content) / 1024.0, error=exc.code)
                raise HTTPException(status_code=429 if exc.code == "asr_rate_limited" else 503,
                                    detail={"code": exc.code, "message": str(exc)}) from exc
            except Exception as exc:
                monitor.record_asr(
                    status="error",
                    latency_ms=int((time.perf_counter() - asr_started) * 1000),
                    audio_kb=len(content) / 1024.0,
                    error=str(exc),
                )
                raise HTTPException(status_code=502, detail=f"语音识别失败：{exc}") from exc

    @app.get("/highlights")
    def highlights(
        user_id: str = "",
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
        memory_key: str = Header(default="", alias="X-Memory-Key"),
    ):
        verify_token(x_app_token, authorization)
        uid = _scoped_user(user_id, memory_key, required=True)
        return {
            "highlights": long_term.list_highlights(uid),
            "memory": long_term.grouped(uid),
        }

    @app.delete("/highlights")
    def forget_highlights(
        user_id: str = "",
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
        memory_key: str = Header(default="", alias="X-Memory-Key"),
    ):
        verify_token(x_app_token, authorization)
        uid = _scoped_user(user_id, memory_key, required=True)
        long_term.forget(uid)
        return {"highlights": [], "memory": long_term.grouped(uid)}

    @app.post("/journal/remember")
    async def journal_remember(
        request: Request,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        """24 小时正文留在手机上。这里不落库，也不转发给记忆张量。"""
        verify_token(x_app_token, authorization)
        body = await _read_json(request)
        text = str(body.get("text") or "").strip()[:200]
        if not text:
            raise HTTPException(status_code=400, detail="没有要记的话")
        return {"stored_on": "phone"}

    @app.post("/journal/ask")
    async def journal_ask(
        request: Request,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        """从手机传来的 24 小时记要里检索，再让模型只根据这些记要回答。"""
        verify_token(x_app_token, authorization)
        body = await _read_json(request)
        question = str(body.get("question") or "").strip()[:200]
        notes = body.get("notes") if isinstance(body.get("notes"), list) else []
        memories = texts_for_question(question, notes)
        speech = await asyncio.to_thread(runner.reply_from_notes, question, memories)
        return {"speech": speech, "memories": memories, "stored_on": "phone"}

    @app.post("/journal/act")
    async def journal_act(
        request: Request,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        """语音转成文字之后：问句从记要里调，其他原话记下来。"""
        verify_token(x_app_token, authorization)
        body = await _read_json(request)
        text = str(body.get("text") or "").strip()[:200]
        if not text:
            raise HTTPException(status_code=400, detail="没有听到话")
        if looks_like_journal_question(text):
            notes = body.get("notes") if isinstance(body.get("notes"), list) else []
            memories = texts_for_question(text, notes)
            speech = await asyncio.to_thread(runner.reply_from_notes, text, memories)
            return {
                "action": "ask",
                "heard": text,
                "speech": speech,
                "memories": memories,
                "stored_on": "phone",
            }
        return {"action": "save", "heard": text, "speech": "已经记下。", "stored_on": "phone"}

    @app.get("/monitor/summary")
    def monitor_summary(
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        verify_token(x_app_token, authorization)
        return monitor.summary()

    @app.get("/monitor/events")
    def monitor_events(
        limit: int = 50,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        verify_token(x_app_token, authorization)
        return {"events": monitor.recent_events(limit=limit)}

    @app.get("/monitor/frame/{frame_id}")
    def monitor_frame(
        frame_id: str,
        x_app_token: str = Header(default="", alias="X-App-Token"),
        authorization: str = Header(default=""),
    ):
        verify_token(x_app_token, authorization)
        item = monitor.get_frame(frame_id)
        if item is None:
            raise HTTPException(status_code=404, detail="画面已过期或不存在")
        data, media_type, _ = item
        return Response(
            content=data,
            media_type=media_type,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    if os.path.isdir(MONITOR_DIR):

        @app.get("/monitor", include_in_schema=False)
        def monitor_entry():
            return RedirectResponse(url="/monitor/", status_code=307)

        app.mount("/monitor", StaticFiles(directory=MONITOR_DIR, html=True), name="monitor")

    if os.path.isdir(GLASSES_DIR):

        @app.get("/", include_in_schema=False)
        def root_entry():
            return RedirectResponse(url="/glasses/", status_code=307)

        @app.get("/glasses", include_in_schema=False)
        def glasses_entry():
            return RedirectResponse(url="/glasses/", status_code=307)

        app.mount("/glasses", StaticFiles(directory=GLASSES_DIR, html=True), name="glasses")

    if os.path.isdir(PHONE_DIR):

        @app.get("/phone", include_in_schema=False)
        def phone_entry():
            return RedirectResponse(url="/phone/", status_code=307)

        app.mount("/phone", StaticFiles(directory=PHONE_DIR, html=True), name="phone")

    if os.path.isdir(BENCH_DIR):

        @app.get("/bench", include_in_schema=False)
        def bench_entry():
            return RedirectResponse(url="/bench/", status_code=307)

        app.mount("/bench", StaticFiles(directory=BENCH_DIR, html=True), name="bench")

    from services.mcp_api import install_mcp
    install_mcp(app, runner, required_token, upload_limit)
    return app


def _build_asr_handler(runner: MiniCPMOAccessibilityRunner) -> ASRHandler:
    if runner.mock:
        return ASRHandler(mock=True)
    explicit_base = os.getenv("ASR_API_BASE_URL", "").strip()
    model_base = os.getenv("MODEL_API_BASE_URL", "").strip()
    model_key = os.getenv("MODEL_API_KEY", "").strip()
    if not model_base:
        primary = getattr(runner, "gateway", None)
        profile = None
        if primary is not None:
            profile = primary.profiles.get(primary.default_profile)
        if profile is not None:
            model_base = profile.base_url
            model_key = model_key or profile.api_key
    base = explicit_base or model_base
    host = urlsplit(base).hostname or ""
    silicon = host in {"api.siliconflow.cn", "api.siliconflow.com"}
    mimo = host == "api.xiaomimimo.com"
    same_origin = bool(base and model_base) and urlsplit(base).netloc == urlsplit(model_base).netloc and urlsplit(base).scheme == urlsplit(model_base).scheme
    key = os.getenv("ASR_API_KEY", "").strip()
    if not key and (not explicit_base or same_origin):
        key = model_key
    model = os.getenv("ASR_MODEL", "").strip()
    if silicon and (not model or model == "whisper-1"):
        model = "FunAudioLLM/SenseVoiceSmall"
    elif mimo:
        model = model or "mimo-v2.5-asr"
    if explicit_base or ((silicon or mimo) and key):
        return ASRHandler(mock=False, base_url=base, api_key=key,
                          model=model or "whisper-1", provider="mimo" if mimo else "")
    return ASRHandler(mock=False, base_url="")


def _build_task_store() -> TaskMemoryStore:
    global TASK_STORE
    if TASK_STORE is None:
        db_path = os.getenv("TASK_DB_PATH", "task_memory.sqlite").strip()
        TASK_STORE = TaskMemoryStore(db_path=db_path)
    return TASK_STORE


def parse_args():
    parser = argparse.ArgumentParser(description="看见下一步：独立应用 API 服务")
    parser.add_argument("--config", default=os.getenv("MODEL_CONFIG_PATH", "model_profiles.json"))
    parser.add_argument("--profile", default=os.getenv("MODEL_PROFILE", ""))
    parser.add_argument("--api-url", default=os.getenv("MODEL_API_BASE_URL", ""))
    parser.add_argument("--api-key", default="", help="建议改用 MODEL_API_KEY 环境变量。")
    parser.add_argument("--api-key-env", default="MODEL_API_KEY")
    parser.add_argument("--model", default=os.getenv("MODEL_NAME", ""))
    parser.add_argument("--timeout", default=None, type=int)
    parser.add_argument("--backend", default="api", choices=["api", "openai_compatible", "mock"])
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--app-token", default=os.getenv("APP_TOKEN", ""), help="小程序业务口令")
    parser.add_argument(
        "--max-upload-bytes",
        default=int(os.getenv("MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES)),
        type=int,
    )
    parser.add_argument("--ssl-certfile", default=os.getenv("SSL_CERTFILE", ""))
    parser.add_argument("--ssl-keyfile", default=os.getenv("SSL_KEYFILE", ""))
    return parser.parse_args()


if __name__ == "__main__":
    import uvicorn

    args = parse_args()
    runner = MiniCPMOAccessibilityRunner(
        mock=args.mock,
        backend="mock" if args.mock else args.backend,
        config_path=args.config,
        profile=args.profile,
        api_url=args.api_url,
        api_key=args.api_key,
        api_key_env=args.api_key_env,
        model_name=args.model,
        timeout=args.timeout,
    )
    runner.load()
    run_kwargs = {}
    if args.ssl_certfile and args.ssl_keyfile:
        run_kwargs["ssl_certfile"] = args.ssl_certfile
        run_kwargs["ssl_keyfile"] = args.ssl_keyfile
    uvicorn.run(
        create_app(runner, app_token=args.app_token, max_upload_bytes=args.max_upload_bytes),
        host=args.host,
        port=args.port,
        **run_kwargs,
    )
