(function () {
  const LIVE_MS = 100;
  const SPEAK_GAP_MS = 4000;
  const SWIPE_THRESHOLD = 24;
  const UP_COOLDOWN_MS = 300;
  const DEFAULT_QUESTION = "请判断当前是否安全，并告诉我目标在哪个方向。";
  const SAFETY = "朝前看，我说哪边、近不近。";
  const SILENCE_MS = 600;
  const cues = VoiceGuide.words;
  const guide = VoiceGuide.create();
  const checkLighting = VoiceGuide.lightingMonitor();
  const MODE_LABELS = {
    idle: "待机",
    vision: "视觉识别",
    precise: "精确确认",
    voice: "语音识别",
  };

  const els = {
    screen: document.getElementById("phone-screen"),
    header: document.getElementById("header"),
    status: document.getElementById("status"),
    modeBadge: document.getElementById("mode-badge"),
    speech: document.getElementById("speech"),
    meta: document.getElementById("meta"),
    preview: document.getElementById("preview"),
    gate: document.getElementById("gate"),
    settings: document.getElementById("settings"),
    startBtn: document.getElementById("start-btn"),
    gateSettings: document.getElementById("gate-settings"),
    talkBtn: document.getElementById("talk-btn"),
    preciseBtn: document.getElementById("precise-btn"),
    stopBtn: document.getElementById("stop-btn"),
    apiInput: null,
    saveSettings: document.getElementById("save-settings"),
    closeSettings: document.getElementById("close-settings"),
  };

  const state = {
    mode: "idle",
    running: false,
    inferring: false,
    inflightCount: 0,
    lastUpTransitionAt: 0,
    taskEpoch: 0,
    mediaEpoch: 0,
    cancelling: false,
    recording: false,
    holding: false,
    holdToRelease: false,
    holdToken: null,
    ending: false,
    stopTimer: null,
    stream: null,
    timer: null,
    sessionId: sessionId(),
    sensors: { camera: false, tof: false },
    tofMm: "",
    question: DEFAULT_QUESTION,
    mainTask: "",
    finishedLabel: "",
    searchPending: false,
    lastResult: null,
    lastSpeakAt: 0,
    holdLiveSpeech: 0,
    lastSpoken: "",
    audio: null,
    mediaRecorder: null,
    chunks: [],
    pressAt: 0,
    tapToTalk: false,
    silence: null,
    listenTimer: null,
    audioCtx: null,
    voiceTurn: 0,
    lastSpeechFailure: "",
    pendingSpeech: [],
    helpOpen: false,
    helpPaused: false,
    lastHelpOfferAt: 0,
    metrics: {},
    liveEpoch: 0,
    enteringVision: false,
    liveController: null,
  };

  dropUnchosenRemoteApi();

  if (els.startBtn) els.startBtn.addEventListener("click", enterVisionMode);
  const help = Assist.controller(localStorage);
  let helpTimer = null;
  let dialogReturnFocus = null;
  const openSettingsBtn = document.getElementById("open-settings");
  if (openSettingsBtn) openSettingsBtn.addEventListener("click", () => openSettings(false));
  if (els.gateSettings) els.gateSettings.addEventListener("click", () => openSettings(true));
  if (els.saveSettings) els.saveSettings.addEventListener("click", saveSettings);
  if (els.closeSettings) els.closeSettings.addEventListener("click", () => closeSettings(false));
  if (els.preciseBtn) els.preciseBtn.addEventListener("click", runPreciseConfirm);
  if (els.stopBtn) els.stopBtn.addEventListener("click", exitToIdle);
  const cancelTaskBtn = document.getElementById("cancel-task");
  if (cancelTaskBtn) cancelTaskBtn.addEventListener("click", cancelTask);
  if (els.talkBtn) bindHold(els.talkBtn, beginTalk, endTalk);
  bindScreenGestures(els.screen);
  document.addEventListener("keydown", onKeyDown);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopLiveTimer();
      guide.cancel();
      if (state.holding || state.recording || state.ending) exitToIdle({announce: false});
    } else if (state.running && state.mode === "vision" && !state.recording) {
      startLiveTimer(true);
    }
  });

  function storedApi() {
    return (localStorage.getItem("glassesApi") || "").replace(/\/$/, "");
  }

  function dropUnchosenRemoteApi() {
    if (localStorage.getItem("glassesApiChosen") === "1") return;
    const base = storedApi();
    if (!base) return;
    try {
      if (new URL(base, location.origin).origin !== location.origin) {
        localStorage.removeItem("glassesApi");
      }
    } catch (error) {
      localStorage.removeItem("glassesApi");
    }
  }

  function settings() {
    const chosen = localStorage.getItem("glassesApiChosen") === "1";
    return {
      apiBaseUrl: chosen ? storedApi() : "",
      appToken: localStorage.getItem("glassesToken") || "",
    };
  }

  function memoryKey() {
    let key = localStorage.getItem("glassesMemoryKey") || "";
    if (key.length >= 16 && key.length <= 128) return key;
    const bytes = new Uint8Array(24);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(bytes);
    else {
      for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    }
    key = Array.from(bytes, (item) => item.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("glassesMemoryKey", key);
    return key;
  }

  function userId() {
    let id = localStorage.getItem("glassesUserId");
    if (!id) {
      id = `u${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
      localStorage.setItem("glassesUserId", id);
    }
    return id;
  }

  const NOTE_TTL_MS = 24 * 60 * 60 * 1000;

  function readStoredNotes() {
    let prev = [];
    try {
      prev = JSON.parse(localStorage.getItem("memoryHighlights") || "[]");
    } catch (error) {
      prev = [];
    }
    const now = Date.now();
    const fresh = (Array.isArray(prev) ? prev : [])
      .map((item) => {
        if (item && typeof item === "object" && item.text) {
          return { text: String(item.text).trim(), at: Number(item.at) || 0 };
        }
        return null;
      })
      .filter((item) => item && item.text && now - item.at <= NOTE_TTL_MS)
      .slice(0, 20);
    localStorage.setItem("memoryHighlights", JSON.stringify(fresh));
    return fresh;
  }

  function saveHighlights(items) {
    const incoming = Array.isArray(items) ? items.map((item) => String(item || "").trim()).filter(Boolean) : [];
    const now = Date.now();
    const stored = readStoredNotes();
    incoming.forEach((text) => {
      const found = stored.find((item) => item.text === text);
      if (found) found.at = now;
      else stored.unshift({ text, at: now });
    });
    localStorage.setItem("memoryHighlights", JSON.stringify(stored.filter((item) => now - item.at <= NOTE_TTL_MS).slice(0, 20)));
    refreshHighlights();
  }

  function fillMemoryList(id, items) {
    const list = document.getElementById(id);
    if (!list) return;
    const rows = Array.isArray(items) ? items.map((item) => String(item || "").trim()).filter(Boolean) : [];
    list.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.className = "empty";
      empty.textContent = "还没有。";
      list.appendChild(empty);
      return;
    }
    rows.slice(0, 20).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      list.appendChild(li);
    });
  }

  function renderMemory(memory, mainTask) {
    const groups = memory || {};
    fillMemoryList("kept-list", groups.kept);
    fillMemoryList("find-list", groups.finds);
    fillMemoryList("fix-list", groups.corrections);
    const now = document.getElementById("memory-now");
    const goal = displayGoal(mainTask);
    if (now) {
      if (goal && state.searchPending) now.textContent = `待你确认：${goal}`;
      else if (goal) now.textContent = `正在找：${goal}`;
      else if (state.finishedLabel) now.textContent = `已经找到：${state.finishedLabel}`;
      else now.textContent = "正在找：还没有";
    }
    const cancel = document.getElementById("cancel-task");
    if (cancel) cancel.hidden = !goal;
  }

  async function refreshHighlights() {
    try {
      const res = await fetch(`${apiUrl("/highlights")}?user_id=${encodeURIComponent(userId())}`, {
        headers: headers(),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) return;
      renderMemory(payload.memory, state.mainTask);
    } catch (error) {
      /* 后台暂时读不到时，保留刚才画上的重点。 */
    }
  }

  function sessionId() {
    let id = localStorage.getItem("glassesSessionId");
    if (!id) {
      id = `g${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
      localStorage.setItem("glassesSessionId", id);
    }
    return id;
  }

  function apiUrl(path) {
    return path.charAt(0) === "/" ? path : `/${path}`;
  }

  function showHeard(text) {
    const heard = document.getElementById("heard");
    if (heard) heard.textContent = text ? `听到：${text}` : "";
  }

  function headers(extra) {
    const next = extra ? Object.assign({}, extra) : {};
    next["X-Memory-Key"] = memoryKey();
    return next;
  }

  function setRiskClass(risk) {
    document.body.classList.remove("risk-high", "risk-medium", "risk-low");
    if (risk === "high" || risk === "medium" || risk === "low") {
      document.body.classList.add(`risk-${risk}`);
    }
  }

  function setMode(nextMode) {
    state.mode = nextMode;
    document.body.classList.remove("mode-idle", "mode-vision", "mode-precise", "mode-voice");
    document.body.classList.add(`mode-${nextMode}`);
    if (els.modeBadge) {
      els.modeBadge.textContent = MODE_LABELS[nextMode] || nextMode;
    }
    updateAccessibleControls();
  }

  function updateAccessibleControls() {
    const idle = state.mode === "idle";
    if (els.preciseBtn) {
      els.preciseBtn.hidden = idle;
      els.preciseBtn.disabled = idle || state.mode !== "vision" || !state.running;
    }
    if (els.stopBtn) {
      els.stopBtn.hidden = idle;
      els.stopBtn.disabled = idle;
    }
  }

  function hapticPulse(pattern) {
    if (navigator.vibrate) navigator.vibrate(pattern);
  }

  function setStatus(text, speech) {
    els.status.textContent = text;
    if (speech) {
      els.speech.textContent = speech;
    }
  }

  function displayGoal(mainTask) {
    return String(mainTask || "").split("；补充")[0].trim();
  }

  const WEATHER_PLACES = /北京|上海|广州|深圳|杭州|成都|重庆|武汉|南京|天津|西安|苏州|[\u4e00-\u9fff]{2,8}市/;

  function skyText(code) {
    const value = Number(code);
    if (value === 0) return "晴";
    if (value <= 3) return "多云";
    if (value <= 48) return "有雾";
    if (value <= 67) return "下雨";
    if (value <= 77) return "下雪";
    if (value <= 82) return "阵雨";
    if (value <= 86) return "阵雪";
    if (value >= 95) return "有雷雨";
    return "天气有变化";
  }

  async function weatherNote(text) {
    const spoken = String(text || "");
    if (!/天气|气温|下雨|降温/.test(spoken) || WEATHER_PLACES.test(spoken)) return "";
    const timer = new AbortController();
    const timeout = setTimeout(() => timer.abort(), 4000);
    try {
      const geo = await fetch("https://get.geojs.io/v1/ip/geo.json", { signal: timer.signal }).then((res) => res.json());
      const lat = Number(geo.latitude);
      const lon = Number(geo.longitude);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) return "";
      const weather = await fetch(
        `https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lon}&current=temperature_2m,weather_code&timezone=auto`,
        { signal: timer.signal }
      ).then((res) => res.json());
      const current = weather.current || {};
      const temp = Math.round(Number(current.temperature_2m));
      if (!Number.isFinite(temp)) return "";
      return `你这边现在${skyText(current.weather_code)}，大约${temp}度。`;
    } catch (error) {
      return "";
    } finally {
      clearTimeout(timeout);
    }
  }

  async function cancelTask() {
    state.asrRequest?.abort();
    state.taskEpoch += 1;
    state.voiceTurn += 1;
    state.pendingSpeech = [];
    state.cancelling = true;
    if (state.ending) await finishTalk(null);
    else if (state.recording || state.holding) await endTalk(true);
    state.holdToken = null;
    state.holding = false;
    const body = new FormData();
    body.append("session_id", state.sessionId || "");
    try {
      const res = await fetch(apiUrl("/task/cancel"), {
        method: "POST",
        headers: headers(),
        body,
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload.detail || "取消失败");
      state.mainTask = "";
      state.finishedLabel = "";
      state.searchPending = false;
      state.question = DEFAULT_QUESTION;
      renderMemory({}, "");
      const speech = payload.speech || "好，这个不找了。";
      if (els.speech) els.speech.textContent = speech;
      setStatus("这次不找了");
      await speak(speech);
    } catch (error) {
      setStatus("取消失败", error.message || "取消失败");
    } finally {
      state.cancelling = false;
    }
  }

  function shortGoal(mainTask) {
    return displayGoal(mainTask)
      .replace(/请|帮我|一下/g, "")
      .replace(/找|买|拿/g, "")
      .replace(/[：:，,。；;]/g, "")
      .trim()
      .slice(0, 12);
  }

  function compactSpeech(text) {
    return String(text || "")
      .replace(/\s+/g, "")
      .replace(/[。．，,、！!？?；;：:]/g, "");
  }

  function shouldSpeak(previous, next) {
    if (!next) return false;
    const nextSpeech = compactSpeech(next.speech || next.action || "");
    if (!nextSpeech) return false;
    if (!previous) return true;
    if (next.risk_level === "high" && previous.risk_level !== "high") return true;
    if (nextSpeech === compactSpeech(previous.speech || previous.action || "")) return false;
    const direction = next.direction || "";
    if (!direction || direction === "未确定" || direction === (previous.direction || "")) return false;
    return true;
  }

  function wrapTaskSpeech(decision, mainTask, speech) {
    const spoken = String(speech || "").trim();
    const goal = shortGoal(mainTask);
    if (!goal || /^注意|先停下|还没看清/.test(spoken) || /正在帮你找|帮你找/.test(spoken)) return spoken;
    if (decision === "switch") return `好，改成找${goal}。${spoken}`;
    if (decision === "refine") return `继续帮你找${goal}。${spoken}`;
    return spoken;
  }

  function vibrate(level) {
    if (!navigator.vibrate) return;
    if (level === "high") navigator.vibrate([80, 60, 220]);
    else if (level === "medium") navigator.vibrate(80);
  }

  const ttsCache = new Map();

  function rememberSpeech(key, url) {
    if (ttsCache.has(key)) URL.revokeObjectURL(ttsCache.get(key));
    ttsCache.delete(key);
    ttsCache.set(key, url);
    while (ttsCache.size > 24) {
      const oldest = ttsCache.keys().next().value;
      URL.revokeObjectURL(ttsCache.get(oldest));
      ttsCache.delete(oldest);
    }
  }

  async function playSpeech(url) {
    state.audio = new Audio(url);
    state.audio.onplaying = () => { state.metrics.response_to_audio_ms = Date.now() - (state.metrics.response_received_at || Date.now()); };
    await state.audio.play();
  }

  async function speak(text, cloudOnly) {
    if (state.recording) return;
    const spoken = String(text || "").trim().slice(0, 200);
    if (!spoken) return;
    stopSpeak();
    const token = state.speakToken;
    if (!cloudOnly && window.speechSynthesis && typeof window.speechSynthesis.getVoices === "function") {
      const voice = window.speechSynthesis.getVoices().find((item) => /^zh/i.test(item.lang));
      if (voice && typeof SpeechSynthesisUtterance !== "undefined") {
        try {
          const utterance = new SpeechSynthesisUtterance(spoken);
          utterance.onstart = () => { state.metrics.response_to_audio_ms = Date.now() - (state.metrics.response_received_at || Date.now()); };
          utterance.voice = voice;
          utterance.lang = voice.lang;
          utterance.onerror = () => { if (token === state.speakToken && !state.recording) speak(spoken, true); };
          window.speechSynthesis.speak(utterance);
          return;
        } catch (error) { /* Fall back to cloud TTS when device speech is unavailable. */ }
      }
    }
    const cached = ttsCache.get(spoken);
    if (cached) {
      ttsCache.delete(spoken);
      ttsCache.set(spoken, cached);
      try {
        if (token !== state.speakToken) return;
        await playSpeech(cached);
        return;
      } catch (error) {
        if (token !== state.speakToken) return;
        /* 缓存播不出来时再向服务要一次 */
      }
    }
    try {
      const res = await fetch(apiUrl("/tts"), {
        method: "POST",
        headers: headers({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text: spoken }),
      });
      if (token !== state.speakToken) return;
      if (!res.ok) throw new Error("tts");
      const blob = await res.blob();
      if (token !== state.speakToken) return;
      const url = URL.createObjectURL(blob);
      rememberSpeech(spoken, url);
      await playSpeech(url);
    } catch (error) {
      if (token !== state.speakToken || !window.speechSynthesis) return;
      const utterance = new SpeechSynthesisUtterance(spoken);
      utterance.lang = "zh-CN";
      utterance.rate = 0.92;
      window.speechSynthesis.speak(utterance);
    }
  }

  function stopSpeak() {
    guide.cancel();
    state.speakToken = (state.speakToken || 0) + 1;
    if (state.audio) {
      state.audio.pause();
      state.audio = null;
    }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
  }

  async function enterVisionMode(options) {
    const announce = !options || options.announce !== false;
    if (state.enteringVision || (state.mode !== "idle" && state.running)) return true;
    state.enteringVision = true;
    state.lastUpTransitionAt = Date.now();
    hapticPulse(40);
    ensureAudioContext();
    setMode("vision");
    const epoch = state.mediaEpoch;
    try {
      const opened = await openCamera({ announce });
      if (epoch !== state.mediaEpoch) return false;
      if (!opened) {
        setMode("idle");
        return false;
      }
      updateAccessibleControls();
      refreshHighlights();
      if (announce) guide.say(cues.vision);
      startLiveTimer(false);
      await openMic({ announce: false });
      if (epoch !== state.mediaEpoch) return false;
      return true;
    } finally {
      state.enteringVision = false;
    }
  }

  async function exitToIdle(options) {
    const announce = !options || options.announce !== false;
    state.taskEpoch += 1;
    stopAssist();
    setMode("idle");
    hapticPulse(100);
    setStatus("已关闭识别", "点按“开始视觉识别”启动摄像头，也可以上滑。");
    setMicLine("语音待命（上滑开启后可用）", true);
    if (announce) guide.say(cues.idle);
  }

  async function runPreciseConfirm() {
    if (state.mode !== "vision" || !state.running || state.recording) return;
    if (Date.now() - state.lastUpTransitionAt < UP_COOLDOWN_MS) return;
    state.lastUpTransitionAt = Date.now();
    setMode("precise");
    stopLiveTimer();
    if (state.liveController) {
      state.liveController.abort();
      state.liveController = null;
    }
    hapticPulse([35, 40, 35]);
    setStatus("精确确认", "正在精确确认眼前画面。");
    guide.say(cues.precise);
    try {
      const announced = await captureAndInfer("precise");
      if (announced === "silent" && state.running && state.mode === "precise") {
        guide.say(cues.afterPrecise);
      } else if (!announced && state.running && state.mode === "precise") {
        await speak("精确确认失败，请重新对准目标。" + cues.afterPrecise);
      }
    } finally {
      if (state.running && state.mode === "precise") {
        setMode("vision");
        state.holdLiveSpeech = Date.now() + 4000;
        startLiveTimer(true);
      }
    }
  }

  function handleGestureSwipe(direction) {
    if (direction === "up") {
      if (state.mode === "idle") return enterVisionMode({ announce: true });
      if (state.mode === "vision") return runPreciseConfirm();
      if (state.mode === "precise") setStatus("正在确认", "正在确认这一帧，可左滑继续说话。");
    } else if (direction === "down") {
      if (state.mode === "vision" || state.mode === "precise" || state.mode === "voice") {
        return exitToIdle({ announce: true });
      }
    } else if (direction === "right" && state.mode !== "idle") {
      hapticPulse(40);
      return cancelTask();
    }
    return null;
  }

  function bindScreenGestures(screen) {
    if (!screen) return;
    let active = null;
    let preferTouch = "ontouchstart" in window || Number(navigator.maxTouchPoints || 0) > 0;
    let suppressClickUntil = 0;
    let suppressClickTarget = null;
    let wheelSumY = 0;
    let wheelSumX = 0;
    let wheelResetTimer = null;
    let wheelCooldownUntil = 0;
    const threshold = () => Math.max(12, Math.min(20, Math.round((screen.clientWidth || 340) * 0.04)));
    const directionOf = (dx, dy) => {
      const x = Math.abs(dx), y = Math.abs(dy);
      if (Math.max(x, y) < threshold()) return "";
      return x > y ? (dx < 0 ? "left" : "right") : (dy < 0 ? "up" : "down");
    };
    const isBlockedControl = (target) => Boolean(target && target.closest &&
      target.closest("#cancel-task, #reconnect-mic, #open-settings, #contact-help, #open-contact-settings, #resume-help, #talk-btn, #precise-btn, #stop-btn, input, textarea, dialog, [role='dialog']"));
    const suppressClick = (gesture) => {
      suppressClickUntil = Date.now() + 400;
      suppressClickTarget = gesture.target;
    };
    screen.addEventListener("click", (event) => {
      const target = suppressClickTarget;
      if (event.detail !== 0 && Date.now() < suppressClickUntil && target &&
          (event.target === target || (target.contains && target.contains(event.target)))) {
        event.preventDefault();
        event.stopPropagation();
        suppressClickUntil = 0;
      }
    }, true);
    const start = (event) => {
      if (event.button !== 0 && event.pointerType === "mouse") return;
      if (event.isPrimary === false || active || isBlockedControl(event.target)) return;
      active = {pointerId: event.pointerId, startX: event.clientX, startY: event.clientY,
        target: event.target, touch: event.touchAdapter, voiceActive: false, handled: false, voiceAt: 0};
    };
    const trigger = (gesture, direction, held) => {
      if (!direction) return;
      if (direction === "left") {
        if (state.mode !== "vision" && state.mode !== "precise") return;
        gesture.voiceActive = true;
        gesture.voiceAt = Date.now();
        gesture.handled = true;
        suppressClick(gesture);
        hapticPulse(30);
        ensureAudioContext();
        beginTalk({holdToRelease: held});
      } else {
        gesture.handled = true;
        suppressClick(gesture);
        hapticPulse(20);
        handleGestureSwipe(direction);
      }
    };
    const move = (event) => {
      if (!active || active.pointerId !== event.pointerId) return;
      const dx = event.clientX - active.startX, dy = event.clientY - active.startY;
      if (event.cancelable && (Math.abs(dx) > 5 || Math.abs(dy) > 5)) event.preventDefault();
      const direction = directionOf(dx, dy);
      if (active.handled || !direction) return;
      trigger(active, direction, true);
      // A tap must still deliver its click to the original button.
      if (active.handled && !active.touch) {
        try { screen.setPointerCapture(event.pointerId); } catch { /* Window handles release. */ }
      }
    };
    const finish = (event) => {
      if (!active || active.pointerId !== event.pointerId) return;
      const gesture = active;
      active = null;
      if (gesture.voiceActive) {
        if (event.cancelable) event.preventDefault();
        // A quick flick starts a sentence; holding still supports release-to-send.
        if (Date.now() - gesture.voiceAt < 250) {
          state.holdToRelease = false;
          showListening();
          if (state.recording && state.mediaRecorder) startSilenceWatch(state.stream);
        } else {
          endTalk(false);
        }
        return;
      }
      if (!gesture.handled) trigger(gesture, directionOf(event.clientX - gesture.startX, event.clientY - gesture.startY), false);
      if (gesture.handled && event.cancelable) event.preventDefault();
    };
    const cancel = (event) => {
      if (!active || (event && active.pointerId !== event.pointerId)) return;
      const voice = active.voiceActive;
      active = null;
      if (voice) endTalk(true);
    };
    const pointer = (callback) => (event) => {
      if (preferTouch && event.pointerType === "touch") return;
      callback(event);
    };
    screen.addEventListener("pointerdown", pointer(start));
    screen.addEventListener("pointermove", pointer(move), {passive:false});
    screen.addEventListener("pointerup", pointer(finish));
    screen.addEventListener("pointercancel", pointer(cancel));
    window.addEventListener("pointermove", pointer(move), {passive:false});
    window.addEventListener("pointerup", pointer(finish));
    window.addEventListener("pointercancel", pointer(cancel));
    window.addEventListener("blur", () => cancel());
    const adapt = (event, touch) => ({pointerId: `touch:${touch.identifier}`, pointerType:"touch", touchAdapter:true,
      clientX:touch.clientX, clientY:touch.clientY, target:event.target, cancelable:event.cancelable,
      preventDefault:() => event.preventDefault()});
    screen.addEventListener("touchstart", (event) => {
      preferTouch = true;
      if (event.touches.length !== 1) { cancel(); return; }
      if (active && !active.touch) cancel();
      start(adapt(event, event.changedTouches[0]));
    }, {capture:true, passive:false});
    const touchMove = (event) => {
      if (event.touches.length > 1) { cancel(); return; }
      for (const touch of Array.from(event.changedTouches || [])) move(adapt(event, touch));
    };
    const touchEnd = (event) => {
      for (const touch of Array.from(event.changedTouches || [])) finish(adapt(event, touch));
    };
    const touchCancel = () => cancel();
    screen.addEventListener("touchmove", touchMove, {capture:true, passive:false});
    screen.addEventListener("touchend", touchEnd, {capture:true, passive:false});
    screen.addEventListener("touchcancel", touchCancel, {capture:true, passive:false});
    window.addEventListener("touchmove", touchMove, {capture:true, passive:false});
    window.addEventListener("touchend", touchEnd, {capture:true, passive:false});
    window.addEventListener("touchcancel", touchCancel, {capture:true, passive:false});
    screen.addEventListener("wheel", (event) => {
      if (isBlockedControl(event.target)) return;
      if (event.cancelable) event.preventDefault();
      const now = Date.now();
      if (now < wheelCooldownUntil) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? (screen.clientHeight || 600) : 1;
      wheelSumY += (event.deltaY || 0) * unit;
      wheelSumX += (event.deltaX || 0) * unit;
      if (wheelResetTimer) clearTimeout(wheelResetTimer);
      wheelResetTimer = setTimeout(() => {wheelSumY = 0; wheelSumX = 0;}, 140);
      if (Math.abs(wheelSumY) >= SWIPE_THRESHOLD + 12 && Math.abs(wheelSumY) >= Math.abs(wheelSumX)) {
        const direction = wheelSumY > 0 ? "up" : "down";
        wheelSumY = 0; wheelSumX = 0; wheelCooldownUntil = now + 400;
        handleGestureSwipe(direction);
      }
    }, {passive:false});
  }

  function stopAssist() {
    state.mediaEpoch += 1;
    state.enteringVision = false;
    if (state.liveController) {
      state.liveController.abort();
      state.liveController = null;
    }
    checkLighting(null);
    state.asrRequest?.abort();
    state.running = false;
    state.pendingSpeech = [];
    stopLiveTimer();
    stopSpeak();
    if (state.recording || state.holding) endTalk(true);
    if (state.stream) {
      state.stream.getTracks().forEach((track) => track.stop());
      state.stream = null;
    }
    els.preview.srcObject = null;
    els.preview.classList.remove("is-live");
    if (els.meta) els.meta.textContent = "";
    showHeard("");
    if (els.preciseBtn) els.preciseBtn.disabled = true;
    if (els.stopBtn) els.stopBtn.disabled = true;
    if (els.gate) {
      els.gate.classList.remove("hidden");
      els.gate.removeAttribute("hidden");
      els.gate.removeAttribute("aria-hidden");
    }
    setRiskClass("");
    setStatus("已关闭识别", "点按“开始视觉识别”启动摄像头，也可以上滑。");
  }

  function startLiveTimer(skipImmediate) {
    stopLiveTimer();
    if (!state.running || state.mode !== "vision" || state.helpOpen || state.helpPaused) return;
    const epoch = state.liveEpoch;
    const tick = async () => {
      if (epoch !== state.liveEpoch || !state.running || state.mode !== "vision" || state.recording) return;
      await captureAndInfer("live");
      if (epoch === state.liveEpoch && state.running && state.mode === "vision" && !state.recording) {
        state.timer = setTimeout(tick, LIVE_MS);
      }
    };
    state.timer = setTimeout(tick, skipImmediate ? LIVE_MS : 0);
  }

  function stopLiveTimer() {
    state.liveEpoch += 1;
    if (state.timer) {
      clearTimeout(state.timer);
      state.timer = null;
    }
  }

  function grabFrame(quality, mode) {
    const video = els.preview;
    const canvas = document.createElement("canvas");
    const w = video.videoWidth || 960;
    const h = video.videoHeight || 540;
    const scale = Math.min(1, (mode === "live" ? 640 : 1280) / Math.max(w, h, 1));
    canvas.width = Math.max(1, Math.round(w * scale));
    canvas.height = Math.max(1, Math.round(h * scale));
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    if (mode === "live") {
      const warning = checkLighting(canvas);
      if (warning) {
        setStatus("画面光线异常", warning);
        guide.say(warning);
      }
    }
    return new Promise((resolve, reject) => {
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error("拍照失败"))),
        "image/jpeg",
        quality
      );
    });
  }

  async function captureAndInfer(mode, spokenText, queuedTurn) {
    const spoken = spokenText || "";
    if (handleHelpCommand(spoken)) return;
    if (state.helpOpen || state.helpPaused) return;
    if (!state.running || state.recording || state.cancelling) return;
    if (spoken && queuedTurn === undefined && (state.inflightCount >= 2 || state.pendingSpeech.length)) {
      if (state.pendingSpeech.length >= 3) {
        setStatus("正在处理前面的话", "我还在处理前面的话，请稍等。");
        return;
      }
      state.pendingSpeech.push({text: spoken, turn: state.voiceTurn, epoch: state.taskEpoch});
      drainSpeechQueue();
      return;
    }
    if (state.inferring && mode !== "precise") return;
    if (!els.preview.videoWidth) {
      if (mode === "precise" && spoken) {
        setStatus("没有画面", cues.noPicture);
        await speak(cues.noPicture);
      }
      return;
    }
    state.inflightCount += 1;
    state.inferring = state.inflightCount > 0;
    const epoch = state.taskEpoch;
    const voiceTurn = queuedTurn === undefined ? state.voiceTurn : queuedTurn;
    const hunting = shortGoal(state.mainTask);
    if (mode === "precise") {
      setStatus(hunting ? `正在帮你找${hunting}` : "再看一眼");
    }
    const captureAt = Date.now();
    const deadline = mode === "live" ? 4000 : 8000;
    const controller = new AbortController();
    if (mode === "live") state.liveController = controller;
    const requestTimer = setTimeout(() => controller.abort(), deadline);
    try {
      const blob = await grabFrame(mode === "precise" ? 0.86 : 0.6, mode);
      const body = new FormData();
      body.append("image", blob, "scene.jpg");
      body.append("question", state.question || DEFAULT_QUESTION);
      body.append("mode", mode);
      body.append("session_id", state.sessionId);
      body.append("user_id", userId());
      body.append("spoken_text", spoken);
      body.append("client", "glasses");
      body.append("frame_age_ms", String(Date.now() - captureAt));
      const notes = await weatherNote(spoken);
      if (notes) body.append("web_notes", notes);
      if (state.sensors.tof && state.tofMm) {
        body.append("tof_mm", state.tofMm);
      }
      if (epoch !== state.taskEpoch) return;
      let res = await fetch(apiUrl("/infer"), {
        method: "POST",
        headers: headers(),
        body,
        signal: controller.signal,
      });
      for (let retry = 0; retry < 2 && res.status === 429 && mode === "precise"; retry += 1) {
        if (epoch !== state.taskEpoch || Date.now() - captureAt > deadline - 300) break;
        await new Promise((resolve) => setTimeout(resolve, 250));
        if (epoch !== state.taskEpoch) return;
        res = await fetch(apiUrl("/infer"), {
          method: "POST",
          headers: headers(),
          body,
          signal: controller.signal,
        });
      }
      if (res.status === 429) {
        if (mode === "precise") throw new Error(cues.busy);
        return;
      }
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload.detail || `识别失败 ${res.status}`);
      state.metrics = {capture_upload_reply_ms: Date.now() - captureAt, server: payload.timings || {}};
      if (Date.now() - captureAt > deadline || payload.expired) return;
      if (
        epoch === state.taskEpoch &&
        voiceTurn === state.voiceTurn &&
        !state.recording &&
        !state.helpOpen &&
        !state.helpPaused &&
        (mode !== "live" || state.mode === "vision")
      ) {
        return handlePayload(payload, mode);
      }
    } catch (error) {
      if (epoch === state.taskEpoch && voiceTurn === state.voiceTurn && !state.recording && mode === "precise") {
        const message = error.name === "AbortError" ? "这次看图超时，继续看新的画面。" : (error.message || "识别失败");
        setStatus("识别失败", message);
        await speak(state.mode === "precise" ? message + " " + cues.afterPrecise : message);
        return true;
      }
    } finally {
      clearTimeout(requestTimer);
      if (state.liveController === controller) state.liveController = null;
      state.inflightCount = Math.max(0, state.inflightCount - 1);
      state.inferring = state.inflightCount > 0;
      drainSpeechQueue();
    }
  }

  function drainSpeechQueue() {
    if (!state.running || state.recording || state.cancelling) return;
    while (state.pendingSpeech.length && state.inflightCount < 2) {
      const next = state.pendingSpeech.shift();
      if (next.epoch === state.taskEpoch) captureAndInfer("precise", next.text, next.turn);
    }
  }

  function handlePayload(payload, mode) {
    if (state.helpOpen || state.helpPaused || (payload && payload.expired)) return;
    state.metrics.response_received_at = Date.now();
    if (payload && payload.state_current === false) {
      const staleResult = payload.result || {};
      if (payload.speak === true && (staleResult.speech || staleResult.action)) {
        speak(staleResult.speech || staleResult.action);
        return true;
      }
      return "silent";
    }
    if (!payload || payload.status === "error") {
      throw new Error((payload && payload.error) || "远程模型调用失败");
    }
    const result = payload.result || null;
    const task = payload.task || {};
    const found = task.completed === true || task.decision === "done";
    const located = task.stage === "located";
    const wasPending = state.searchPending;
    const pending = Boolean(task.awaiting_confirmation) || located || task.stage === "candidate";
    const incoming = String(task.main_task || (result && result.main_task) || "").trim();
    if (task.decision === "cancel") {
      state.searchPending = false;
      state.finishedLabel = "";
      state.mainTask = "";
      state.question = DEFAULT_QUESTION;
    } else if (found) {
      state.searchPending = false;
      state.finishedLabel = shortGoal(task.target || incoming || state.mainTask) || state.finishedLabel || "它";
      state.mainTask = "";
      state.question = DEFAULT_QUESTION;
    } else if (incoming) {
      state.searchPending = pending;
      state.finishedLabel = "";
      state.mainTask = incoming;
    }
    const mainTask = state.mainTask;
    renderMemory(payload.memory, mainTask);
    saveHighlights(payload.highlights);
    const now = Date.now();
    if (payload.sensors && typeof payload.sensors.camera === "boolean") {
      state.sensors = payload.sensors;
    }
    const said = String(task.spoken_text || "").trim();
    if (said) showHeard(said);
    let speech = wrapTaskSpeech(
      task.decision,
      mainTask,
      (result && (result.speech || result.action)) || "未识别到有效内容，请调整镜头角度或靠近目标后重试。"
    );
    const urgent = result && result.risk_level === "high";
    const newWarning = urgent && help.warning(result);
    if (newWarning && now - state.lastHelpOfferAt > 30000) {
      speech += "需要帮忙时，可以点联系亲友。";
      state.lastHelpOfferAt = now;
    }
    const speakNow = payload.speak !== false && (!urgent || newWarning) &&
      (newWarning || mode === "precise" || found || (pending && !wasPending) || shouldSpeak(state.lastResult, result));
    if (mode === "live" && now < state.holdLiveSpeech && !found && !urgent) {
      state.lastResult = result;
      return;
    }
    state.lastResult = result;
    state.mainTask = mainTask;
    if (!found && task.question) state.question = task.question;
    const hunting = shortGoal(mainTask);
    const risk = (result && result.risk_level) || "";
    setRiskClass(risk);
    if (found) {
      setStatus("已经找到", speakNow ? speech : "");
    } else {
      setStatus(located ? "已定位，等你确认" : task.stage === "candidate" ? "发现候选，待核对" : hunting ? `正在帮你找${hunting}` : "正在看", speakNow ? speech : "");
    }
    els.meta.textContent = [
      result && result.direction ? result.direction : "",
      result && result.distance_band ? result.distance_band : "",
    ]
      .filter(Boolean)
      .join(" · ");
    vibrate(risk);
    const explicitConfirm = mode === "precise" && state.mode === "precise";
    if (speakNow && (newWarning || compactSpeech(speech) !== state.lastSpoken)) {
      if (mode === "live" && guide.active && !urgent) return;
      state.lastSpeakAt = now;
      state.metrics.reply_to_speech_request_ms = Date.now() - now;
      state.lastSpoken = compactSpeech(speech);
      speak(explicitConfirm ? speech + " " + cues.afterPrecise : speech);
      return true;
    }
    return explicitConfirm ? "silent" : false;
  }

  function ensureAudioContext() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!state.audioCtx) state.audioCtx = new AudioCtx();
    if (state.audioCtx.state === "suspended") state.audioCtx.resume();
    return state.audioCtx;
  }

  function bindHold(button, onStart, onEnd) {
    button.addEventListener("click", (event) => {
      event.preventDefault();
      if (state.recording) {
        onEnd(false);
        return;
      }
      if (state.holding) return;
      ensureAudioContext();
      onStart({ holdToRelease: false });
    });
    window.addEventListener("blur", () => {
      if (state.recording) onEnd(true);
    });
  }

  function releaseTalkButton() {
    state.tapToTalk = false;
    if (!els.talkBtn) return;
    els.talkBtn.classList.remove("recording");
    els.talkBtn.textContent = "点一下说话";
  }

  function showListening() {
    if (!state.recording || !els.talkBtn) return;
    els.talkBtn.classList.add("recording");
    els.talkBtn.textContent = state.holdToRelease ? "松开结束说话" : "正在听（再点结束）";
    setStatus("正在听你说话", state.holdToRelease ? "松手后开始识别。" : "说完停一下或再点按钮结束。");
  }

  function onKeyDown(event) {
    if (event.repeat) return;
    const dialog = activeDialog();
    if (dialog) {
      if (event.code === "Escape") {
        event.preventDefault();
        if (dialog.id === "voice-guide") dialog.close();
        else if (dialog.id === "help-dialog") closeHelp();
        else if (dialog.id === "contact-settings") closeContactSettings();
        else closeSettings(false);
        return;
      }
      if (event.code === "Tab") {
        const focusable = Array.from(dialog.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )).filter((element) => !element.hidden && !(element.closest && element.closest(".hidden")));
        if (!focusable.length) {
          event.preventDefault();
          if (dialog.focus) dialog.focus();
          return;
        }
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        const inside = dialog.contains(document.activeElement);
        if (!inside || (event.shiftKey && document.activeElement === first)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
      return;
    }
    if (event.target?.closest?.("dialog, [role='dialog'], input, textarea")) return;
    if (["Space", "Enter"].includes(event.code) && event.target?.closest?.("button, a")) return;
    if (event.code === "Space") {
      event.preventDefault();
      if (state.recording) {
        endTalk(false);
        return;
      }
      if (state.holding) return;
      ensureAudioContext();
      state.pressAt = Date.now();
      beginTalk({ holdToRelease: false });
    } else if (event.code === "ArrowUp") {
      event.preventDefault();
      handleGestureSwipe("up");
    } else if (event.code === "ArrowDown") {
      event.preventDefault();
      handleGestureSwipe("down");
    } else if (event.code === "Enter") {
      runPreciseConfirm();
    } else if (event.code === "Escape") {
      exitToIdle({ announce: true });
    }
  }

  function activeDialog() {
    const guideDialog = document.getElementById("voice-guide");
    if (guideDialog?.open) return guideDialog;
    return ["help-dialog", "contact-settings", "settings"]
      .map((id) => document.getElementById(id))
      .find((dialog) => dialog && !dialog.hidden && !(dialog.classList && dialog.classList.contains("hidden"))) || null;
  }

  function rememberDialogOpener(fallbackId) {
    const active = document.activeElement;
    const isBody = !active || active === document.body || active === document.documentElement;
    const isInsideDialog = active && active.closest && active.closest('[role="dialog"]');
    dialogReturnFocus = !isBody && !isInsideDialog ? active : document.getElementById(fallbackId);
  }

  function restoreDialogFocus(fallbackId) {
    let target = dialogReturnFocus;
    dialogReturnFocus = null;
    if (target && ((target.closest && target.closest(".hidden")) || target.hidden)) target = null;
    if (!target && fallbackId) target = document.getElementById(fallbackId);
    if (target && typeof target.focus === "function") target.focus();
  }

  function setMicLine(text, connected) {
    const line = document.getElementById("mic-line");
    const retry = document.getElementById("reconnect-mic");
    if (line) line.textContent = text;
    if (retry) retry.hidden = connected;
  }

  function micTrackLive() {
    return Boolean(state.stream && state.stream.getAudioTracks().some((track) => track.readyState === "live"));
  }

  async function openMic(options) {
    const epoch = state.mediaEpoch;
    const announce = !options || options.announce !== false;
    if (micTrackLive()) {
      setMicLine("麦克风已连接", true);
      return true;
    }
    setMicLine("正在连接麦克风", false);
    try {
      const audioStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false });
      if (epoch !== state.mediaEpoch) {
        audioStream.getTracks().forEach((track) => track.stop());
        return false;
      }
      if (!state.stream) state.stream = audioStream;
      else audioStream.getAudioTracks().forEach((track) => state.stream.addTrack(track));
      setMicLine("麦克风已连接", true);
      return true;
    } catch (error) {
      const denied = error && (error.name === "NotAllowedError" || error.name === "PermissionDeniedError");
      const message = denied ? "请允许使用麦克风，再点重连。" : "没有找到可用的麦克风。";
      setMicLine(message, false);
      if (announce) await speak(denied ? "请允许使用麦克风。" : "没有找到可用的麦克风。");
      return false;
    }
  }

  function waitForPicture(ms) {
    const start = Date.now();
    return new Promise((resolve) => {
      const tick = () => {
        if (els.preview && els.preview.videoWidth > 0 && els.preview.videoHeight > 0) {
          resolve(true);
          return;
        }
        if (Date.now() - start >= ms) {
          resolve(false);
          return;
        }
        setTimeout(tick, 100);
      };
      tick();
    });
  }

  async function openCamera(options) {
    const epoch = state.mediaEpoch;
    const announce = !options || options.announce !== false;
    const videoLive =
      state.stream && state.stream.getVideoTracks().some((track) => track.readyState === "live");
    if (state.running && videoLive) return true;
    setStatus("正在打开摄像头");
    let videoStream;
    try {
      videoStream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: false,
      });
    } catch (error) {
      const denied = error && (error.name === "NotAllowedError" || error.name === "PermissionDeniedError");
      const missing = error && (error.name === "NotFoundError" || error.name === "DevicesNotFoundError");
      const message = denied ? cues.needCamera : missing ? cues.noCamera : cues.noPicture;
      setStatus(denied ? "需要摄像头权限" : "无法打开摄像头", message);
      if (announce) await speak(message);
      return false;
    }
    if (epoch !== state.mediaEpoch) {
      videoStream.getTracks().forEach((track) => track.stop());
      return false;
    }
    for (const track of videoStream.getVideoTracks()) {
      track.addEventListener?.("ended", () => {
        if (epoch !== state.mediaEpoch || !state.running || !state.stream?.getVideoTracks().includes(track)) return;
        exitToIdle({announce: false});
        const message = "摄像头连接已断开，请检查权限后重新上滑开启。";
        setStatus("摄像头连接中断", message);
        speak(message);
      }, {once: true});
    }
    if (state.stream) {
      state.stream.getVideoTracks().forEach((track) => track.stop());
      state.stream.getAudioTracks().forEach((track) => {
        if (track.readyState === "live") videoStream.addTrack(track);
      });
    }
    state.stream = videoStream;
    els.preview.srcObject = state.stream;
    els.preview.muted = true;
    try {
      await els.preview.play();
    } catch (error) {
      /* 还没点过屏幕时，有的浏览器会先拦住播放。 */
    }
    if (epoch !== state.mediaEpoch) return false;
    const pictured = await waitForPicture(1200);
    if (epoch !== state.mediaEpoch) return false;
    if (!pictured) {
      els.preview.classList.remove("is-live");
      const button = document.getElementById("open-camera");
      if (button) button.textContent = "没有画面。点这里再打开。";
      setStatus("没有画面", cues.noPicture);
      if (announce) await speak(cues.noPicture);
      return false;
    }
    els.preview.classList.add("is-live");
    state.running = true;
    if (els.talkBtn) els.talkBtn.disabled = false;
    if (!state.recording) setStatus("摄像头已打开", "左滑按住说话，上滑精确确认，下滑关闭。");
    return true;
  }

  async function beginTalk(options) {
    if (state.recording || state.holding || state.cancelling) return;
    state.voiceTurn += 1;
    stopSpeak();
    const holdToRelease = Boolean(options && options.holdToRelease);
    const token = {};
    state.holdToken = token;
    state.holding = true;
    state.holdToRelease = holdToRelease;
    state.ending = false;
    const opened = state.helpOpen || await openCamera();
    if (state.holdToken !== token || !state.holding) {
      if (opened && state.running && state.mode === "vision" && !state.timer) startLiveTimer(false);
      return;
    }
    if (!opened) {
      state.holding = false;
      state.holdToRelease = false;
      state.holdToken = null;
      if (state.mode === "voice") setMode("idle");
      return;
    }
    setMode("voice");
    stopLiveTimer();
    stopSpeak();
    const cueFinished = guide.say(cues.voice);
    const micReady = await openMic({ announce: false });
    if (state.holdToken !== token || !state.holding) return;
    if (!micReady) {
      state.recording = false;
      state.holding = false;
      state.holdToRelease = false;
      state.holdToken = null;
      releaseTalkButton();
      setMode(state.running ? "vision" : "idle");
      if (!state.running && state.stream) {
        state.stream.getTracks().forEach((track) => track.stop());
        state.stream = null;
      }
      await speak("我听不见，请允许用麦克风。");
      startLiveTimer(true);
      return;
    }
    await cueFinished;
    if (state.holdToken !== token || !state.holding) return;
    state.recording = true;
    state.pressAt = Date.now();
    showListening();
    try {
      state.chunks = [];
      const audioTracks = state.stream.getAudioTracks().filter((track) => track.readyState === "live");
      if (!audioTracks.length) throw new Error("no-audio");
      const recordStream = new MediaStream(audioTracks);
      if (typeof MediaRecorder !== "undefined") {
        const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
        const recorder = mime ? new MediaRecorder(recordStream, { mimeType: mime }) : new MediaRecorder(recordStream);
        const chunks = state.chunks;
        recorder.ondataavailable = (event) => {
          if (event.data?.size) chunks.push(event.data);
        };
        recorder.start();
        state.mediaRecorder = recorder;
      }
      if (!startBrowserSpeech() && !state.mediaRecorder) throw new Error("no-recognizer");
      setMicLine("正在收音", true);
      if (!state.holdToRelease) startSilenceWatch(recordStream);
      if (state.listenTimer) clearTimeout(state.listenTimer);
      state.listenTimer = setTimeout(() => {
        if (state.recording && !state.ending) endTalk(false);
      }, 20000);
    } catch (error) {
      state.recording = false;
      state.holding = false;
      state.holdToRelease = false;
      state.holdToken = null;
      releaseTalkButton();
      setMode(state.running ? "vision" : "idle");
      if (!state.running && state.stream) {
        state.stream.getTracks().forEach((track) => track.stop());
        state.stream = null;
      }
      const message = error.message === "no-recognizer" ? "当前浏览器不支持语音识别，请更换浏览器。" : "无法开始录音，请检查麦克风后再试。";
      setStatus("无法录音", message);
      await speak(message);
      startLiveTimer(true);
    }
  }

  async function blobToWav(blob) {
    const audioCtx = new AudioContext();
    try {
      const decoded = await audioCtx.decodeAudioData(await blob.arrayBuffer());
      const rate = 16000;
      const frames = Math.max(1, Math.ceil(decoded.duration * rate));
      const offline = new OfflineAudioContext(1, frames, rate);
      const source = offline.createBufferSource();
      source.buffer = decoded;
      source.connect(offline.destination);
      source.start(0);
      const rendered = await offline.startRendering();
      const samples = rendered.getChannelData(0);
      return VoiceGuide.hasSignal(samples) ? pcmToWav(samples, rate) : null;
    } finally {
      audioCtx.close();
    }
  }

  function pcmToWav(samples, rate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const writeStr = (offset, text) => {
      for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, samples.length * 2, true);
    let offset = 44;
    for (let i = 0; i < samples.length; i += 1, offset += 2) {
      const sample = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
    }
    return new Blob([buffer], { type: "audio/wav" });
  }

  function startSilenceWatch(stream) {
    stopSilenceWatch();
    const ctx = state.audioCtx;
    if (!ctx || !stream) return;
    let source;
    try {
      source = ctx.createMediaStreamSource(stream);
    } catch (error) {
      return;
    }
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    source.connect(analyser);
    const data = new Float32Array(analyser.fftSize);
    const watch = { source, heard: false, voiceSince: 0, quietSince: 0, timer: 0 };
    state.silence = watch;
    const tick = () => {
      if (!state.recording || state.ending || state.silence !== watch) return;
      analyser.getFloatTimeDomainData(data);
      let sum = 0;
      for (let i = 0; i < data.length; i += 1) sum += data[i] * data[i];
      const rms = Math.sqrt(sum / data.length);
      const now = Date.now();
      if (rms >= 0.02) {
        if (!watch.voiceSince) watch.voiceSince = now;
        if (now - watch.voiceSince >= 80) watch.heard = true;
        watch.quietSince = 0;
      } else {
        watch.voiceSince = 0;
        if (watch.heard) {
          if (!watch.quietSince) watch.quietSince = now;
          else if (now - watch.quietSince >= SILENCE_MS) {
            endTalk(false);
            return;
          }
        }
      }
      watch.timer = requestAnimationFrame(tick);
    };
    if (ctx.state === "suspended") ctx.resume();
    watch.timer = requestAnimationFrame(tick);
  }

  function stopSilenceWatch() {
    const watch = state.silence;
    if (!watch) return;
    state.silence = null;
    if (watch.timer) cancelAnimationFrame(watch.timer);
    try {
      watch.source.disconnect();
    } catch (error) {
      /* 音量监视已经拆掉。 */
    }
  }

  function startBrowserSpeech() {
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) return false;
    let rec;
    try { rec = new Rec(); } catch { return false; }
    rec.lang = "zh-CN";
    rec.continuous = true;
    rec.interimResults = true;
    rec._stopRequested = false;
    rec._text = "";
    rec._prefix = "";
    rec.onresult = (event) => {
      if (rec !== state.browserRec || !state.recording) return;
      rec._text = rec._prefix + Array.from(event.results)
        .map((item) => item[0].transcript)
        .join("")
        .trim();
      if (rec._text) {
        showHeard(rec._text);
        rec._onLateText?.(rec._text);
      }
    };
    rec.onend = () => {
      if (!state.recording || rec._stopRequested || state.browserRec !== rec) return;
      rec._prefix = rec._text;
      setTimeout(() => {
        if (!state.recording || rec._stopRequested || state.browserRec !== rec) return;
        try {
          rec.start();
        } catch (error) {
          /* 这一段没接上，停顿检测仍会结束这一轮。 */
        }
      }, 200);
    };
    state.browserRec = rec;
    try {
      rec.start();
    } catch (error) {
      state.browserRec = null;
      return false;
    }
    return true;
  }

  function stopBrowserSpeech() {
    const rec = state.browserRec;
    if (!rec) return Promise.resolve("");
    rec._stopRequested = true;
    return new Promise((resolve) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        resolve(String(rec._text || "").trim());
      };
      rec.onend = finish;
      try {
        rec.stop();
      } catch (error) {
        finish();
      }
      setTimeout(finish, 800);
    });
  }

  async function takeRecording() {
    const recorder = state.mediaRecorder;
    const chunks = state.chunks;
    state.mediaRecorder = null;
    if (!recorder) return null;
    if (recorder.state === "inactive") {
      return chunks.length ? new Blob(chunks, { type: recorder.mimeType || "audio/webm" }) : null;
    }
    return new Promise((resolve) => {
      recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || "audio/webm" }));
      try {
        recorder.stop();
      } catch (error) {
        resolve(null);
      }
    });
  }

  async function endTalk(silent) {
    const starting = state.holding && !state.recording;
    state.holding = false;
    state.holdToken = null;
    stopSilenceWatch();
    if (state.listenTimer) {
      clearTimeout(state.listenTimer);
      state.listenTimer = null;
    }
    releaseTalkButton();
    if (starting && state.mode === "voice") {
      guide.cancel();
      setMode(state.running ? "vision" : "idle");
      if (state.running && !silent) guide.say(cues.afterVoice);
      if (state.running) startLiveTimer(true);
    }
    if (silent) {
      state.voiceTurn += 1;
      state.asrRequest?.abort();
      if (state.ending) {
        await finishTalk(null);
        return;
      }
      if (state.recording || state.holding) {
        state.recording = false;
        state.holding = false;
        state.holdToRelease = false;
        state.holdToken = null;
        state.ending = false;
        stopSilenceWatch();
        if (state.listenTimer) { clearTimeout(state.listenTimer); state.listenTimer = null; }
        if (state.stopTimer) { clearTimeout(state.stopTimer); state.stopTimer = null; }
        releaseTalkButton();
        setMode(state.running ? "vision" : "idle");
        Promise.all([stopBrowserSpeech(), takeRecording()]).catch(() => {});
        startLiveTimer(true);
      }
      return;
    }
    if (state.ending) return;
    if (!state.recording) return;
    const voiceTurn = state.voiceTurn;
    const mediaEpoch = state.mediaEpoch;
    const browser = state.browserRec;
    state.ending = true;
    setStatus("正在识别", "正在识别刚才的话。");
    const stopped = Promise.all([stopBrowserSpeech(), takeRecording()]);
    if (state.running && !state.helpOpen) guide.say(cues.afterVoice);
    const [browserText, blob] = await stopped;
    if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch) return;
    const currentBrowserText = String(browser?._text || browserText || "").trim();
    if (currentBrowserText) {
      await finishTalk(currentBrowserText);
      return;
    }
    if (!blob || blob.size < 800) {
      finishTalk("");
      return;
    }
    // Recognition can report words after stop()'s grace period. Race that
    // current-turn result against decoding/ASR, then submit only the winner.
    let browserWon = false;
    let acceptLateText;
    const lateBrowserText = new Promise((resolve) => {
      acceptLateText = (text) => {
        if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch || !state.recording) return;
        browserWon = true;
        state.asrRequest?.abort();
        resolve(text);
      };
      if (browser) browser._onLateText = acceptLateText;
    });
    const cloudText = async () => {
      let wav;
      try {
        wav = await blobToWav(blob);
      } catch (error) {
        throw Object.assign(new Error("录音格式无法读取，请重试。"), {code: "audio_format"});
      }
      if (browserWon || voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch) return "";
      return wav ? transcribeRecording(wav) : "";
    };
    try {
      const text = await Promise.race([lateBrowserText, cloudText()]);
      if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch) return;
      state.lastSpeechFailure = "";
      await finishTalk(text);
    } catch (error) {
      if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch) return;
      await reportSpeechFailure(error.code || "asr_network", error.message || "语音服务连接失败，请稍后重试。");
    } finally {
      if (browser?._onLateText === acceptLateText) browser._onLateText = null;
    }
  }

  async function transcribeRecording(wav) {
    const body = new FormData();
    body.append("audio", wav, "speech.wav");
    body.append("session_id", state.sessionId);
    const controller = new AbortController();
    state.asrRequest = controller;
    const timeout = setTimeout(() => controller.abort(), 12000);
    let res, payload;
    try {
      res = await fetch(apiUrl("/asr"), { method: "POST", headers: headers(), body, signal: controller.signal });
      payload = await res.json().catch(() => ({}));
    } catch (error) {
      if (controller.signal.aborted) throw Object.assign(new Error(cues.timeout), {code: "asr_timeout"});
      throw error;
    } finally {
      clearTimeout(timeout);
      if (state.asrRequest === controller) state.asrRequest = null;
    }
    if (!res.ok) {
      const detail = payload.detail;
      const message = detail?.code === "asr_timeout" ? cues.timeout : detail?.code === "asr_no_speech" ? cues.silence
        : res.status === 429 ? cues.busy : detail?.message || (typeof detail === "string" && detail) || "语音识别服务暂时不可用，请稍后重试。";
      const error = new Error(message);
      error.code = detail && typeof detail === "object" ? detail.code : `asr_http_${res.status}`;
      throw error;
    }
    return String(payload.text || "").trim();
  }

  async function reportSpeechFailure(code, message) {
    const voiceTurn = state.voiceTurn;
    const mediaEpoch = state.mediaEpoch;
    await finishTalk(null);
    if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch || state.recording) return;
    setStatus("语音服务不可用", message);
    setMicLine(message, true);
    // A provider outage is not a request for the user to keep repeating words.
    if (state.lastSpeechFailure !== code) {
      state.lastSpeechFailure = code;
      await speak(message);
    }
  }

  async function finishTalk(text) {
    if (!state.recording && !state.ending) return;
    const voiceTurn = state.voiceTurn;
    const mediaEpoch = state.mediaEpoch;
    state.ending = false;
    state.recording = false;
    state.holding = false;
    state.holdToRelease = false;
    state.browserRec = null;
    stopSilenceWatch();
    if (state.listenTimer) {
      clearTimeout(state.listenTimer);
      state.listenTimer = null;
    }
    if (state.stopTimer) {
      clearTimeout(state.stopTimer);
      state.stopTimer = null;
    }
    releaseTalkButton();
    if (micTrackLive()) setMicLine("麦克风已连接", true);
    try {
      if (text === null) {
        if (state.running) {
          setMode("vision");
          startLiveTimer(true);
        } else {
          setMode("idle");
        }
        return;
      }
      if (!text) {
        setStatus("未检测到语音", cues.silence);
        await speak(cues.silence);
        if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch || state.recording) return;
        if (state.running) {
          setMode("vision");
          startLiveTimer(true);
        } else {
          setMode("idle");
        }
        return;
      }
      if (handleHelpCommand(text)) return;
      showHeard(text);
      setStatus(`听到：${text}`, `听到：${text}，正在处理`);
      // Re-open input before awaiting the model: another sentence can use lane 2.
      if (state.running) {
        setMode("vision");
        startLiveTimer(true);
      }
      await captureAndInfer("precise", text);
      if (voiceTurn !== state.voiceTurn || mediaEpoch !== state.mediaEpoch || state.recording || state.ending) return;
      state.holdLiveSpeech = Date.now() + 4000;
      if (state.running && state.mode !== "precise") {
        setMode("vision");
        startLiveTimer(true);
      } else if (!state.running) {
        setMode("idle");
      }
    } finally {
      if (voiceTurn === state.voiceTurn && mediaEpoch === state.mediaEpoch && state.running && !state.recording) openMic({ announce: false });
    }
  }

  window.addEventListener("seenext:tof", (event) => {
    const warning = Assist.tofAlert(event.detail);
    if (!warning || !state.running || state.helpOpen || state.helpPaused || !help.warning(warning)) return;
    setRiskClass("high");
    setStatus("注意近处障碍", warning.speech);
    vibrate("high");
    if (!state.recording) speak(warning.speech);
  });

  function showContactSettings() {
    if (state.recording || state.holding) endTalk(true);
    closeHelp();
    rememberDialogOpener("open-contact-settings");
    state.helpOpen = true;
    stopLiveTimer();
    stopSpeak();
    const contact = help.contact();
    document.getElementById("contact-name").value = contact ? contact.name : "";
    document.getElementById("contact-phone").value = contact ? contact.phone : "";
    document.getElementById("contact-settings").classList.remove("hidden");
    document.getElementById("contact-name").focus();
  }

  function closeHelp() {
    const dialog = document.getElementById("help-dialog");
    const wasOpen = Boolean(dialog && !dialog.classList.contains("hidden"));
    if (state.helpOpen && (state.recording || state.holding)) endTalk(true);
    clearTimeout(helpTimer);
    help.cancel();
    state.helpOpen = false;
    dialog.classList.add("hidden");
    if (state.running && !state.helpPaused) { setMode("vision"); startLiveTimer(true); }
    else if (!state.running) {
      setMode("idle");
      if (state.stream) {
        state.stream.getTracks().forEach((track) => track.stop());
        state.stream = null;
      }
    }
    if (wasOpen) restoreDialogFocus("contact-help");
  }

  function closeContactSettings() {
    const dialog = document.getElementById("contact-settings");
    if (dialog) dialog.classList.add("hidden");
    closeHelp();
    restoreDialogFocus("open-contact-settings");
  }

  function requestHelp() {
    if (state.recording || state.holding) endTalk(true);
    const contact = help.request();
    if (!contact) {
      showContactSettings();
      speak("先设置一位亲友的电话。");
      return;
    }
    rememberDialogOpener("contact-help");
    state.helpOpen = true;
    state.taskEpoch += 1;
    state.pendingSpeech = [];
    stopLiveTimer();
    stopSpeak();
    const message = `要联系${contact.name}吗？请确认拨打，或取消求助。`;
    document.getElementById("help-message").textContent = message;
    document.getElementById("help-dialog").classList.remove("hidden");
    document.getElementById("confirm-help").focus();
    clearTimeout(helpTimer);
    helpTimer = setTimeout(() => {
      closeHelp();
      setStatus("求助确认已过期", "没有拨打电话。");
    }, 30000);
    speak(message);
  }

  function confirmHelp(event) {
    const url = help.confirm();
    if (!url) {
      if (event) event.preventDefault();
      closeHelp();
      setStatus("请重新确认联系亲友", "没有拨打电话。");
      return;
    }
    state.helpPaused = true;
    closeHelp();
    stopLiveTimer();
    stopSpeak();
    document.getElementById("resume-help").hidden = false;
    setStatus("已打开拨号入口", "请在系统拨号界面确认。返回后点继续识别。");
    if (event) event.currentTarget.href = url;
    else window.location.href = url;
  }

  function handleHelpCommand(text) {
    const command = help.command(text);
    if (command === "request") requestHelp();
    else if (command === "confirm") confirmHelp();
    else if (command === "cancel") {
      closeHelp();
      speak("已取消求助，没有拨打电话。");
    } else return false;
    return true;
  }

  document.getElementById("contact-help").addEventListener("click", requestHelp);
  document.getElementById("confirm-help").addEventListener("click", confirmHelp);
  document.getElementById("cancel-help").addEventListener("click", closeHelp);
  document.getElementById("help-voice").addEventListener("click", () => {
    if (state.recording) endTalk(false);
    else {
      ensureAudioContext();
      beginTalk();
    }
  });
  document.getElementById("open-contact-settings").addEventListener("click", showContactSettings);
  document.getElementById("close-contact").addEventListener("click", closeContactSettings);
  document.getElementById("save-contact").addEventListener("click", () => {
    try {
      help.save(document.getElementById("contact-name").value, document.getElementById("contact-phone").value);
      document.getElementById("contact-error").textContent = "";
      closeContactSettings();
      speak("亲友设置好了。");
    } catch (error) { document.getElementById("contact-error").textContent = error.message; }
  });
  document.getElementById("clear-contact").addEventListener("click", () => {
    help.clear();
    document.getElementById("contact-name").value = "";
    document.getElementById("contact-phone").value = "";
    speak("亲友电话已删除。");
  });
  document.getElementById("resume-help").addEventListener("click", () => {
    state.helpPaused = false;
    document.getElementById("resume-help").hidden = true;
    if (state.running) { setMode("vision"); startLiveTimer(true); }
    else enterVisionMode({announce: false});
  });

  function openSettings(fromGate) {
    if (!els.settings) return;
    rememberDialogOpener("open-settings");
    if (els.apiInput) els.apiInput.value = "";
    els.settings.dataset.fromGate = fromGate ? "1" : "0";
    els.settings.classList.remove("hidden");
    const focusTarget = document.getElementById("replay-guide") || document.getElementById("close-settings");
    if (focusTarget) focusTarget.focus();
  }

  function closeSettings(saved) {
    if (!els.settings) return;
    els.settings.classList.add("hidden");
    restoreDialogFocus("open-settings");
    if (saved) speak("设置好了。");
  }

  function saveSettings() {
    localStorage.removeItem("glassesApi");
    localStorage.setItem("glassesApiChosen", "0");
    localStorage.removeItem("glassesToken");
    closeSettings(true);
  }

  const askForm = document.getElementById("ask-form");
  const askInput = document.getElementById("ask-input");
  if (askForm && askInput) {
    askForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const text = askInput.value.trim();
      if (!text) return;
      if (!state.running) {
        setStatus("先点开始看", "先点开始看，我才能用摄像头看这一帧。");
        return;
      }
      askInput.value = "";
      captureAndInfer("precise", text);
    });
  }
  const openCameraBtn = document.getElementById("open-camera");
  if (openCameraBtn) openCameraBtn.addEventListener("click", () => enterVisionMode({ announce: true }));
  const reconnectMicBtn = document.getElementById("reconnect-mic");
  if (reconnectMicBtn) reconnectMicBtn.addEventListener("click", () => openMic({ announce: true }));
  readStoredNotes();
  setMode("idle");
  setStatus("已关闭识别", "点按“开始视觉识别”启动摄像头，也可以上滑。");
  guide.init("seenext-glasses-guide-v1", () => state.mode === "idle");
  if (assignedTask()) {
    enterVisionMode({ announce: false }).then(() => beginAssignedTask());
  }

  function assignedTask() {
    const value = new URLSearchParams(location.search).get("task") || "";
    return value.replace(/\s+/g, " ").trim().slice(0, 80);
  }

  async function beginAssignedTask() {
    const task = assignedTask();
    if (!task) return;
    for (let i = 0; i < 20; i += 1) {
      if (state.running && els.preview.videoWidth) break;
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    if (!state.running || !els.preview.videoWidth || state.recording) return;
    state.sessionId = `task${Date.now().toString(36)}`;
    localStorage.setItem("glassesSessionId", state.sessionId);
    state.mainTask = task;
    renderMemory(null, task);
    setStatus(`正在找${task}`, `正在找${task}`);
    await captureAndInfer("precise", task);
    if (!state.recording && state.sensors.camera) startLiveTimer(true);
  }

})();
