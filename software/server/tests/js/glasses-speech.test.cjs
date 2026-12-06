const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('monitor sends configured credentials for summary, events and image blobs', async () => {
  const nodes = new Map();
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, {value: '', classList: {toggle() {}},
      addEventListener() {}, querySelectorAll: () => []});
    return nodes.get(id);
  };
  const requests = [];
  const html = fs.readFileSync(path.join(__dirname, '../../static/monitor/index.html'), 'utf8');
  vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], {
    document: {getElementById: node},
    localStorage: {getItem: () => 'secret', setItem() {}},
    URL: {createObjectURL: () => 'blob:preview', revokeObjectURL() {}},
    setInterval() {},
    fetch: async (url, options) => {
      requests.push({url, options});
      return {ok: options.headers['X-App-Token'] === 'secret', status: 200,
        json: async () => url.includes('events')
          ? {events: [{type: 'infer', status: 'ok', frame_id: 'f1'}]} : {},
        blob: async () => new Blob(['frame'])};
    },
  });
  await new Promise(setImmediate);
  assert.equal(requests.length, 3);
  assert.ok(requests.some(r => r.url === '/monitor/frame/f1'));
  for (const request of requests) assert.equal(request.options.headers['X-App-Token'], 'secret');
  assert.equal(node('frame-img').src, 'blob:preview');
});

function harness({touchDevice = false} = {}) {
  const timers = [];
  const nodes = new Map();
  const storage = new Map();
  const canvases = [];
  let activeElement = null;
  let stops = 0, microphoneRequests = 0, intervals = 0;
  const node = id => {
    if (!nodes.has(id)) {
      const classes = new Set(['help-dialog','contact-settings','settings'].includes(id) ? ['hidden'] : []);
      const inputs = ['contact-name','contact-phone','token-input'];
      const buttons = ['open-camera','talk-btn','contact-help','open-contact-settings','save-contact','clear-contact',
        'close-contact','help-voice','cancel-help','resume-help','precise-btn','stop-btn'];
      const tagName = inputs.includes(id) ? 'INPUT' : buttons.includes(id) ? 'BUTTON' : id === 'confirm-help' ? 'A' : 'DIV';
      const element = {id, tagName, value: '', dataset: {}, textContent: '', clientWidth: 340, hidden: false, disabled: false,
        listeners: new Map(), addEventListener(name, callback) {
          const rows = this.listeners.get(name) || []; rows.push(callback); this.listeners.set(name, rows);
        }, classList: {add(name) {classes.add(name);}, remove(name) {classes.delete(name);}, contains(name) {return classes.has(name);}},
        closest(selector) {
          if (selector === '.hidden') return classes.has('hidden') ? this : null;
          if (selector.includes('[role="dialog"]') && this.role === 'dialog') return this;
          if (selector.includes('button') && this.tagName === 'BUTTON') return this;
          if (selector.includes('a') && this.tagName === 'A') return this;
          if (selector.includes('input') && this.tagName === 'INPUT') return this;
          return null;
        },
        querySelectorAll() {return this.focusables || [];},
        contains(target) {return target === this || (this.focusables || []).includes(target);},
        replaceChildren() {}, appendChild() {}, removeAttribute() {}, focus() {activeElement = this;}};
      nodes.set(id, element);
    }
    return nodes.get(id);
  };
  class Recognition {
    start() {}
    stop() {stops++; if (this.onend) this.onend();}
  }
  const context = {
    FormData: class {
      constructor() {this.fields = new Map();}
      append(name, value) {this.fields.set(name, value);}
      get(name) {return this.fields.get(name);}
    },
    fetch: async () => ({ok: false, json: async () => ({})}),
    document: {getElementById: node, addEventListener() {}, body: node('body'),
      get activeElement() {return activeElement || node('body');},
      get documentElement() {return node('documentElement');},
      createElement: tag => {const canvas = {getContext: () => ({drawImage() {}}), toBlob: fn => fn({})};
        if (tag === 'canvas') canvases.push(canvas); return canvas;}},
    window: {...(touchDevice ? {ontouchstart:null} : {}), addEventListener() {}, SpeechRecognition: Recognition},
    localStorage: {getItem: k => storage.get(k), setItem: (k,v) => storage.set(k,v), removeItem: k => storage.delete(k)},
    navigator: {maxTouchPoints:touchDevice ? 1 : 0, mediaDevices: {getUserMedia: async () => {microphoneRequests++; throw new Error('disabled');}}},
    location: {origin: 'http://localhost', search: ''}, URL, Blob,
    setTimeout: (fn, delay) => {timers.push({fn,delay}); return timers.length;},
    clearTimeout() {}, setInterval: () => ++intervals, clearInterval() {},
  };
  let source = fs.readFileSync(path.join(__dirname, '../../static/glasses/app.js'), 'utf8');
  // Disable only automatic page startup; exercise the original closure functions.
  source = source.replace(/  readStoredNotes\(\);\r?\n  setMode\("idle"\);[\s\S]*?if \(assignedTask\(\)\) \{[\s\S]*?\r?\n  \}/, '');
  source = source.replace(/\}\)\(\);\s*$/, 'globalThis.api = {help, requestHelp, closeHelp, closeContactSettings, confirmHelp, handleHelpCommand, state, startBrowserSpeech, endTalk, finishTalk, transcribeRecording, reportSpeechFailure, cancelTask, captureAndInfer, grabFrame, speak, startLiveTimer, stopLiveTimer, handlePayload, enterVisionMode, exitToIdle, runPreciseConfirm, handleGestureSwipe, beginTalk, setMode, onKeyDown, showContactSettings};})();');
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../static/glasses/assist.js"), "utf8"), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../static/glasses/shared/voice-guide.js"), "utf8"), context);
  context.AbortController = AbortController;
  vm.runInNewContext(source, context);
  return {...context.api, timers, canvases, node, activeElement: () => context.document.activeElement, setFetch: fn => {context.fetch = fn;}, stops: () => stops,
    microphoneRequests: () => microphoneRequests, intervals: () => intervals,
    setGetUserMedia: fn => {context.navigator.mediaDevices.getUserMedia = fn;},
    setAudioContext: ctor => {context.AudioContext = ctor;},
    setOfflineAudioContext: ctor => {context.OfflineAudioContext = ctor;},
    readyMedia: () => {
      context.MediaStream = class {constructor(tracks) {this.tracks=tracks;}};
      context.MediaRecorder = class {static isTypeSupported() {return false;}
        constructor() {this.state='inactive';this.mimeType='audio/webm';}
        start() {this.state='recording';} stop() {this.state='inactive';if(this.onstop)this.onstop();}};
      context.api.state.stream = {getVideoTracks:()=>[{readyState:'live'}],getAudioTracks:()=>[{readyState:'live'}]};
    },
    deviceSpeech: fn => {
      context.SpeechSynthesisUtterance = class {constructor(text) {this.text=text;}};
      context.window.speechSynthesis = {cancel() {}, getVoices:()=>[{lang:'zh-CN'}],speak:fn};
    }};
}

