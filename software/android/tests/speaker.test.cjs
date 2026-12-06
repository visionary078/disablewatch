const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "../app/src/main/assets/speaker/speaker.js"), "utf8");
const tick = () => new Promise(setImmediate);

function openSpeaker({ waitForPermission = false, failPrecise = false, liveFrame = false, app, duration = 1 } = {}) {
  const elements = new Map();
  const requests = [];
  const spoken = [];
  let grantPermission;
  let resolveLive;
  let tracksStopped = 0;
  const element = () => ({
    attributes: new Map(), handlers: new Map(), dataset: {}, children: [], checked: true, hidden: true, textContent: "",
    addEventListener(type, handler) { this.handlers.set(type, handler); },
    emit(type, event = {}) { this.handlers.get(type)?.(event); },
    setAttribute(name, value) { this.attributes.set(name, value); },
    removeAttribute(name) { this.attributes.delete(name); },
    setPointerCapture() {},
    focus() {},
    querySelector() { return null; }, showModal() { this.open = true; }, close() { this.open = false; this.emit("close"); },
    append(...children) { this.children.push(...children); },
    prepend(child) { this.children.unshift(child); },
  });
  const document = Object.assign(element(), {
    hidden: false,
    querySelector(key) {
      if (!elements.has(key)) elements.set(key, element());
      return elements.get(key);
    },
    getElementById(id) { return this.querySelector("#" + id); },
    createElement: element,
  });
  class MediaRecorder {
    constructor() { this.mimeType = "audio/webm"; }
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      this.ondataavailable({ data: new Blob(["audio"]) });
      this.onstop();
    }
  }
  class AudioContext {
    decodeAudioData() { return Promise.resolve({ duration }); }
    close() { return Promise.resolve(); }
  }
  class OfflineAudioContext {
    createBufferSource() { return { connect() {}, start() {} }; }
    startRendering() { return Promise.resolve({ getChannelData: () => new Float32Array(16).fill(.1) }); }
  }
  const window = Object.assign(element(), {
    MediaRecorder, PhoneApp: app,
    speechSynthesis: { cancel() {}, speak(utterance) { spoken.push(utterance.text); utterance.onend?.(); } },
  });
  const stream = { getTracks: () => [{ stop() { tracksStopped++; } }] };
  const navigator = { mediaDevices: { getUserMedia: () => waitForPermission
    ? new Promise((resolve) => { grantPermission = () => resolve(stream); })
    : Promise.resolve(stream) } };
  const fetch = async (url, options) => {
    requests.push({ url, options });
    if (url === "/preview") {
      return liveFrame
        ? { status: 200, ok: true, headers: { get: () => "current" }, blob: async () => new Blob(["frame"]) }
        : { status: 204, ok: true };
    }
    if (url === "/live") return new Promise((resolve) => { resolveLive = () => resolve({
      ok: true, json: async () => ({ frame: "current", speech: "迟到的结果。" }),
    }); });
    if (url === "/transcribe") return { ok: true, json: async () => ({ text: "找可乐" }) };
    assert.equal(url, "/precise");
    return failPrecise
      ? { ok: false, json: async () => ({ error: "还没有新的眼镜画面" }) }
      : { ok: true, json: async () => ({
        speech: "正在帮你找可乐。", command: options.body ? "寻找可乐" : "",
      }) };
  };
  const context = vm.createContext({
    window, document, fetch, navigator, MediaRecorder, AudioContext, OfflineAudioContext, Blob,
    // Android 11's stock WebView has AbortController but lacks AbortSignal.timeout().
    URL, AbortController, AbortSignal: {}, DOMException, queueMicrotask,
    SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
    localStorage: { getItem: key => key.includes("guide") ? "1" : null, setItem() {} }, setTimeout: () => 1, clearTimeout() {},
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../../server/static/glasses/shared/voice-guide.js"), "utf8"), context);
  vm.runInContext(source, context);
  return {
    elements, requests, spoken, grant: () => grantPermission(), tracksStopped: () => tracksStopped,
    finishLive: () => resolveLive(),
    window,
  };
}

function swipe(surface, id, to, phase = "complete") {
  const start = { pointerId: id, clientX: 200, clientY: 300 };
  const end = { ...start, clientX: to[0], clientY: to[1] };
  if (phase !== "release") {
    surface.emit("pointerdown", { ...start, button: 0, isPrimary: true, target: { closest: () => null } });
    surface.emit("pointermove", end);
  }
  if (phase !== "hold") surface.emit("pointerup", end);
}

test("holding twice submits the same phrase on two independent recordings", async () => {
  const { elements, requests, spoken, tracksStopped } = openSpeaker();
  const talk = elements.get("#talk-btn");
  const surface = elements.get("#viewfinder");
  swipe(surface, 5, [200, 150]);
  for (let i = 0; i < 2; i++) {
    swipe(surface, i, [60, 300], "hold");
    await tick();
    assert.equal(talk.attributes.get("aria-pressed"), "true");
    swipe(surface, i, [60, 300], "release");
    await tick();
  }
  assert.equal(tracksStopped(), 2);
  const uploads = requests.filter(({ url }) => url === "/transcribe");
  assert.equal(uploads.length, 2);
  assert.equal(uploads[0].options.body.type, "audio/wav");
  assert.equal(Buffer.from(await uploads[0].options.body.arrayBuffer()).subarray(0, 4).toString(), "RIFF");
  const precise = requests.filter(({ url }) => url === "/precise");
  assert.deepEqual(precise.map(({ options }) => JSON.parse(options.body).spoken_text), ["找可乐", "找可乐"]);
  assert.equal(precise[0].options.headers["X-Seenext-Web"], "1");
  assert.equal(spoken.filter(line => line === "正在帮你找可乐。").length, 2);
  assert.equal(spoken.filter(line => line === "进入语音识别。").length, 2);
  assert.equal(spoken.filter(line => line === "已返回视觉识别。").length, 2);
  assert.deepEqual(elements.get("#history").children.map((row) => row.children[0].textContent), ["寻找可乐", "寻找可乐"]);
});

test("the embedded home opens native settings and stops recognition when backgrounded", async () => {
  let opened = 0;
  let stopped = 0;
  const app = { openConnection() { opened++; }, stopSpeech() { stopped++; }, speak() {} };
  const { elements, requests, window, finishLive } = openSpeaker({ liveFrame: true, app });
  await tick();
  const button = elements.get("#connection-btn");
  assert.equal(button.hidden, false);
  button.emit("click");
  assert.equal(opened, 1);
  const surface = elements.get("#viewfinder");
  swipe(surface, 8, [200, 150]);
  const live = requests.find(({ url }) => url === "/live");
  assert.ok(live, "preview on a WebView without AbortSignal.timeout enables live recognition");
  window.emit("phone-background");
  assert.equal(surface.dataset.mode, "off");
  assert.equal(live.options.signal.aborted, true);
  assert.ok(stopped > 0);
  finishLive();
  await tick();
  assert.equal(elements.get("#speech").textContent, "");
});

test("releasing before microphone permission resolves stops the late stream without uploading", async () => {
  const { elements, requests, grant, tracksStopped } = openSpeaker({ waitForPermission: true });
  const talk = elements.get("#talk-btn");
  const surface = elements.get("#viewfinder");
  swipe(surface, 5, [200, 150]);
  swipe(surface, 1, [60, 300]);
  grant();
  await tick();
  assert.equal(talk.attributes.get("aria-pressed"), "false");
  assert.equal(tracksStopped(), 1);
  assert.equal(requests.some(({ url }) => url === "/transcribe"), false);
});

test("precise search reports missing fresh frames and resets the busy state", async () => {
  const { elements, requests, spoken } = openSpeaker({ failPrecise: true });
  const surface = elements.get("#viewfinder");
  swipe(surface, 1, [200, 150]);
  swipe(surface, 2, [200, 150]);
  assert.equal(surface.dataset.mode, "precise");
  await tick();
  assert.equal(surface.dataset.mode, "live");
  assert.equal(spoken.at(-1), "还没有新的眼镜画面 已返回实时视觉识别。");
  assert.equal(requests.find(({ url }) => url === "/precise").options.body, undefined);
});

test("downward swipe aborts live work and ignores results delivered after stopping", async () => {
  const { elements, requests, spoken, finishLive } = openSpeaker({ liveFrame: true });
  const surface = elements.get("#viewfinder");
  await tick();
  assert.equal(requests.some(({ url }) => url === "/live"), false);
  swipe(surface, 1, [200, 150]);
  const live = requests.find(({ url }) => url === "/live");
  assert.ok(live);
  swipe(surface, 2, [200, 450]);
  assert.equal(live.options.signal.aborted, true);
  finishLive();
  await tick();
  assert.equal(surface.dataset.mode, "off");
  assert.equal(spoken.at(-1), "识别关闭。");
  assert.ok(!spoken.includes("迟到的结果。"));
  assert.equal(elements.get("#speech").textContent, "");
});

test("confirmation waits for the in-flight live frame and then resumes", async () => {
  const { elements, requests, spoken, finishLive } = openSpeaker({ liveFrame: true });
  const surface = elements.get("#viewfinder");
  await tick();
  swipe(surface, 1, [200, 150]);
  swipe(surface, 2, [200, 150]);
  assert.equal(requests.some(({ url }) => url === "/precise"), false);
  finishLive();
  await tick();
  assert.equal(requests.filter(({ url }) => url === "/precise").length, 1);
  assert.equal(surface.dataset.mode, "live");
  assert.equal(spoken.at(-1), "正在帮你找可乐。 已返回实时视觉识别。");
});

test("zero-duration recording reports localized silence instead of DOMException", async () => {
  const { elements, requests, spoken } = openSpeaker({ duration: 0 });
  const surface = elements.get("#viewfinder");
  swipe(surface, 1, [200, 150]);
  swipe(surface, 2, [60, 300], "hold");
  await tick();
  swipe(surface, 2, [60, 300], "release");
  await tick();
  assert.equal(requests.some(({ url }) => url === "/transcribe"), false);
  assert.equal(spoken.at(-1), "未听到语音输入，请重新说话。");
});
