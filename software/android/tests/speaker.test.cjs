const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "../app/src/main/assets/speaker/speaker.js"), "utf8");
const tick = () => new Promise(setImmediate);

function openSpeaker({ waitForPermission = false, failPrecise = false, deferPrecise = false } = {}) {
  const elements = new Map();
  const requests = [];
  const spoken = [];
  let grantPermission;
  let finishPrecise;
  let tracksStopped = 0;
  const element = () => ({
    attributes: new Map(), handlers: new Map(), checked: true, hidden: true, textContent: "",
    addEventListener(type, handler) { this.handlers.set(type, handler); },
    emit(type, event = {}) { this.handlers.get(type)?.(event); },
    setAttribute(name, value) { this.attributes.set(name, value); },
    removeAttribute(name) { this.attributes.delete(name); },
    setPointerCapture() {},
    contains(node) { return node === this; },
  });
  const document = Object.assign(element(), {
    hidden: false,
    querySelector(key) {
      if (!elements.has(key)) elements.set(key, element());
      return elements.get(key);
    },
    elementFromPoint() { return elements.get("#talk-btn"); },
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
    decodeAudioData() { return Promise.resolve({ duration: 1 }); }
    close() { return Promise.resolve(); }
  }
  class OfflineAudioContext {
    createBufferSource() { return { connect() {}, start() {} }; }
    startRendering() { return Promise.resolve({ getChannelData: () => new Float32Array(16) }); }
  }
  const window = Object.assign(element(), {
    MediaRecorder,
    speechSynthesis: { cancel() {}, speak({ text }) { spoken.push(text); } },
  });
  const stream = { getTracks: () => [{ stop() { tracksStopped++; } }] };
  const navigator = { mediaDevices: { getUserMedia: () => waitForPermission
    ? new Promise((resolve) => { grantPermission = () => resolve(stream); })
    : Promise.resolve(stream) } };
  const fetch = async (url, options) => {
    requests.push({ url, options });
    if (url === "/preview") return { status: 204, ok: true };
    if (url === "/status") return { ok: true, json: async () => ({ control_epoch: 0, precise_active: false }) };
    if (url === "/cancel-precise") return { ok: true, json: async () => ({ status: "cancelled" }) };
    if (url === "/speech") return { ok: true, json: async () => ({ seq: 0 }) };
    if (url === "/transcribe") return { ok: true, json: async () => ({ text: "找可乐" }) };
    assert.equal(url, "/precise");
    if (deferPrecise) return new Promise(resolve => { finishPrecise = () => resolve({ok:true,json:async()=>({seq:9,speech:"不应播报的旧结果"})}); });
    return failPrecise
      ? { ok: false, json: async () => ({ error: "还没有新的眼镜画面" }) }
      : { ok: true, json: async () => ({ seq: 1, mode: "precise", speech: "正在帮你找可乐。" }) };
  };
  vm.runInNewContext(source, {
    window, document, fetch, navigator, MediaRecorder, AudioContext, OfflineAudioContext, Blob,
    URL, AbortSignal, SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
    localStorage: { getItem: () => null, setItem() {} }, setTimeout: () => 1, clearTimeout() {},
  });
  return { elements, requests, spoken, finish: () => finishPrecise(), grant: () => grantPermission(), tracksStopped: () => tracksStopped };
}

test("holding twice submits the same phrase on two independent recordings", async () => {
  const { elements, requests, spoken, tracksStopped } = openSpeaker();
  const talk = elements.get("#talk-btn");
  for (let i = 0; i < 2; i++) {
    talk.emit("pointerdown", { button: 0, isPrimary: true, pointerId: i });
    await tick();
    assert.equal(talk.attributes.get("aria-pressed"), "true");
    talk.emit("pointerup", { pointerId: i });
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
  assert.equal(spoken.length, 2);
});

test("releasing before microphone permission resolves stops the late stream without uploading", async () => {
  const { elements, requests, grant, tracksStopped } = openSpeaker({ waitForPermission: true });
  const talk = elements.get("#talk-btn");
  talk.emit("pointerdown", { button: 0, isPrimary: true, pointerId: 1 });
  talk.emit("pointerup", { pointerId: 1 });
  grant();
  await tick();
  assert.equal(talk.attributes.get("aria-pressed"), "false");
  assert.equal(tracksStopped(), 1);
  assert.equal(requests.some(({ url }) => url === "/transcribe"), false);
});

test("precise search reports missing fresh frames and resets the busy state", async () => {
  const { elements, requests, spoken } = openSpeaker({ failPrecise: true });
  const button = elements.get("#precise-btn");
  button.emit("click");
  assert.equal(button.attributes.get("aria-busy"), "true");
  await tick();
  assert.equal(button.attributes.has("aria-busy"), false);
  assert.equal(spoken.at(-1), "还没有新的眼镜画面");
  assert.equal(requests.find(({ url }) => url === "/precise").options.body, undefined);
});


test("pressing precise again cancels the shared mode and ignores the late response", async () => {
  const {elements, requests, spoken, finish} = openSpeaker({deferPrecise:true});
  await tick();
  const button=elements.get("#precise-btn");
  button.emit("click");
  await tick();
  assert.equal(button.textContent,"取消精确识别");
  button.emit("click");
  await tick();
  assert.equal(button.textContent,"精确识别");
  assert.equal(requests.filter(r=>r.url==="/cancel-precise").length,1);
  finish();
  await tick();
  assert.equal(spoken.includes("不应播报的旧结果"),false);
  assert.equal(button.attributes.has("aria-busy"),false);
});