test('glasses controls include an accessible heading and explicit actions while keeping pinch zoom available', () => {
  const html = fs.readFileSync(path.join(__dirname, '../../static/glasses/index.html'), 'utf8');
  const css = fs.readFileSync(path.join(__dirname, '../../static/glasses/style.css'), 'utf8');
  assert.match(html, /<h1 class="site-brand">/);
  assert.match(html, /<video[^>]*aria-hidden="true"/);
  assert.match(html, /id="precise-btn"[^>]*>再看一眼/);
  assert.match(html, /id="stop-btn"[^>]*>关闭识别/);
  assert.match(css, /\.phone-screen \.gesture-hint\s*\{[^}]*font-size:\s*16px/s);
  assert.match(css, /\.phone-screen\s*\{[^}]*touch-action:\s*manipulation/s);
  assert.doesNotMatch(css, /\.camera-wrap \.gesture-surface\s*\{[^}]*touch-action:\s*none/s);
});

test('keyboard controls leave native buttons and text entry alone', () => {
  const h = harness();
  let prevented = 0;
  h.onKeyDown({repeat: false, code: 'Space', target: h.node('contact-name'), preventDefault() {prevented++;}});
  h.onKeyDown({repeat: false, code: 'Space', target: h.node('talk-btn'), preventDefault() {prevented++;}});
  h.onKeyDown({repeat: false, code: 'Enter', target: h.node('open-camera'), preventDefault() {prevented++;}});
  assert.equal(prevented, 0);
  assert.equal(h.microphoneRequests(), 0);
});

test('native voice guide receives Escape before settings underneath it', () => {
  const h = harness();
  h.state.running = true;
  h.setMode('vision');
  const settings = h.node('settings');
  settings.classList.remove('hidden');
  const guide = h.node('voice-guide');
  guide.open = true;
  guide.close = () => {guide.open = false;};
  h.onKeyDown({code: 'Escape', target: guide, preventDefault() {}});
  assert.equal(guide.open, false);
  assert.equal(settings.classList.contains('hidden'), false);
  assert.equal(h.state.running, true);
});

test('precision and stop buttons follow the current recognition state', () => {
  const h = harness();
  const precise = h.node('precise-btn');
  const stop = h.node('stop-btn');
  h.state.running = true;
  h.setMode('vision');
  assert.equal(precise.hidden, false);
  assert.equal(precise.disabled, false);
  assert.equal(stop.hidden, false);
  assert.equal(stop.disabled, false);
  h.setMode('voice');
  assert.equal(precise.disabled, true);
  assert.equal(stop.disabled, false);
  h.setMode('idle');
  assert.equal(precise.hidden, true);
  assert.equal(stop.hidden, true);
  assert.equal(stop.disabled, true);
});

test('contact settings trap Tab, close on Escape, and return focus to the opener', () => {
  const h = harness();
  const opener = h.node('open-contact-settings');
  const dialog = h.node('contact-settings');
  const focusable = ['contact-name','contact-phone','save-contact','clear-contact','close-contact'].map(h.node);
  dialog.focusables = focusable;
  opener.focus();
  h.showContactSettings();
  assert.equal(h.activeElement(), focusable[0]);

  let prevented = 0;
  h.node('open-camera').focus();
  h.onKeyDown({repeat: false, code: 'Tab', shiftKey: false, target: h.node('open-camera'), preventDefault() {prevented++;}});
  assert.equal(h.activeElement(), focusable[0]);
  focusable.at(-1).focus();
  h.onKeyDown({repeat: false, code: 'Tab', shiftKey: false, target: focusable.at(-1), preventDefault() {prevented++;}});
  assert.equal(h.activeElement(), focusable[0]);
  h.onKeyDown({repeat: false, code: 'Tab', shiftKey: true, target: focusable[0], preventDefault() {prevented++;}});
  assert.equal(h.activeElement(), focusable.at(-1));
  assert.equal(prevented, 3);

  h.onKeyDown({repeat: false, code: 'Escape', target: focusable.at(-1), preventDefault() {prevented++;}});
  assert.equal(dialog.classList.contains('hidden'), true);
  assert.equal(h.activeElement(), opener);
});

