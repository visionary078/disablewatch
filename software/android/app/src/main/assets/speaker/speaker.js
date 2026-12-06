(() => {
  const surface = document.querySelector("#viewfinder");
  const modeLabel = document.querySelector("#mode-label");
  const hint = document.querySelector("#gesture-hint");
  const history = document.querySelector("#history");
  const emptyHistory = document.querySelector("#empty-history");
  const newCommand = document.querySelector("#new-command");
  const speech = document.querySelector("#speech");
  const heardText = document.querySelector("#heard-text");
  const preview = document.querySelector("#preview");
  const cameraState = document.querySelector("#camera-state");
  const settingsButton = document.querySelector("#open-settings");
  const settings = document.querySelector("#settings");
  const settingsStatus = document.querySelector("#settings-status");
  const announce = document.querySelector("#announce");
  const vision = document.querySelector("#vision-btn");
  const talk = document.querySelector("#talk-btn");
  const precise = document.querySelector("#precise-btn");
  const app = window.PhoneApp;
  const cues = VoiceGuide.words;
  const guide = VoiceGuide.create(() => announce.checked);
  const checkLighting = VoiceGuide.lightingMonitor();
  let link = "initial";
  if (app) {
    const connection = document.querySelector("#connection-btn");
    connection.hidden = false;
    connection.addEventListener("click", () => app.openConnection());
  }
  const labels = {
    off: ["识别已关闭", "上滑开启视觉识别"],
    live: ["视觉识别中", "上滑精确确认 · 左滑按住说话 · 下滑关闭"],
    voice: ["语音识别中", "保持按住，松手提交"],
    sending: ["正在识别语音", "处理完成后返回视觉识别"],
    precise: ["精确确认中", "完成后返回视觉识别"],
  };
  const state = {
    mode: "off", pointer: null, recording: null, request: null, live: null,
    generation: 0, polling: 0, timer: null, frameTag: "", frameUrl: "", lastTag: "", lastResult: null,
  };
  const RESULT_LIMIT = 145000;
  preview.addEventListener("load", () => {
    if (state.mode !== "live" || preview.hidden) return;
    const warning = checkLighting(preview);
    if (warning) { show(warning); guide.say(warning); }
  });

  try {
    announce.checked = localStorage.getItem("seenext-web-announce") !== "off";
  } catch {
    // Persistent storage may be unavailable.
  }

  announce.addEventListener("change", () => {
    if (!announce.checked) stopSpeech();
    try {
      localStorage.setItem("seenext-web-announce", announce.checked ? "on" : "off");
    } catch {
      // The current choice still applies.
    }
  });

  settingsButton.addEventListener("click", () => {
    cancelRecording();
    settingsStatus.textContent = speech.textContent;
    settings.showModal();
  });
  settings.addEventListener("close", () => {
    if (state.recording?.input === "activation") cancelRecording();
    settingsButton.focus();
  });
  vision.addEventListener("click", () => {
    if (state.mode === "off") handleUp();
    else stopVision();
  });
  precise.addEventListener("click", () => handleUp());
  talk.addEventListener("click", () => {
    if (state.recording?.input === "activation") finishRecording();
    else beginRecording("activation");
  });

  function setMode(mode) {
    state.mode = mode;
    const [label, help] = labels[mode];
    surface.dataset.mode = mode;
    modeLabel.textContent = label;
    hint.textContent = help;
    vision.textContent = mode === "off" ? "开启视觉识别" : "关闭视觉识别";
    precise.disabled = mode !== "live";
    talk.disabled = mode !== "live" && state.recording?.input !== "activation";
    talk.textContent = mode === "voice" ? "提交语音" : "开始说话";
    talk.setAttribute("aria-pressed", String(mode === "voice"));
    if (settings.open) settingsStatus.textContent = label;
  }

  function stopSpeech() {
    guide.cancel();
    if (app) app.stopSpeech();
    else window.speechSynthesis?.cancel();
  }

  function show(text, aloud = false) {
    const output = settings.open ? settingsStatus : speech;
    if (settings.open) speech.textContent = "";
    if (output.textContent !== text) output.textContent = text;
    if (!aloud || !announce.checked || settings.open || document.hidden) return;
    guide.cancel();
    if (app) {
      app.speak(text);
      return;
    }
    if (!window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 0.92;
    window.speechSynthesis.speak(utterance);
  }

  function addCommand(command) {
    if (!command) return;
    history.querySelector("small")?.remove();
    const row = document.createElement("li");
    const title = document.createElement("span");
    title.textContent = command;
    const latest = document.createElement("small");
    latest.textContent = "最新";
    row.append(title, latest);
    history.prepend(row);
    if (history.children.length > 3) history.lastElementChild.remove();
    emptyHistory.hidden = true;
    newCommand.textContent = "";
    // A repeated command is still a new history entry.
    queueMicrotask(() => { newCommand.textContent = `新指令，${command}。`; });
  }

  function handleUp() {
    if (state.mode === "off") {
      state.lastTag = "";
      state.lastResult = null;
      show("");
      setMode("live");
      guide.say(cues.vision);
      if (link === "missing" || link === "down") {
        show("智能眼镜未连接，请检查眼镜电源和无线连接。", true);
      }
      recognizeLive();
    } else if (state.mode === "live") {
      findPrecisely();
    }
  }

  function stopVision(notify = true) {
    if (state.mode === "off") return;
    state.generation++;
    state.request?.abort();
    state.live?.controller.abort();
    state.request = null;
    state.live = null;
    cancelRecording(false);
    stopSpeech();
    setMode("off");
    checkLighting(null);
    show("");
    if (notify) guide.say(cues.idle);
  }

  function direction(event, start) {
    const x = event.clientX - start.x;
    const y = event.clientY - start.y;
    if (x < -42 && -x > Math.abs(y) * 1.3) return "left";
    if (Math.abs(y) > 42 && Math.abs(y) > Math.abs(x) * 1.3) return y < 0 ? "up" : "down";
    return "";
  }

  surface.addEventListener("pointerdown", (event) => {
    if (!event.isPrimary || event.button !== 0 || state.pointer || event.target.closest("button")) return;
    surface.focus({ preventScroll: true });
    surface.setPointerCapture(event.pointerId);
    state.pointer = { id: event.pointerId, x: event.clientX, y: event.clientY, direction: "" };
  });
  surface.addEventListener("pointermove", (event) => {
    const pointer = state.pointer;
    if (pointer?.id !== event.pointerId || pointer.direction) return;
    pointer.direction = direction(event, pointer);
    if (pointer.direction === "left") beginRecording(event.pointerId);
  });
  surface.addEventListener("pointerup", (event) => {
    const pointer = state.pointer;
    if (pointer?.id !== event.pointerId) return;
    state.pointer = null;
    const completed = pointer.direction || direction(event, pointer);
    if (completed === "up") handleUp();
    if (completed === "down") stopVision();
    if (state.recording?.input === event.pointerId) finishRecording();
  });
  for (const type of ["pointercancel", "lostpointercapture"]) {
    surface.addEventListener(type, (event) => {
      if (state.pointer?.id !== event.pointerId) return;
      state.pointer = null;
      if (state.recording?.input === event.pointerId) cancelRecording();
    });
  }
  surface.addEventListener("contextmenu", (event) => event.preventDefault());
  surface.addEventListener("keydown", (event) => {
    if (event.target !== surface || !["ArrowUp", "ArrowDown", " "].includes(event.key)) return;
    event.preventDefault();
    if (event.repeat || state.pointer) return;
    if (event.key === "ArrowUp") handleUp();
    if (event.key === "ArrowDown") stopVision();
    if (event.key === " ") beginRecording("space");
  });
  surface.addEventListener("keyup", (event) => {
    if (event.key !== " " || state.recording?.input !== "space") return;
    event.preventDefault();
    finishRecording();
  });
  surface.addEventListener("blur", () => {
    if (state.recording?.input === "space") cancelRecording();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") cancelRecording();
    if (event.repeat && event.key === "Enter" && event.target === talk) event.preventDefault();
  });
  window.addEventListener("blur", () => {
    // A browser permission prompt can blur the page before the microphone is ready.
    if (state.recording?.recorder) cancelRecording();
  });

  function stopTracks(stream) {
    stream?.getTracks().forEach((track) => track.stop());
  }

  async function beginRecording(input) {
    if (state.mode !== "live") return;
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      show("此浏览器无法录音，请在手机浏览器打开本机网页。", true);
      return;
    }
    stopSpeech();
    const capture = { input, chunks: [], generation: state.generation };
    heardText.hidden = true;
    state.recording = capture;
    setMode("voice");
    show("正在打开麦克风。");
    try {
      const cueFinished = guide.say(cues.voice);
      const stream = await navigator.mediaDevices.getUserMedia({ audio: {echoCancellation: true, noiseSuppression: true} });
      if (state.recording !== capture) {
        stopTracks(stream);
        return;
      }
      capture.stream = stream;
      await cueFinished;
      if (state.recording !== capture) return;
      const recorder = new MediaRecorder(stream);
      capture.recorder = recorder;
      recorder.ondataavailable = ({ data }) => {
        if (data.size) capture.chunks.push(data);
      };
      recorder.onstop = () => processRecording(capture);
      recorder.onerror = () => {
        if (state.recording === capture) {
          cancelRecording(false);
          show("录音中断，请再说一次。", true);
        }
      };
      recorder.start();
      capture.timer = setTimeout(() => {
        cancelRecording(false);
        show(cues.timeout, true);
      }, 30000);
      show(input === "activation" ? "正在听。说完请点提交语音。" : "正在听，松手提交。");
    } catch (error) {
      if (state.recording !== capture) return;
      cancelRecording(false);
      show(error.name === "NotAllowedError" ? "请在浏览器允许使用麦克风，再试一次。" : "无法打开麦克风，请再试一次。", true);
    }
  }

  function takeRecording() {
    const capture = state.recording;
    if (!capture) return null;
    state.recording = null;
    clearTimeout(capture.timer);
    return capture;
  }

  function cancelRecording(report = true) {
    const capture = takeRecording();
    if (!capture) return;
    guide.cancel();
    if (capture.recorder?.state === "recording") capture.recorder.stop();
    stopTracks(capture.stream);
    setMode("live");
    if (report) show("已取消录音。");
  }

  function finishRecording() {
    const capture = takeRecording();
    if (!capture) return;
    if (capture.recorder?.state !== "recording") {
      guide.cancel();
      stopTracks(capture.stream);
      setMode("live");
      show("麦克风就绪后，请再试一次。", true);
      return;
    }
    capture.submit = true;
    setMode("sending");
    show("正在转写语音。");
    capture.recorder.stop();
    guide.say(cues.afterVoice);
  }

  async function processRecording(capture) {
    stopTracks(capture.stream);
    const generation = capture.generation;
    if (!capture.submit || generation !== state.generation) return;
    const controller = new AbortController();
    state.request = controller;
    try {
      const audio = new Blob(capture.chunks, { type: capture.recorder.mimeType });
      if (!audio.size) throw Error(cues.silence);
      const wav = await toWav(audio);
      if (controller.signal.aborted) return;
      const result = await post("/transcribe", { body: wav, type: "audio/wav", timeout: 65000, controller });
      if (generation !== state.generation) return;
      const text = String(result.text || "").trim();
      if (!text) throw Error(cues.silence);
      heardText.textContent = `听到：${text}`;
      heardText.hidden = false;
      const answer = await confirm(controller, text);
      if (generation !== state.generation) return;
      addCommand(answer.command);
      acceptResult(answer);
    } catch (error) {
      if (generation === state.generation) show(error.message || "语音识别失败，请再说一次。", true);
    } finally {
      resumeVision(generation);
    }
  }

  async function toWav(audio) {
    const context = new AudioContext();
    try {
      let decoded;
      try {
        decoded = await context.decodeAudioData(await audio.arrayBuffer());
      } catch {
        throw Error(cues.silence);
      }
      const rate = 16000;
      const frames = Math.ceil(decoded.duration * rate);
      if (!Number.isFinite(frames) || frames <= 0) throw Error(cues.silence);
      const offline = new OfflineAudioContext(1, frames, rate);
      const source = offline.createBufferSource();
      source.buffer = decoded;
      source.connect(offline.destination);
      source.start();
      const samples = (await offline.startRendering()).getChannelData(0);
      if (!VoiceGuide.hasSignal(samples)) throw Error(cues.silence);
      const buffer = new ArrayBuffer(44 + samples.length * 2);
      const bytes = new DataView(buffer);
      for (const [offset, text] of [[0, "RIFF"], [8, "WAVEfmt "], [36, "data"]]) {
        for (let i = 0; i < text.length; i++) bytes.setUint8(offset + i, text.charCodeAt(i));
      }
      bytes.setUint32(4, buffer.byteLength - 8, true);
      bytes.setUint32(16, 16, true);
      bytes.setUint16(20, 1, true);
      bytes.setUint16(22, 1, true);
      bytes.setUint32(24, rate, true);
      bytes.setUint32(28, rate * 2, true);
      bytes.setUint16(32, 2, true);
      bytes.setUint16(34, 16, true);
      bytes.setUint32(40, samples.length * 2, true);
      samples.forEach((sample, i) => {
        const value = Math.max(-1, Math.min(1, sample));
        bytes.setInt16(44 + i * 2, value * (value < 0 ? 32768 : 32767), true);
      });
      return new Blob([buffer], { type: "audio/wav" });
    } finally {
      await context.close();
    }
  }

  async function post(path, { body, type, timeout = RESULT_LIMIT, controller, frame } = {}) {
    const headers = { "X-Seenext-Web": "1" };
    if (type) headers["Content-Type"] = type;
    if (frame) headers["X-Seenext-Frame"] = frame;
    const signal = controller?.signal;
    if (signal?.aborted) throw new DOMException("请求已取消", "AbortError");
    const request = new AbortController();
    const abort = () => request.abort();
    signal?.addEventListener("abort", abort, { once: true });
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; abort(); }, timeout);
    try {
      const response = await fetch(path, { method: "POST", headers, body, signal: request.signal });
      if (response.status === 204) return null;
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw Error(payload.error || "请求失败，请检查手机服务。");
      return payload;
    } catch (error) {
      if (timedOut && path === "/transcribe") throw Error(cues.timeout);
      if (error.name === "AbortError" || error instanceof TypeError) {
        throw Error("手机服务未连接或响应超时，请再试一次。");
      }
      throw error;
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  }

  async function confirm(controller, text = "") {
    // Finish the current live frame before starting confirmation, without queuing more live frames.
    await state.live?.done;
    return post("/precise", {
      body: text ? JSON.stringify({ spoken_text: text }) : undefined,
      type: text ? "application/json" : undefined,
      controller,
    });
  }

  async function findPrecisely() {
    setMode("precise");
    stopSpeech();
    show("");
    guide.say(cues.precise);
    const generation = state.generation;
    const controller = new AbortController();
    state.request = controller;
    try {
      const result = await confirm(controller);
      if (generation === state.generation) acceptResult(result, false, cues.afterPrecise);
    } catch (error) {
      if (generation === state.generation) show(`${error.message} ${cues.afterPrecise}`, true);
    } finally {
      resumeVision(generation);
    }
  }

  function resumeVision(generation) {
    if (generation !== state.generation) return;
    state.request = null;
    setMode("live");
  }

  function acceptResult(result, live = false, ending = "") {
    if (result.frame) state.lastTag = result.frame;
    const line = String(result.speech || "").trim();
    if (!line || result.speak === false) {
      if (!live) show(`本次识别没有可播报的结果。${ending}`, true);
      return;
    }
    const changed = line !== state.lastResult?.speech ||
      (result.risk_level === "high" && state.lastResult?.risk_level !== "high");
    state.lastResult = result;
    if (!live || result.risk_level === "high" || !guide.active) {
      show(ending ? line + " " + ending : line, !live || changed);
    }
  }

  function recognizeLive() {
    if (state.mode !== "live" || state.live || !state.frameTag || state.frameTag === state.lastTag || document.hidden) return;
    const generation = state.generation;
    const requestedFrame = state.frameTag;
    const controller = new AbortController();
    const operation = { controller };
    state.live = operation;
    operation.done = (async () => {
      try {
        const result = await post("/live", { controller, frame: state.lastTag });
        if (generation === state.generation && result) {
          state.lastTag = result.frame;
          if (state.mode === "live" && !preview.hidden) acceptResult(result, true);
        }
      } catch (error) {
        if (generation === state.generation && state.mode === "live") {
          state.lastTag = requestedFrame;
          show(error.message, true);
        }
      } finally {
        if (state.live === operation) state.live = null;
      }
    })();
  }

  function resetFrame(label) {
    if (state.frameUrl) URL.revokeObjectURL(state.frameUrl);
    state.frameUrl = "";
    state.frameTag = "";
    preview.hidden = true;
    preview.removeAttribute("src");
    if (cameraState.textContent !== label) cameraState.textContent = label;
    if (state.mode === "live" && state.lastResult) {
      state.lastResult = null;
      stopSpeech();
      show("");
    }
  }

  async function pollFrame(generation) {
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 4500);
    try {
      const response = await fetch("/preview", {
        cache: "no-store",
        headers: state.frameTag ? { "If-None-Match": state.frameTag } : {},
        signal: request.signal,
      });
      if (generation !== state.polling || response.status === 304) return;
      if (response.status === 204) {
        resetFrame("等待眼镜画面");
        connectionLost("missing");
        return;
      }
      if (!response.ok) throw Error();
      const image = await response.blob();
      if (generation !== state.polling) return;
      const previous = state.frameUrl;
      state.frameUrl = URL.createObjectURL(image);
      state.frameTag = response.headers.get("ETag") || "";
      preview.src = state.frameUrl;
      preview.hidden = false;
      if (cameraState.textContent) cameraState.textContent = "";
      if (previous) URL.revokeObjectURL(previous);
      if (link === "missing" || link === "down") show("眼镜连接已恢复，可继续操作。", true);
      link = "connected";
    } catch {
      if (generation === state.polling) {
        resetFrame("手机服务未连接");
        connectionLost("down");
      }
    } finally {
      clearTimeout(timeout);
    }
  }

  function connectionLost(next) {
    if (link === next) return;
    const wasConnected = link === "connected";
    link = next;
    if (wasConnected) {
      stopVision(false);
      show("眼镜连接已断开，正在尝试重连。", true);
    } else if (state.mode !== "off") {
      show("智能眼镜未连接，请检查眼镜电源和无线连接。", true);
    }
  }

  async function poll(generation) {
    await pollFrame(generation);
    if (generation !== state.polling) return;
    recognizeLive();
    state.timer = setTimeout(() => poll(generation), 650);
  }

  function pause() {
    state.polling++;
    clearTimeout(state.timer);
    state.pointer = null;
    stopVision(false);
    resetFrame("等待眼镜画面");
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pause();
    else poll(++state.polling);
  });
  window.addEventListener("pagehide", pause);
  if (app) window.addEventListener("phone-background", () => {
    state.pointer = null;
    stopVision(false);
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && !document.hidden) {
      clearTimeout(state.timer);
      poll(++state.polling);
    }
  });

  setMode("off");
  guide.init("seenext-hub-guide-v1", () => state.mode === "off");
  if (!document.hidden) poll(state.polling);
})();
