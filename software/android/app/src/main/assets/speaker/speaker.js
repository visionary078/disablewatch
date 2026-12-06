(() => {
  const speech = document.querySelector("#speech");
  const preview = document.querySelector("#preview");
  const cameraState = document.querySelector("#camera-state");
  const talk = document.querySelector("#talk-btn");
  const precise = document.querySelector("#precise-btn");
  const settingsButton = document.querySelector("#open-settings");
  const settings = document.querySelector("#settings");
  const announce = document.querySelector("#announce");
  const REQUEST_HEADER = { "X-Seenext-Web": "1" };
  const RECORD_LIMIT = 30000;
  const RESULT_LIMIT = 145000;
  let frameTag = "";
  let frameUrl = "";
  let recording;
  let sending = false;
  let finding = false;
  let preciseMode = false;
  let modeEpoch = -1;
  let lastResult;
  let lastSpokenAt = 0;
  let lastSeq = null;
  let pollTimer;
  let pollGeneration = 0;
  let operation = 0;

  try {
    announce.checked = localStorage.getItem("seenext-web-announce") !== "off";
  } catch {
    // Browsers can disable persistent storage.
  }

  announce.addEventListener("change", () => {
    if (!announce.checked) window.speechSynthesis?.cancel();
    try {
      localStorage.setItem("seenext-web-announce", announce.checked ? "on" : "off");
    } catch {
      // The current setting still applies for this visit.
    }
  });

  settingsButton.addEventListener("click", () => {
    cancelRecording();
    settings.showModal();
  });
  settings.addEventListener("close", () => settingsButton.focus());

  talk.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || !event.isPrimary || recording) return;
    talk.setPointerCapture(event.pointerId);
    beginRecording(event.pointerId);
  });
  talk.addEventListener("pointerup", (event) => {
    if (recording?.input !== event.pointerId) return;
    if (talk.contains(document.elementFromPoint(event.clientX, event.clientY))) finishRecording();
    else cancelRecording();
  });
  for (const type of ["pointercancel", "lostpointercapture"]) {
    talk.addEventListener(type, (event) => {
      if (recording?.input === event.pointerId) cancelRecording();
    });
  }
  talk.addEventListener("contextmenu", (event) => event.preventDefault());
  talk.addEventListener("keydown", (event) => {
    if (event.key !== " ") return;
    event.preventDefault();
    if (!event.repeat) beginRecording("space");
  });
  talk.addEventListener("keyup", (event) => {
    if (event.key !== " ") return;
    event.preventDefault();
    if (recording?.input === "space") finishRecording();
  });
  talk.addEventListener("click", (event) => {
    if (event.detail !== 0) return;
    if (recording?.input === "activation") finishRecording();
    else beginRecording("activation");
  });
  talk.addEventListener("blur", () => {
    if (recording?.input === "space") cancelRecording();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.repeat && event.target === talk) event.preventDefault();
    if (event.key === "Escape") cancelRecording();
  });
  precise.addEventListener("click", findPrecisely);

  function show(text, aloud = false) {
    speech.textContent = text;
    if (!aloud || !announce.checked || settings.open || document.hidden || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 0.92;
    window.speechSynthesis.speak(utterance);
    lastSpokenAt = Date.now();
  }

  function stopTracks(stream) {
    stream?.getTracks().forEach((track) => track.stop());
  }

  async function beginRecording(input) {
    if (recording || sending || settings.open) return;
    if (finding) {
      show("正在精准寻找，请稍候。", true);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      show("此浏览器无法录音，请在手机浏览器打开本机网页。", true);
      return;
    }
    window.speechSynthesis?.cancel();
    operation++;
    const capture = { input, chunks: [], cancelled: false };
    recording = capture;
    talk.setAttribute("aria-pressed", "true");
    show("正在打开麦克风。");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (recording !== capture) {
        stopTracks(stream);
        return;
      }
      capture.stream = stream;
      const recorder = new MediaRecorder(stream);
      capture.recorder = recorder;
      recorder.ondataavailable = ({ data }) => {
        if (data.size) capture.chunks.push(data);
      };
      recorder.onstop = () => processRecording(capture);
      recorder.onerror = () => {
        if (recording === capture) {
          cancelRecording(false);
          show("录音中断，请再说一次。", true);
        }
      };
      recorder.start();
      capture.timer = setTimeout(finishRecording, RECORD_LIMIT);
      show("正在听，松开提交。");
    } catch (error) {
      if (recording !== capture) return;
      cancelRecording(false);
      show(error.name === "NotAllowedError" ? "请在浏览器允许麦克风，再按住说话。" : "无法打开麦克风，请再试一次。", true);
    }
  }

  function clearRecording() {
    const capture = recording;
    if (!capture) return null;
    recording = undefined;
    clearTimeout(capture.timer);
    talk.setAttribute("aria-pressed", "false");
    return capture;
  }

  function cancelRecording(report = true) {
    const capture = clearRecording();
    if (!capture) return;
    capture.cancelled = true;
    if (capture.recorder?.state === "recording") capture.recorder.stop();
    stopTracks(capture.stream);
    if (report) show("已取消录音。");
  }

  function finishRecording() {
    const capture = clearRecording();
    if (!capture) return;
    if (capture.recorder?.state !== "recording") {
      show("麦克风就绪后，请再按住说话。", true);
      return;
    }
    sending = true;
    show("正在识别刚才的话。");
    capture.recorder.stop();
  }

  async function processRecording(capture) {
    stopTracks(capture.stream);
    if (capture.cancelled) return;
    const generation = pollGeneration;
    try {
      const audio = new Blob(capture.chunks, { type: capture.recorder.mimeType });
      if (!audio.size) throw Error("没听清，请再说一次。");
      const wav = await toWav(audio);
      if (generation !== pollGeneration) return;
      const result = await post("/transcribe", wav, "audio/wav", 65000);
      if (generation !== pollGeneration) return;
      const text = String(result.text || "").trim();
      if (!text) throw Error("没听清，请再说一次。");
      show("正在识别。");
      const answer = await post("/precise", JSON.stringify({ spoken_text: text }), "application/json", RESULT_LIMIT);
      if (generation === pollGeneration) acceptResult(answer);
    } catch (error) {
      if (generation === pollGeneration) show(error.message || "语音识别失败，请再说一次。", true);
    } finally {
      sending = false;
    }
  }

  async function toWav(audio) {
    const context = new AudioContext();
    try {
      const decoded = await context.decodeAudioData(await audio.arrayBuffer());
      const rate = 16000;
      const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * rate), rate);
      const source = offline.createBufferSource();
      source.buffer = decoded;
      source.connect(offline.destination);
      source.start();
      const samples = (await offline.startRendering()).getChannelData(0);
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

  async function post(path, body, contentType, timeout = 8000) {
    const headers = { ...REQUEST_HEADER };
    if (contentType) headers["Content-Type"] = contentType;
    const response = await fetch(path, {
      method: "POST",
      headers,
      body,
      signal: AbortSignal.timeout(timeout),
    }).catch(() => { throw Error("手机服务未连接或响应超时，请再试一次。"); });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(payload.error || "请求失败，请检查手机服务。");
    return payload;
  }

  async function findPrecisely() {
    if (finding || preciseMode) {
      operation++;
      finding = false; preciseMode = false;
      precise.textContent = "精确识别";
      precise.removeAttribute("aria-busy");
      window.speechSynthesis?.cancel();
      try { await post("/cancel-precise", undefined, undefined, 4500); show("已取消精确识别。"); }
      catch (error) { show(error.message, true); }
      return;
    }
    if (recording || sending) { show("请先结束语音输入。", true); return; }
    window.speechSynthesis?.cancel();
    const ticket = ++operation;
    const generation = pollGeneration;
    finding = true; preciseMode = true;
    precise.textContent = "取消精确识别";
    precise.setAttribute("aria-busy", "true");
    show("正在精准寻找，再次点击或双击镜腿取消。");
    try {
      const answer = await post("/precise", undefined, undefined, RESULT_LIMIT);
      if (generation === pollGeneration && operation === ticket && !answer.cancelled) acceptResult(answer);
    } catch (error) {
      if (generation === pollGeneration && operation === ticket) { preciseMode = false; show(error.message, true); }
    } finally {
      if (operation === ticket) {
        finding = false; precise.removeAttribute("aria-busy");
        precise.textContent = preciseMode ? "取消精确识别" : "精确识别";
      }
    }
  }

  async function pollControl(generation) {
    try {
      const response = await fetch("/status", { cache: "no-store", signal: AbortSignal.timeout(4500) });
      if (!response.ok || generation !== pollGeneration) return;
      const state = await response.json();
      if (generation !== pollGeneration || typeof state.control_epoch !== "number") return;
      if (state.control_epoch !== modeEpoch) {
        if (modeEpoch >= 0 && !state.precise_active) {
          operation++; finding = false;
          precise.removeAttribute("aria-busy");
          window.speechSynthesis?.cancel();
        }
        modeEpoch = state.control_epoch;
        preciseMode = Boolean(state.precise_active);
        precise.textContent = preciseMode ? "取消精确识别" : "精确识别";
      }
    } catch { /* Hardware control state reconnects with the next poll. */ }
  }

  function acceptResult(result) {
    lastSeq = result.seq;
    if (result.error) {
      show(result.error, true);
      return;
    }
    const line = String(result.speech || "").trim();
    if (!line || result.speak === false) {
      show("本次识别没有可播报的结果。");
      return;
    }
    lastResult = result;
    show(line, true);
  }

  function resetFrame(label) {
    if (frameUrl) URL.revokeObjectURL(frameUrl);
    frameUrl = "";
    frameTag = "";
    preview.hidden = true;
    preview.removeAttribute("src");
    cameraState.textContent = label;
  }

  async function pollFrame(generation) {
    try {
      const response = await fetch("/preview", {
        cache: "no-store",
        headers: frameTag ? { "If-None-Match": frameTag } : {},
        signal: AbortSignal.timeout(4500),
      });
      if (generation !== pollGeneration) return;
      if (response.status === 304) return;
      if (response.status === 204) {
        resetFrame("等待眼镜画面");
        return;
      }
      if (!response.ok) throw Error();
      const image = await response.blob();
      if (generation !== pollGeneration) return;
      const previous = frameUrl;
      frameUrl = URL.createObjectURL(image);
      frameTag = response.headers.get("ETag") || "";
      preview.src = frameUrl;
      preview.hidden = false;
      cameraState.textContent = "眼镜取景";
      if (previous) URL.revokeObjectURL(previous);
    } catch {
      if (generation === pollGeneration) resetFrame("手机服务未连接");
    }
  }

  async function pollSpeech(generation) {
    if (recording || sending || finding) return;
    const before = operation;
    try {
      const response = await fetch("/speech", { cache: "no-store", signal: AbortSignal.timeout(4500) });
      if (!response.ok) return;
      const result = await response.json();
      if (generation !== pollGeneration || before !== operation || recording || sending || finding) return;
      if (lastSeq !== null && result.seq < lastSeq) {
        lastResult = undefined;
      }
      if (result.seq === lastSeq) return;
      lastSeq = result.seq;
      if (result.error) {
        show(result.error, true);
        return;
      }
      const line = String(result.speech || "").trim();
      if (!line || result.speak === false) return;
      const changed = line !== lastResult?.speech || (result.risk_level === "high" && lastResult?.risk_level !== "high");
      const uncertain = result.direction === "未确定" && Date.now() - lastSpokenAt >= 4000;
      lastResult = result;
      show(line, result.mode === "precise" || changed || uncertain);
    } catch {
      // The next poll reconnects after a temporary service interruption.
    }
  }

  async function poll(generation) {
    await Promise.all([pollFrame(generation), pollSpeech(generation), pollControl(generation)]);
    if (generation !== pollGeneration) return;
    pollTimer = setTimeout(() => poll(generation), 650);
  }

  function pause() {
    pollGeneration++;
    clearTimeout(pollTimer);
    cancelRecording(false);
    window.speechSynthesis?.cancel();
    resetFrame("等待眼镜画面");
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pause();
    else poll(++pollGeneration);
  });
  window.addEventListener("pagehide", pause);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && !document.hidden) {
      clearTimeout(pollTimer);
      poll(++pollGeneration);
    }
  });
  if (!document.hidden) poll(pollGeneration);
})();
