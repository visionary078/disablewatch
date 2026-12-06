(function () {
  const PAUSE_MS = 200;
  const speechEl = document.getElementById("speech");
  const findingEl = document.getElementById("finding");
  const testerEl = document.getElementById("tester");
  const cameraNote = document.getElementById("camera-note");
  const preview = document.getElementById("preview");
  const lineEl = document.getElementById("line");
  const talkBtn = document.getElementById("talk");
  const arrived = document.getElementById("arrived");
  const frameLine = document.getElementById("frame-line");
  const tofLine = document.getElementById("tof-line");
  const chainNote = document.getElementById("chain-note");
  const settings = document.getElementById("settings");
  const state = {
    stream: null,
    holding: false,
    recognition: null,
    sent: "",
    lastText: "",
    pauseTimer: 0,
    waitedOnce: false,
    status: null,
    statusAt: 0,
    imageUrl: "",
    sessionId: localStorage.getItem("benchSession") || "",
  };
  if (!state.sessionId) {
    state.sessionId = Math.random().toString(36).slice(2) + Date.now().toString(36);
    localStorage.setItem("benchSession", state.sessionId);
  }

  document.getElementById("open-camera").addEventListener("click", openCamera);
  document.getElementById("look").addEventListener("click", () => sendUtterance("", "camera"));
  document.getElementById("send-line").addEventListener("click", () => sendUtterance(lineEl.value, "camera"));
  document.getElementById("use-hardware").addEventListener("click", () => sendUtterance(lineEl.value, "hardware"));
  talkBtn.addEventListener("pointerdown", beginTalk);
  talkBtn.addEventListener("pointerup", endTalk);
  talkBtn.addEventListener("pointercancel", endTalk);
  document.getElementById("tof-form").addEventListener("submit", sendMillimeters);
  document.getElementById("open-settings").addEventListener("click", () => {
    settings.hidden = !settings.hidden;
  });
  settings.addEventListener("submit", (event) => {
    event.preventDefault();
    localStorage.setItem("benchApi", document.getElementById("api").value.trim());
    localStorage.setItem("benchToken", document.getElementById("token").value.trim());
    settings.hidden = true;
  });
  document.getElementById("api").value = localStorage.getItem("benchApi") || "";
  document.getElementById("token").value = localStorage.getItem("benchToken") || "";
  refreshChain();
  setInterval(refreshChain, 1000);

  function api(path) {
    const base = (localStorage.getItem("benchApi") || "").replace(/\/$/, "");
    return base + path;
  }

  function authHeaders() {
    const token = localStorage.getItem("benchToken") || "";
    return token ? { "X-App-Token": token } : {};
  }

  async function openCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      cameraNote.textContent = "这个浏览器开不了摄像头。手机要用 https，电脑可以用 localhost。";
      return;
    }
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: "environment" },
      });
      preview.srcObject = state.stream;
      cameraNote.textContent = "摄像头已打开。说一句，或点看一眼。";
    } catch (error) {
      cameraNote.textContent = "没有拿到摄像头。手机打开这个页面需要 https。";
    }
  }

  function beginTalk(event) {
    event.preventDefault();
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    if (state.holding) return;
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      speechEl.textContent = "这个浏览器听不了。把这句话打进上面那一格再送出。";
      return;
    }
    state.holding = true;
    talkBtn.classList.add("holding");
    state.sent = "";
    state.lastText = "";
    state.waitedOnce = false;
    const recognition = new Recognition();
    recognition.lang = "zh-CN";
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.onresult = (result) => {
      let text = "";
      for (let i = 0; i < result.results.length; i += 1) text += result.results[i][0].transcript;
      noteTranscript(text.trim());
    };
    recognition.onerror = () => {};
    recognition.onend = () => {
      if (!state.holding) {
        talkBtn.classList.remove("holding");
        return;
      }
      window.clearTimeout(state.pauseTimer);
      flushPhrase(state.lastText);
      state.sent = "";
      state.lastText = "";
      state.waitedOnce = false;
      try {
        recognition.start();
      } catch (error) {}
    };
    state.recognition = recognition;
    recognition.start();
  }

  function noteTranscript(text) {
    if (!text || text === state.lastText) return;
    state.lastText = text;
    lineEl.value = text;
    state.waitedOnce = false;
    window.clearTimeout(state.pauseTimer);
    state.pauseTimer = window.setTimeout(() => flushPhrase(text), PAUSE_MS);
  }

  function flushPhrase(text) {
    const sent = state.sent && text.indexOf(state.sent) === 0 ? text.slice(state.sent.length).trim() : text.trim();
    if (!sent) return;
    if (!state.waitedOnce && /(?:找|的|帮我)$/.test(sent)) {
      state.waitedOnce = true;
      state.pauseTimer = window.setTimeout(() => flushPhrase(state.lastText), PAUSE_MS);
      return;
    }
    state.sent = text;
    state.waitedOnce = false;
    sendUtterance(sent, "camera");
  }

  function endTalk() {
    state.holding = false;
    window.clearTimeout(state.pauseTimer);
    flushPhrase(state.lastText);
    if (state.recognition) state.recognition.stop();
  }

  async function grabFrame() {
    if (!preview.videoWidth) throw new Error("先打开摄像头");
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 960 / preview.videoWidth);
    canvas.width = Math.max(320, Math.round(preview.videoWidth * scale));
    canvas.height = Math.max(180, Math.round(preview.videoHeight * scale));
    canvas.getContext("2d").drawImage(preview, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.86));
    if (!blob) throw new Error("拍照失败");
    return blob;
  }

  async function sendUtterance(text, source) {
    const spoken = String(text || "").trim();
    let image;
    try {
      if (source === "hardware") {
        const shot = await fetch(api("/frame.jpg"), { cache: "no-store", headers: authHeaders() });
        if (!shot.ok) throw new Error("还没看到画面");
        image = await shot.blob();
      } else {
        image = await grabFrame();
      }
    } catch (error) {
      speechEl.textContent = error.message || "没有画面";
      return;
    }
    const body = new FormData();
    body.append("image", image, "scene.jpg");
    body.append("spoken_text", spoken);
    body.append("mode", spoken ? "precise" : "live");
    body.append("client", "bench");
    body.append("session_id", state.sessionId);
    const distanceAge = state.status ? Number(state.status.tof_age_ms) + Date.now() - state.statusAt : Infinity;
    if (state.status && state.status.tof_fresh && state.status.tof_mm && distanceAge >= 0 && distanceAge <= 3000) {
      body.append("tof_mm", String(state.status.tof_mm));
    }
    speechEl.textContent = spoken ? "正在看。" : "正在看眼前。";
    try {
      const res = await fetch(api("/infer"), { method: "POST", headers: authHeaders(), body });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload.detail || payload.error || "还没送到");
      showResult(payload, source);
    } catch (error) {
      speechEl.textContent = error.message || "识别失败";
    }
  }

  function showResult(payload, source) {
    const result = payload.result || {};
    const task = payload.task || {};
    const line = String(result.speech || result.action || "").trim() || "这一帧没有要说的话";
    if (payload.state_current === false && payload.speak === false) return;
    speechEl.textContent = line;
    if (payload.state_current !== false) {
      const goal = String(task.main_task || "").replace(/请|帮我|一下/g, "").replace(/找|买|拿/g, "").trim();
      findingEl.textContent = task.decision === "done" && !goal ? "正在找：已经找到" : "正在找：" + (goal || "还没有");
      const parts = [
        source === "hardware" ? "画面来自刚接到的硬件" : "画面来自这台设备的摄像头",
        result.reference_form ? "形状 " + result.reference_form : "",
        result.anchor ? "参照 " + result.anchor : "",
        result.direction ? "方向 " + result.direction : "",
        payload.speak === false ? "这一句不念" : "这一句会念",
      ];
      testerEl.textContent = parts.filter(Boolean).join("，");
    }
    if (window.speechSynthesis && payload.speak !== false) {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(line);
      utterance.lang = "zh-CN";
      utterance.rate = 0.92;
      window.speechSynthesis.speak(utterance);
    }
  }

  async function refreshChain() {
    const requestedAt = Date.now();
    let payload;
    try {
      const res = await fetch(api("/status"), { cache: "no-store", headers: authHeaders() });
      if (!res.ok) {
        if (res.status === 401) chainNote.textContent = "请在连接设置里填写正确的使用口令。";
        return;
      }
      payload = await res.json();
    } catch (error) {
      return;
    }
    state.status = payload;
    state.statusAt = requestedAt;
    frameLine.textContent = payload.has_frame
      ? "画面：已到，" + payload.frame_bytes + " 字节，" + ageText(payload.frame_age_ms) + "。"
      : "画面：还没到。";
    if (payload.has_frame) {
      arrived.hidden = false;
      try {
        const shot = await fetch(api("/frame.jpg"), { cache: "no-store", headers: authHeaders() });
        if (shot.ok) {
          const next = URL.createObjectURL(await shot.blob());
          const previous = state.imageUrl;
          state.imageUrl = next;
          arrived.src = next;
          if (previous) URL.revokeObjectURL(previous);
        }
      } catch (error) {
        chainNote.textContent = "画面暂时没有取到。";
      }
    }
    if (!payload.tof_mm) {
      tofLine.textContent = "测距：还没到。";
    } else if (payload.tof_fresh) {
      tofLine.textContent = "测距：" + payload.tof_mm + " 毫米，会说成" + (payload.tof_band || "较远") + "。还新鲜。";
    } else {
      tofLine.textContent = "测距：" + payload.tof_mm + " 毫米，已经超过 3 秒，下一句不带上。";
    }
  }

  function ageText(ms) {
    if (ms < 0) return "还没有";
    if (ms < 1500) return "刚刚";
    return Math.round(ms / 1000) + " 秒前";
  }

  async function sendMillimeters(event) {
    event.preventDefault();
    const mm = document.getElementById("mm").value.trim();
    try {
      const res = await fetch(api("/tof"), {
        method: "POST",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ mm: Number(mm) }),
      });
      const payload = await res.json().catch(() => ({}));
      chainNote.textContent = res.ok ? "这个数已经收下。" : payload.error || payload.detail || "这个数没有收下。";
      refreshChain();
    } catch (error) {
      chainNote.textContent = "测距没有送到，请检查连接。";
    }
  }
})();