test('a cancelled recording decode error cannot stop a newer recording', async () => {
  const h = harness();
  let failDecode;
  h.setAudioContext(class {
    decodeAudioData() { return new Promise((resolve, reject) => {failDecode = reject;}); }
    close() {}
  });
  h.state.running = true;
  h.state.recording = true;
  h.state.voiceTurn = 1;
  h.state.mediaRecorder = {state: 'inactive', mimeType: 'audio/webm'};
  h.state.chunks = [new Blob([new Uint8Array(1000)])];
  const old = h.endTalk(false);
  await new Promise(setImmediate);
  assert.equal(typeof failDecode, 'function');
  h.state.voiceTurn = 2;
  h.state.mediaEpoch += 1;
  h.state.recording = true;
  h.state.ending = false;
  h.setMode('voice');
  failDecode(new Error('old recording cannot be decoded'));
  await old;
  assert.equal(h.state.recording, true);
  assert.equal(h.state.mode, 'voice');
});

test('closing while camera permission is pending stops the late stream', async () => {
  const h = harness();
  let resolveCamera;
  h.setGetUserMedia(() => new Promise(resolve => {resolveCamera = resolve;}));
  const starting = h.enterVisionMode({announce: false});
  await h.exitToIdle({announce: false});
  let stopped = 0;
  resolveCamera({getTracks: () => [{stop() {stopped++;}}]});
  await starting;
  assert.equal(stopped, 1);
  assert.equal(h.state.mode, 'idle');
  assert.equal(h.state.running, false);
  assert.equal(h.state.stream, null);
  assert.equal(h.intervals(), 0);
});

test('closing while microphone permission is pending stops all late tracks', async () => {
  const h = harness();
  let resolveMic;
  let stopped = 0;
  h.state.stream = {
    getVideoTracks: () => [{readyState: 'live'}],
    getAudioTracks: () => [],
    getTracks: () => [{stop() {stopped++;}}],
  };
  h.state.running = true;
  h.setGetUserMedia(() => new Promise(resolve => {resolveMic = resolve;}));
  const starting = h.enterVisionMode({announce: false});
  await new Promise(setImmediate);
  await h.exitToIdle({announce: false});
  resolveMic({getTracks: () => [{stop() {stopped++;}}]});
  await starting;
  assert.equal(stopped, 2);
  assert.equal(h.state.mode, 'idle');
  assert.equal(h.state.running, false);
  assert.equal(h.state.stream, null);
  assert.equal(h.intervals(), 0);
});

test('restarting browser recognition preserves the earlier words', () => {
  const h = harness();
  h.state.recording = true;
  h.startBrowserSpeech();
  const rec = h.state.browserRec;
  rec.onresult({results: [[{transcript: '帮我找'}]]});
  rec.onend();
  h.timers.find(t => t.delay === 200).fn();
  rec.onresult({results: [[{transcript: '无糖可乐'}]]});
  assert.equal(rec._text, '帮我找无糖可乐');
});

function prepareRecordedSpeech(h, decode = async () => ({duration: 0.1})) {
  h.setAudioContext(class {decodeAudioData() {return decode();} close() {}});
  h.setOfflineAudioContext(class {
    createBufferSource() {return {connect() {}, start() {}};}
    async startRendering() {return {getChannelData: () => new Float32Array(1600).fill(0.1)};}
  });
  h.state.running = true;
  h.state.recording = true;
  h.state.voiceTurn = 1;
  h.state.mediaRecorder = {state: 'inactive', mimeType: 'audio/webm'};
  h.state.chunks = [new Blob([new Uint8Array(1000)])];
  h.node('preview').videoWidth = 640;
  h.node('preview').videoHeight = 480;
  h.startBrowserSpeech();
  return h.state.browserRec;
}

test('late browser words abort pending ASR and submit the search exactly once', async () => {
  const h = harness();
  const rec = prepareRecordedSpeech(h);
  const submitted = [];
  let signal;
  h.setFetch(async (url, options) => {
    if (url === '/asr') return new Promise((resolve, reject) => {
      signal = options.signal;
      signal.addEventListener('abort', () => reject(new Error('aborted')));
    });
    if (url === '/infer') submitted.push(options.body.get('spoken_text'));
    return {ok: true, json: async () => ({status: 'ok', state_current: false, speak: false})};
  });
  const pending = h.endTalk(false);
  await new Promise(setImmediate);
  assert.ok(signal);
  rec.onresult({results: [[{transcript: '帮我找一下我的手机'}]]});
  assert.equal(signal.aborted, true);
  await pending;
  assert.deepEqual(submitted, ['帮我找一下我的手机']);
  assert.notEqual(h.node('status').textContent, '语音服务不可用');
  assert.equal(h.state.lastSpeechFailure, '');
});

