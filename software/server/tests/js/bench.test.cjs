const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

async function page() {
  const elements = new Map();
  const requests = [];
  const spoken = [];
  const infer = [];
  let clock = 10000;
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      value: '', textContent: '', hidden: true, videoWidth: 640, videoHeight: 480,
      handlers: {}, classList: {add() {}, remove() {}},
      addEventListener(name, fn) {this.handlers[name] = fn;},
      getAttribute() {return null;}, setAttribute() {},
    });
    return elements.get(id);
  };
  const storage = new Map([['benchToken', 'secret']]);
  const context = {
    document: {getElementById: element, createElement: () => ({
      getContext: () => ({drawImage() {}}), toBlob: fn => fn({}),
    })},
    navigator: {}, Date: {now: () => clock},
    localStorage: {getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v)},
    FormData: class extends Map {append(k, v) {this.set(k, v);}},
    URL: {createObjectURL: () => 'blob:test', revokeObjectURL() {}},
    window: {speechSynthesis: {cancel() {}, speak: u => spoken.push(u.text)}},
    SpeechSynthesisUtterance: class {constructor(text) {this.text = text;}},
    setInterval() {},
    fetch: async (url, opts = {}) => {
      requests.push({url, ...opts});
      if (url === '/infer') return new Promise(resolve => infer.push(payload => resolve({
        ok: true, json: async () => payload,
      })));
      const payload = url === '/status'
        ? {has_frame: true, frame_bytes: 20, frame_age_ms: 0,
          tof_mm: 300, tof_fresh: true, tof_age_ms: 1000, tof_band: '刚好半臂'}
        : {};
      return {ok: true, json: async () => payload, blob: async () => ({})};
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../static/bench/bench.js'), 'utf8'), context);
  const tick = () => new Promise(setImmediate);
  await tick();
  return {element, requests, spoken, infer, tick, advance: ms => {clock += ms;}};
}

const reply = (goal, speech, extra = {}) => ({
  result: {speech}, task: {main_task: goal}, speak: true, state_current: true, ...extra,
});

test('hardware reads, uploads and inference all carry the business token', async () => {
  const p = await page();
  const pending = p.element('use-hardware').handlers.click();
  await p.tick();
  p.infer.shift()(reply('可乐', '在左侧'));
  await pending;
  p.element('mm').value = '300';
  await p.element('tof-form').handlers.submit({preventDefault() {}});
  for (const request of p.requests) assert.equal(request.headers['X-App-Token'], 'secret', request.url);
});

test('a cached distance that expired during a network outage is omitted', async () => {
  const p = await page();
  p.advance(4000);
  const pending = p.element('send-line').handlers.click();
  await p.tick();
  const request = p.requests.find(r => r.url === '/infer');
  assert.equal(request.body.has('tof_mm'), false);
  p.infer.shift()(reply('可乐', '在左侧'));
  await pending;
});

test('a late result cannot replace the latest task or speech', async () => {
  const p = await page();
  const first = p.element('send-line').handlers.click();
  await p.tick();
  const second = p.element('send-line').handlers.click();
  await p.tick();
  p.infer[1](reply('入口', '新的入口结果'));
  await second;
  p.infer[0](reply('可乐', '旧结果', {state_current: false, speak: false}));
  await first;
  assert.equal(p.element('speech').textContent, '新的入口结果');
  assert.equal(p.element('finding').textContent, '正在找：入口');
  assert.deepEqual(p.spoken, ['新的入口结果']);
});
