(function () {
  const DAY_MS = 24 * 60 * 60 * 1000;
  const NOTES_KEY = "phone-journal-v1";
  const USER_KEY = "phone-journal-user";
  const API_KEY = "phone-journal-api";
  const subtitleEl = document.getElementById("subtitle");
  const talkEl = document.getElementById("talk");
  const settingsEl = document.getElementById("settings");
  const apiEl = document.getElementById("api");
  const voice = { recording: false, starting: false, busy: false, turn: 0, recorder: null, chunks: [], stream: null, audio: null, browser: null, browserText: "", speakToken: 0 };
  const ttsCache = new Map();

  function userId() {
    let id = localStorage.getItem(USER_KEY);
    if (!id) {
      id = `phone-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
      localStorage.setItem(USER_KEY, id);
    }
    return id;
  }

  function apiBase() {
    return (localStorage.getItem(API_KEY) || location.origin).replace(/\/$/, "");
  }

  function jsonHeaders() {
    return { "Content-Type": "application/json" };
  }

  function loadNotes() {
    let rows = [];
    try {
      rows = JSON.parse(localStorage.getItem(NOTES_KEY) || "[]");
    } catch (error) {
      rows = [];
    }
    if (!Array.isArray(rows)) rows = [];
    const now = Date.now();
    const fresh = rows.filter((item) => item && item.text && now - Number(item.at || 0) < DAY_MS);
    localStorage.setItem(NOTES_KEY, JSON.stringify(fresh));
    return fresh;
  }

  function saveNotes(rows) {
    localStorage.setItem(NOTES_KEY, JSON.stringify(rows));
  }

  function showSubtitle(text) {
    subtitleEl.textContent = String(text || "").trim() || "点一下说话。";
  }

  function addLocal(role, text) {
    const line = String(text || "").trim().slice(0, 200);
    if (!line) return loadNotes();
    const rows = loadNotes();
    rows.push({ role: role, text: line, at: Date.now() });
    saveNotes(rows);
    return rows;
  }

  function stopSpeak() {
    voice.speakToken += 1;
    if (voice.audio) {
      voice.audio.pause();
      voice.audio = null;
    }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
  }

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
    voice.audio = new Audio(url);
    await voice.audio.play();
  }

  async function speak(text) {
    const spoken = String(text || "").trim().slice(0, 200);
    if (!spoken) return;
    stopSpeak();
    const token = voice.speakToken;
    const cached = ttsCache.get(spoken);
    if (cached) {
      ttsCache.delete(spoken);
      ttsCache.set(spoken, cached);
      try {
        if (token !== voice.speakToken) return;
        await playSpeech(cached);
        return;
      } catch (error) {
        if (token !== voice.speakToken) return;
        /* 缓存播不出来时再向服务要一次 */
      }
    }
    try {
      const response = await fetch(`${apiBase()}/tts`, {
        method: "POST",
        headers: jsonHeaders(),
        body: JSON.stringify({ text: spoken }),
      });
      if (token !== voice.speakToken) return;
      if (!response.ok) throw new Error("tts");
      const blob = await response.blob();
      if (token !== voice.speakToken) return;
      const url = URL.createObjectURL(blob);
      rememberSpeech(spoken, url);
      await playSpeech(url);
    } catch (error) {
      if (token !== voice.speakToken || !window.speechSynthesis) return;
      const utterance = new SpeechSynthesisUtterance(spoken);
      utterance.lang = "zh-CN";
      utterance.rate = 0.92;
      window.speechSynthesis.speak(utterance);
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
      return pcmToWav(rendered.getChannelData(0), rate);
    } finally {
      audioCtx.close();
    }
  }

  function extractError(payload, fallback) {
    const detail = payload && payload.detail;
    if (detail && typeof detail === "object") return detail.message || fallback;
    return detail || fallback;
  }

  function startBrowserSpeech() {
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) return;
    const rec = new Rec();
    rec.lang = "zh-CN";
    rec.continuous = true;
    rec.interimResults = true;
    rec._text = "";
    voice.browserText = "";
    rec.onresult = (event) => {
      rec._text = Array.from(event.results)
        .map((item) => item[0].transcript)
        .join("")
        .trim();
      voice.browserText = rec._text;
    };
    rec.onerror = () => {};
    voice.browser = rec;
    try {
      rec.start();
    } catch (error) {
      voice.browser = null;
    }
  }

  function stopBrowserSpeech() {
    const rec = voice.browser;
    voice.browser = null;
    if (rec) {
      try {
        rec.stop();
      } catch (error) {
        /* 浏览器识别已经停了 */
      }
    }
    return new Promise((resolve) => {
      setTimeout(() => resolve(String(rec ? rec._text : voice.browserText || "").trim()), 300);
    });
  }

  async function transcribe(blob) {
    const browserText = await stopBrowserSpeech();
    if (browserText) return browserText;
    let wav = blob;
    try {
      wav = await blobToWav(blob);
    } catch (error) {
      wav = blob;
    }
    const body = new FormData();
    body.append("audio", wav, "speech.wav");
    const response = await fetch(`${apiBase()}/asr`, { method: "POST", body });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(extractError(payload, "没听清"));
    return String(payload.text || "").trim();
  }

  async function handleSpoken(text, turn) {
    if (turn !== voice.turn) return;
    const line = String(text || "").trim().slice(0, 200);
    if (!line) {
      showSubtitle("没听清，请再说一次。");
      await speak("没听清，请再说一次。");
      return;
    }
    const notes = loadNotes();
    const response = await fetch(`${apiBase()}/journal/act`, {
      method: "POST",
      headers: jsonHeaders(),
      body: JSON.stringify({ user_id: userId(), text: line, notes: notes }),
    });
    const payload = await response.json().catch(() => ({}));
    if (turn !== voice.turn) return;
    if (!response.ok) throw new Error(extractError(payload, "没听清"));
    if (payload.action === "ask") {
      const speech = String(payload.speech || "这24小时里还没记下这件事。");
      showSubtitle(speech);
      await speak(speech);
      return;
    }
    addLocal("user", line);
    showSubtitle(`已经记下。${line}`);
    await speak("已经记下。");
  }

  async function startTalk() {
    if (voice.recording || voice.starting || voice.busy) return;
    voice.starting = true;
    voice.turn += 1;
    stopSpeak();
    voice.chunks = [];
    voice.browserText = "";
    try {
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      } catch (error) {
        showSubtitle("我听不见，请允许用麦克风。");
        await speak("我听不见，请允许用麦克风。");
        return;
      }
      voice.stream = stream;
      if (!window.MediaRecorder) {
        startBrowserSpeech();
        voice.recording = true;
        talkEl.classList.add("recording");
        talkEl.textContent = "说完再点一下";
        showSubtitle("正在听。");
        return;
      }
      try {
        const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
        voice.recorder = mime ? new MediaRecorder(voice.stream, { mimeType: mime }) : new MediaRecorder(voice.stream);
        voice.recorder.ondataavailable = (event) => {
          if (event.data && event.data.size) voice.chunks.push(event.data);
        };
        voice.recorder.start();
      } catch (error) {
        voice.recorder = null;
        if (voice.stream) {
          voice.stream.getTracks().forEach((track) => track.stop());
          voice.stream = null;
        }
        showSubtitle("无法开始录音，请检查麦克风。");
        await speak("无法开始录音，请检查麦克风。");
        return;
      }
      startBrowserSpeech();
      voice.recording = true;
      talkEl.classList.add("recording");
      talkEl.textContent = "说完再点一下";
      showSubtitle("正在听。");
    } finally {
      voice.starting = false;
    }
  }

  async function stopTalk() {
    if (!voice.recording || voice.busy) return;
    const turn = voice.turn;
    voice.recording = false;
    voice.busy = true;
    talkEl.disabled = true;
    talkEl.classList.remove("recording");
    talkEl.textContent = "正在识别";
    showSubtitle("正在识别刚才的话。");
    const recorder = voice.recorder;
    voice.recorder = null;
    try {
      const blob = await new Promise((resolve) => {
        if (!recorder) {
          resolve(new Blob());
          return;
        }
        recorder.onstop = () => resolve(new Blob(voice.chunks, { type: recorder.mimeType || "audio/webm" }));
        try {
          recorder.stop();
        } catch (error) {
          resolve(new Blob());
        }
      });
      if (voice.stream) {
        voice.stream.getTracks().forEach((track) => track.stop());
        voice.stream = null;
      }
      const text = await transcribe(blob);
      await handleSpoken(text, turn);
    } catch (error) {
      if (turn === voice.turn) {
        showSubtitle(error.message || "没听清，请再说一次。");
        await speak("没听清，请再说一次。");
      }
    } finally {
      voice.busy = false;
      talkEl.disabled = false;
      if (!voice.recording) talkEl.textContent = "说话";
    }
  }

  talkEl.addEventListener("click", () => {
    if (voice.recording) stopTalk();
    else startTalk();
  });

  document.getElementById("open-settings").addEventListener("click", () => {
    settingsEl.classList.toggle("hidden");
    apiEl.value = apiBase();
    localStorage.removeItem("phone-journal-token");
  });

  document.getElementById("save-settings").addEventListener("click", () => {
    localStorage.setItem(API_KEY, apiEl.value.trim() || location.origin);
    settingsEl.classList.add("hidden");
  });

  loadNotes();
  showSubtitle("点一下说话。");
})();