for (const cloudFails of [false, true]) {
  test(`cloud ${cloudFails ? 'failure' : 'success'} after browser delivery cannot overwrite the next recording`, async () => {
    const h = harness();
    const rec = prepareRecordedSpeech(h);
    let completeCloud;
    const submitted = [];
    h.setFetch(async (url, options) => {
      if (url === '/asr') return new Promise((resolve, reject) => {
        // An upstream response may already be in flight when cancellation arrives.
        completeCloud = () => cloudFails ? reject(new Error('timeout'))
          : resolve({ok: true, json: async () => ({text: '云端的旧文字'})});
      });
      if (url === '/infer') submitted.push(options.body.get('spoken_text'));
      return {ok: true, json: async () => ({status: 'ok', state_current: false, speak: false})};
    });
    const pending = h.endTalk(false);
    await new Promise(setImmediate);
    rec.onresult({results: [[{transcript: '帮我找咖啡'}]]});
    await pending;
    h.state.voiceTurn++;
    h.state.recording = true;
    h.startBrowserSpeech();
    h.setMode('voice');
    h.state.browserRec.onresult({results: [[{transcript: '再找钥匙'}]]});
    const heard = h.node('heard').textContent;
    rec.onresult({results: [[{transcript: '旧浏览器回调'}]]});
    completeCloud();
    await new Promise(setImmediate);
    assert.deepEqual(submitted, ['帮我找咖啡']);
    assert.equal(h.state.recording, true);
    assert.equal(h.state.mode, 'voice');
    assert.equal(h.node('heard').textContent, heard);
  });
}

test('late browser words during decoding submit without waiting for cloud ASR', async () => {
  const h = harness();
  let finishDecode;
  const rec = prepareRecordedSpeech(h, () => new Promise(resolve => {finishDecode = resolve;}));
  const requested = [];
  h.setFetch(async url => {
    requested.push(url);
    return {ok: true, json: async () => ({status: 'ok', state_current: false, speak: false})};
  });
  const pending = h.endTalk(false);
  await new Promise(setImmediate);
  assert.equal(typeof finishDecode, 'function');
  rec.onresult({results: [[{transcript: '帮我找咖啡'}]]});
  await pending;
  assert.deepEqual(requested, ['/infer']);
  finishDecode({duration: 0.1});
  await new Promise(setImmediate);
  assert.deepEqual(requested, ['/infer']);
});

test('cancelled ASR and late browser words cannot create a task after closing', async () => {
  const h = harness();
  const rec = prepareRecordedSpeech(h);
  let submitted = 0;
  h.setFetch(async (url, options) => {
    if (url === '/asr') return new Promise((resolve, reject) => {
      options.signal.addEventListener('abort', () => reject(new Error('aborted')));
    });
    if (url === '/infer') submitted++;
    return {ok: true, json: async () => ({})};
  });
  const pending = h.endTalk(false);
  await new Promise(setImmediate);
  await h.exitToIdle({announce: false});
  rec.onresult({results: [[{transcript: '帮我找咖啡'}]]});
  await pending;
  assert.equal(submitted, 0);
  assert.equal(h.state.mode, 'idle');
  assert.equal(h.state.recording, false);
});

for (const cloudFails of [false, true]) {
  test(`cloud ASR ${cloudFails ? 'reports an error' : 'submits the task'} when browser recognition has no words`, async () => {
    const h = harness();
    prepareRecordedSpeech(h);
    const submitted = [];
    h.setFetch(async (url, options) => {
      if (url === '/asr') return cloudFails
        ? {ok: false, status: 503, json: async () => ({detail: {code: 'asr_timeout', message: 'timeout'}})}
        : {ok: true, json: async () => ({text: '帮我找手机'})};
      if (url === '/infer') submitted.push(options.body.get('spoken_text'));
      return {ok: true, json: async () => ({status: 'ok', state_current: false, speak: false})};
    });
    await h.endTalk(false);
    assert.deepEqual(submitted, cloudFails ? [] : ['帮我找手机']);
    assert.equal(h.state.recording, false);
    assert.equal(h.state.ending, false);
    assert.equal(h.state.lastSpeechFailure, cloudFails ? 'asr_timeout' : '');
  });
}

test('provider authentication failure is not reported as unrecognized speech', async () => {
  const h = harness();
  h.setFetch(async () => ({ok: false, status: 503, json: async () => ({detail: {
    code: 'asr_auth_failed', message: '语音识别服务鉴权失败。'}})}));
  await assert.rejects(h.transcribeRecording(new Blob(['audio'])), error =>
    error.code === 'asr_auth_failed' && !error.message.includes('没听清'));
  h.state.recording = true;
  await h.reportSpeechFailure('asr_auth_failed', '语音识别服务鉴权失败。');
  assert.equal(h.node('status').textContent, '语音服务不可用');
  assert.equal(h.state.recording, false);
});

test('an older model response cannot end a newer recording', async () => {
  const h = harness();
  let release;
  h.state.running = true;
  h.state.recording = true;
  h.state.voiceTurn = 1;
  h.node('preview').videoWidth = 640;
  h.node('preview').videoHeight = 480;
  h.setFetch(async url => url === '/infer'
    ? new Promise(resolve => {release = () => resolve({ok: true, json: async () => ({
        status: 'ok', result: {speech: '旧回答'}, task: {}})});})
    : {ok: false});
  const first = h.finishTalk('第一句');
  await new Promise(setImmediate);
  assert.equal(h.state.recording, false);
  h.state.voiceTurn = 2;
  h.state.recording = true;
  h.setMode('voice');
  release();
  await first;
  assert.equal(h.state.recording, true);
  assert.equal(h.state.mode, 'voice');
  assert.notEqual(h.node('speech').textContent, '旧回答');
});

test('a third sentence waits for a free lane instead of being silently dropped', async () => {
  const h = harness();
  const releases = [];
  h.state.running = true;
  h.node('preview').videoWidth = 640;
  h.node('preview').videoHeight = 480;
  h.setFetch(async url => url === '/infer'
    ? new Promise(resolve => releases.push(() => resolve({ok: true, json: async () => ({
        status: 'ok', state_current: false, speak: false})})))
    : {ok: false});
  const first = h.captureAndInfer('precise', '第一句');
  const second = h.captureAndInfer('precise', '第二句');
  await new Promise(setImmediate);
  await h.captureAndInfer('precise', '第三句');
  assert.equal(releases.length, 2);
  assert.equal(h.state.pendingSpeech.length, 1);
  releases[0]();
  await first;
  await new Promise(setImmediate);
  assert.equal(releases.length, 3);
  assert.equal(h.state.pendingSpeech.length, 0);
  releases[1]();
  releases[2]();
  await second;
  await new Promise(setImmediate);
});

test('silent cancellation stops speech recognition and keeps the microphone closed', async () => {
  const h = harness();
  h.state.recording = true;
  h.state.running = false;
  h.startBrowserSpeech();
  await h.endTalk(true);
  assert.equal(h.stops(), 1);
  assert.equal(h.state.recording, false);
  assert.equal(h.microphoneRequests(), 0);
  assert.equal(h.intervals(), 0);
});


test('a response delivered after local cancellation cannot restore the old task', async () => {
  const h = harness();
  let finishInference;
  h.setFetch(async url => {
    if (url === '/infer') return new Promise(resolve => {finishInference = payload => resolve({ok: true, json: async () => payload});});
    if (url === '/task/cancel') return {ok: true, json: async () => ({speech: '好，这个不找了。'})};
    return {ok: false};
  });
  h.state.running = true;
  h.state.mainTask = '帮我找可乐';
  h.node('preview').videoWidth = 640;
  h.node('preview').videoHeight = 480;
  const pending = h.captureAndInfer('precise', '帮我找可乐');
  await new Promise(setImmediate);
  assert.equal(typeof finishInference, 'function');
  await h.cancelTask();
  finishInference({status: 'ok', state_current: true, speak: true,
    result: {speech: '旧结果'}, task: {main_task: '帮我找可乐'}});
  await pending;
  assert.equal(h.state.mainTask, '');
  assert.equal(h.node('speech').textContent, '好，这个不找了。');
});

test('server-marked stale responses do not change the current goal', () => {
  const h = harness();
  h.state.mainTask = '帮我找入口';
  h.node('speech').textContent = '入口的新结果';
  h.handlePayload({status: 'ok', state_current: false, speak: false,
    result: {speech: '旧结果'}, task: {main_task: '帮我找可乐'}}, 'precise');
  assert.equal(h.state.mainTask, '帮我找入口');
  assert.equal(h.node('speech').textContent, '入口的新结果');
});

test('beginTalk resets holding when microphone acquisition fails', async () => {
  const h = harness();
  h.state.running = true;
  h.state.mode = 'vision';
  h.state.stream = {
    getVideoTracks: () => [{readyState: 'live', stop() {}}],
    getAudioTracks: () => [],
    addTrack() {},
  };
  await h.beginTalk({holdToRelease: true});
  assert.equal(h.state.holding, false);
  assert.equal(h.state.recording, false);
  assert.equal(h.state.mode, 'vision');
});

test('four-state gesture transitions follow idle <-> vision -> precise -> vision', async () => {
  const h = harness();
  let inferCount = 0;
  h.setFetch(async url => {
    if (url === '/infer') {
      inferCount++;
      return {ok: true, json: async () => ({status: 'ok', state_current: true, result: {speech: '正前方安全'}, task: {}})};
    }
    return {ok: false, json: async () => ({})};
  });
  h.navigator = undefined;
  const preview = h.node('preview');
  preview.videoWidth = 640;
  preview.videoHeight = 480;
  preview.play = async () => {};
  // Inject a fake camera stream via state before entering vision or mock getUserMedia
  h.state.running = false;
  h.state.mode = 'idle';
  // Test swipe up in vision triggers precise and returns to vision
  h.state.running = true;
  h.state.mode = 'vision';
  h.state.lastUpTransitionAt = 0;
  await h.handleGestureSwipe('up');
  assert.equal(inferCount, 1);
  assert.equal(h.state.mode, 'vision');
  // Test swipe down returns to idle
  await h.handleGestureSwipe('down');
  assert.equal(h.state.mode, 'idle');
  assert.equal(h.state.running, false);
});

function dispatchPointer(h, type, x, y, target = h.node('surface')) {
  const event = {pointerId: 1, pointerType: 'touch', isPrimary: true,
    clientX: x, clientY: y, target, cancelable: true, preventDefault() {}};
  for (const listener of h.node('phone-screen').listeners.get(type) || []) listener(event);
}

test('mouse taps reach the camera and talk buttons while a swipe still captures the pointer', () => {
  const h = harness();
  const screen = h.node('phone-screen');
  const captures = [];
  screen.setPointerCapture = id => captures.push(id);
  const dispatch = (type, target, x) => {
    const event = {button: 0, pointerId: 1, pointerType: 'mouse', isPrimary: true, target,
      clientX: x, clientY: 200, cancelable: true, preventDefault() {}};
    for (const listener of screen.listeners.get(type)) listener(event);
  };
  for (const id of ['open-camera', 'talk-btn']) {
    dispatch('pointerdown', h.node(id), 100);
    dispatch('pointermove', h.node(id), 103);
    dispatch('pointerup', h.node(id), 103);
  }
  assert.deepEqual(captures, []);
  h.state.mode = 'vision';
  const talk = h.node('talk-btn');
  dispatch('pointerdown', talk, 100);
  dispatch('pointermove', talk, 119);
  dispatch('pointerup', talk, 119);
  assert.deepEqual(captures, [1]);
});

function dispatchTouch(h,type,x,y,target=h.node('surface')) {
  const point={identifier:7,clientX:x,clientY:y};
  const event={target,changedTouches:[point],touches:type==='touchend'?[]:[point],cancelable:true,preventDefault(){}};
  for(const listener of h.node('phone-screen').listeners.get(type)||[]) listener(event);
}

test('touch-only short swipes work and compatibility pointers do not double trigger',async()=>{
  const h=harness({touchDevice:true});
  let cancels=0;
  h.state.running=true;h.state.mode='vision';h.state.mainTask='找杯子';
  h.setFetch(async url=>url==='/task/cancel'?(cancels++,{ok:true,json:async()=>({})}):{ok:false});
  dispatchPointer(h,'pointerdown',100,200);
  dispatchPointer(h,'pointermove',116,201);
  assert.equal(cancels,0);
  dispatchTouch(h,'touchstart',100,200);
  dispatchTouch(h,'touchmove',116,201);
  dispatchTouch(h,'touchend',116,201);
  await new Promise(setImmediate);
  assert.equal(cancels,1);
  assert.equal(h.state.mainTask,'');
});

test('quick left flick across the talk button keeps recording after release',async()=>{
  const h=harness({touchDevice:true});h.readyMedia();
  h.state.running=true;h.state.mode='precise';
  const button=h.node('talk-btn');
  dispatchTouch(h,'touchstart',100,200,button);
  dispatchTouch(h,'touchmove',84,201,button);
  dispatchTouch(h,'touchend',84,201,button);
  await new Promise(setImmediate);
  assert.equal(h.state.recording,true);
  assert.equal(h.state.holdToRelease,false);
  assert.equal(h.state.voiceTurn,1);
  let stopped=false;
  const click={target:button,detail:1,preventDefault(){},stopPropagation(){stopped=true;}};
  for(const listener of h.node('phone-screen').listeners.get('click'))listener(click);
  if(!stopped)for(const listener of button.listeners.get('click'))listener(click);
  assert.equal(stopped,true);
  assert.equal(h.state.recording,true);
  await h.endTalk(true);
});

test('portrait live frames are reduced by long edge without stretching',async()=>{
  const h=harness();h.node('preview').videoWidth=720;h.node('preview').videoHeight=1280;
  await h.grabFrame(.6,'live');await h.grabFrame(.86,'precise');
  assert.deepEqual(h.canvases.filter(c=>c.width>12).map(c=>[c.width,c.height]),[[360,640],[720,1280]]);
});

test('device Chinese speech starts without waiting for cloud TTS',async()=>{
  const h=harness();let requests=0;const spoken=[];
  h.setFetch(async()=>{requests++;return{ok:false};});h.deviceSpeech(u=>spoken.push(u.text));
  await h.speak('眼前有椅子。');
  assert.equal(requests,0);assert.deepEqual(spoken,['眼前有椅子。']);
});

test('stopping during a live request cannot resurrect the polling loop',async()=>{
  const h=harness();h.state.running=true;h.state.mode='vision';
  h.node('preview').videoWidth=640;h.node('preview').videoHeight=480;
  let release;
  h.setFetch(async()=>new Promise(resolve=>{release=()=>resolve({ok:true,json:async()=>({status:'ok',state_current:false})});}));
  h.startLiveTimer(false);
  const tick=h.timers.find(t=>t.delay===0);const pending=tick.fn();
  await new Promise(setImmediate);h.stopLiveTimer();const before=h.timers.length;
  release();await pending;
  assert.equal(h.timers.length,before);
});

test('a short phone swipe triggers once before release while jitter stays a tap', async () => {
  const h = harness();
  let inferences = 0;
  h.state.running = true;
  h.state.mode = 'vision';
  h.node('preview').videoWidth = 640;
  h.node('preview').videoHeight = 480;
  h.setFetch(async () => {inferences++; return {ok: true, json: async () => ({status: 'ok', state_current: false})};});
  dispatchPointer(h, 'pointerdown', 100, 200);
  dispatchPointer(h, 'pointermove', 103, 174);
  await new Promise(setImmediate);
  assert.equal(inferences, 1);
  dispatchPointer(h, 'pointerup', 103, 174);
  await new Promise(setImmediate);
  assert.equal(inferences, 1);
  dispatchPointer(h, 'pointerdown', 100, 200);
  dispatchPointer(h, 'pointermove', 104, 192);
  dispatchPointer(h, 'pointerup', 104, 192);
  assert.equal(inferences, 1);
});

test('right swipe cancels the search and controls do not trigger screen gestures', async () => {
  const h = harness();
  let cancels = 0;
  h.state.running = true;
  h.state.mode = 'vision';
  h.state.mainTask = '找可乐';
  h.setFetch(async url => {
    if (url === '/task/cancel') {cancels++; return {ok: true, json: async () => ({})};}
    return {ok: false};
  });
  dispatchPointer(h, 'pointerdown', 100, 200);
  dispatchPointer(h, 'pointermove', 128, 202);
  dispatchPointer(h, 'pointerup', 128, 202);
  await new Promise(setImmediate);
  assert.equal(cancels, 1);
  assert.equal(h.state.mainTask, '');
  const control = {closest: () => ({})};
  dispatchPointer(h, 'pointerdown', 100, 200, control);
  dispatchPointer(h, 'pointermove', 160, 200, control);
  dispatchPointer(h, 'pointerup', 160, 200, control);
  assert.equal(cancels, 1);
});


test('located retains goal until user confirms and retry clears completion', () => {
  const h = harness();
  const payload = (stage, decision, mainTask, speech) => ({status:'ok', speak:false,
    task:{stage, decision, completed:stage==='completed', found:stage!=='searching', main_task:mainTask},
    result:{speech, main_task:mainTask, confidence:'high', risk_level:'low'}});
  h.handlePayload(payload('located','located','找我的咖啡','我看到你的咖啡了。你找到了吗？'),'precise');
  assert.equal(h.state.mainTask, '找我的咖啡');
  assert.equal(h.state.finishedLabel, '');
  h.handlePayload(payload('completed','done','','好，这次寻找结束。'),'precise');
  assert.equal(h.state.mainTask, '');
  assert.ok(h.state.finishedLabel);
  h.handlePayload(payload('searching','refine','找我的咖啡','我继续帮你找。'),'precise');
  assert.equal(h.state.mainTask, '找我的咖啡');
  assert.equal(h.state.finishedLabel, '');
});

test('candidate and pending confirmation render consistently through missing frames and cancel', () => {
  const h=harness();
  h.handlePayload({status:'ok',speak:false,result:{speech:'看到冰饮'},
    task:{stage:'candidate',main_task:'找咖啡'}},'precise');
  assert.match(h.node('memory-now').textContent,/待你确认/);
  h.handlePayload({status:'ok',speak:false,result:{speech:'还没看到'},
    task:{stage:'searching',awaiting_confirmation:true,main_task:'找咖啡'}},'precise');
  assert.match(h.node('memory-now').textContent,/待你确认/);
  h.handlePayload({status:'ok',speak:false,result:{speech:'不找了'},task:{decision:'cancel'}},'precise');
  assert.equal(h.state.searchPending,false);
  assert.equal(h.state.mainTask,'');
});

test('completed search displays its real goal and retry removes completion label', () => {
  const h=harness();
  h.handlePayload({status:'ok',speak:false,result:{speech:'找到了'},
    task:{stage:'completed',completed:true,decision:'done',target:'咖啡'}},'precise');
  assert.match(h.node('memory-now').textContent,/已经找到：咖啡/);
  assert.doesNotMatch(h.node('memory-now').textContent,/正在找：已经找到/);
  h.handlePayload({status:'ok',speak:false,result:{speech:'继续找'},
    task:{stage:'searching',decision:'refine',main_task:'找咖啡'}},'precise');
  assert.equal(h.state.finishedLabel,'');
  assert.equal(h.state.searchPending,false);
  assert.match(h.node('memory-now').textContent,/正在找/);
});


test('SOS works with camera off, never trusts model output as consent, and requires explicit confirmation', () => {
  const h=harness(); h.deviceSpeech(()=>{});
  h.help.save('家人','13800138000');
  h.state.running=false;
  let prevented=false;const link={href:'#'};
  h.confirmHelp({currentTarget:link,preventDefault(){prevented=true;}});
  assert.equal(prevented,true);assert.equal(link.href,'#');
  h.requestHelp();
  assert.equal(h.state.helpOpen,true);
  h.handlePayload({status:'ok',result:{speech:'确认拨打',risk_level:'high'}},'precise');
  assert.equal(h.state.helpOpen,true);assert.equal(link.href,'#');
  h.confirmHelp({currentTarget:link,preventDefault(){throw new Error('valid consent');}});
  assert.equal(link.href,'tel:13800138000');
  assert.equal(h.state.helpPaused,true);
});

test('new danger interrupts a held live response and is not prefixed with search chatter', () => {
  const h=harness();const spoken=[];h.deviceSpeech(u=>spoken.push(u.text));
  h.state.holdLiveSpeech=Date.now()+4000;
  h.handlePayload({status:'ok',speak:true,result:{speech:'注意，先停下。前方有台阶。',risk_level:'high',obstacles:['台阶'],direction:'正前方'},
    task:{decision:'refine',main_task:'找咖啡'}},'live');
  assert.equal(spoken.length,1);assert.match(spoken[0],/^注意/);
  h.handlePayload({status:'ok',speak:true,result:{speech:'注意，先停下。前方有台阶。',risk_level:'high',obstacles:['台阶'],direction:'正前方'},task:{}},'precise');
  assert.equal(spoken.length,1);
});

test('monitor pauses polling after 401 and resumes when save-token is clicked', async () => {
  const nodes = new Map();
  let saveClick;
  let intervalFn;
  let pollingRequests = 0;
  let valid = false;
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, {value: '', classList: {toggle() {}},
      addEventListener(type, fn) { if (id === 'save-token' && type === 'click') saveClick = fn; },
      querySelectorAll: () => []});
    return nodes.get(id);
  };
  const html = fs.readFileSync(path.join(__dirname, '../../static/monitor/index.html'), 'utf8');
  vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], {
    document: {getElementById: node},
    localStorage: {getItem: () => '', setItem() {}},
    URL: {createObjectURL: () => 'blob:preview', revokeObjectURL() {}},
    setInterval(fn) { intervalFn = fn; },
    fetch: async (url) => {
      pollingRequests++;
      if (!valid) return {ok: false, status: 401, json: async () => ({detail: 'unauthorized'})};
      return {ok: true, status: 200, json: async () => url.includes('events') ? {events: []} : {}};
    },
  });
  await new Promise(setImmediate);
  assert.equal(pollingRequests, 2);
  assert.match(node('auth-status').textContent, /密码/);
  intervalFn();
  await new Promise(setImmediate);
  assert.equal(pollingRequests, 2);
  valid = true;
  node('monitor-token').value = 'ok-secret';
  saveClick();
  await new Promise(setImmediate);
  assert.equal(pollingRequests, 4);
  assert.equal(node('auth-status').textContent, '');
});

test('voice-guide scales watchdog timeout beyond 3000ms for longer lighting cues', () => {
  const timers = [];
  const ctx = {
    window: {addEventListener() {}, speechSynthesis: {cancel() {}, speak() {}}},
    document: {hidden: false},
    SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
    setTimeout(fn, delay) { timers.push({fn, delay}); return timers.length; },
    clearTimeout() {},
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../static/glasses/shared/voice-guide.js'), 'utf8'), ctx);
  const guide = ctx.VoiceGuide.create(() => true);
  guide.say(ctx.VoiceGuide.words.dark);
  assert.ok(timers[0].delay > 6000, `expected timeout > 6000ms, got ${timers[0].delay}`);
});

test('SOS from idle restores idle mode, clears stream tracks, and exitToIdle clears stale meta', async () => {
  const h = harness();
  h.readyMedia();
  h.state.stream.getTracks = () => [];
  h.state.running = true;
  h.node('meta').textContent = '未确定 · 无法判断';
  await h.exitToIdle({announce: false});
  assert.equal(h.node('meta').textContent, '');

  h.help.save('家人', '13800138000');
  let stoppedTracks = 0;
  h.setGetUserMedia(async () => ({
    getAudioTracks: () => [{readyState: 'live', stop() { stoppedTracks++; }}],
    getVideoTracks: () => [],
    getTracks: () => [{stop() { stoppedTracks++; }}],
  }));
  h.requestHelp();
  await h.beginTalk({holdToRelease: false});
  assert.equal(h.state.mode, 'voice');
  h.closeHelp();
  assert.equal(h.state.mode, 'idle');
  assert.equal(h.state.stream, null);
  assert.ok(stoppedTracks >= 1);
});

test('phone page extracts message from structured ASR error object', async () => {
  const nodes = new Map();
  let clickHandler;
  const node = id => {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', textContent: '', hidden: false, disabled: false,
      classList: {add() {}, remove() {}, toggle() {}},
      addEventListener(type, fn) { if (id === 'talk' && type === 'click') clickHandler = fn; },
    });
    return nodes.get(id);
  };
  let rec;
  class MockMediaRecorder {
    static isTypeSupported() { return true; }
    constructor() { this.mimeType = 'audio/webm'; rec = this; }
    start() {}
    stop() { this.onstop(); }
  }
  const phoneSrc = fs.readFileSync(path.join(__dirname, '../../static/phone/app.js'), 'utf8');
  vm.runInNewContext(phoneSrc, {
    document: {getElementById: node},
    location: {origin: 'https://example.test'},
    localStorage: {getItem: () => '', setItem() {}},
    navigator: {mediaDevices: {getUserMedia: async () => ({getTracks: () => [{stop() {}}]})}},
    window: {MediaRecorder: MockMediaRecorder, speechSynthesis: null},
    MediaRecorder: MockMediaRecorder,
    AudioContext: class { decodeAudioData() { throw new Error('skip'); } close() {} },
    Blob: class {},
    FormData: class { append() {} },
    URL: {createObjectURL: () => '', revokeObjectURL() {}},
    setTimeout: (fn) => { fn(); return 1; },
    fetch: async (url) => url.endsWith('/asr')
      ? {ok: false, status: 503, json: async () => ({detail: {code: 'asr_unavailable', message: '语音识别服务暂时不可用'}})}
      : {ok: false, status: 500, json: async () => ({})},
  });
  clickHandler();
  await new Promise(setImmediate);
  clickHandler();
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(node('subtitle').textContent, '语音识别服务暂时不可用');
  assert.notEqual(node('subtitle').textContent, '[object Object]');
});
