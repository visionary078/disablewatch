const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function openPage() {
  let page, infer = async () => ({});
  const spoken = [], requests = [];
  const modules = {
    api: {infer: async (...args) => {requests.push(args); return infer(...args);}},
    a11y: {buildResultAnnouncement: r => r.speech, shouldSpeak: () => true, vibrateForRisk() {}, showError() {}},
    tts: {speak: (...args) => spoken.push(args[1]), stop() {}},
    asr: {stopPluginRecognition() {}},
    depth: {estimateDistanceBand: async () => ''},
    config: {taskById: () => ({question: '看前方'}), getSessionId: () => 'mini-test',
      loadSettings: () => ({apiBaseUrl: 'http://localhost'}), saveHighlights() {}, hasSeenSafety: () => true,
      getUserId: () => 'test-user'},
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../pages/assist/assist.js'), 'utf8'), {
    require: name => modules[name.split('/').at(-1)],
    Page(definition) {page = {...definition, data: {...definition.data}, setData(patch) {Object.assign(this.data, patch);}};},
    getApp: () => ({globalData: {}}), wx: {vibrateShort() {}},
    setInterval: () => 1, clearInterval() {},
  });
  page.onLoad(); page.onShow();
  page.takePhoto = async () => '/frame.jpg';
  return {page, spoken, requests, setInfer(fn) {infer = fn;}};
}

test('camera initialization waits for explicit start', () => {
  const h = openPage();
  h.page.onCameraInit();
  assert.equal(h.page.data.liveOn, false);
  assert.equal(h.requests.length, 0);
});

test('stopping live recognition discards the pending response and its speech', async () => {
  const h = openPage();
  let finish;
  h.setInfer(() => new Promise(resolve => {finish = resolve;}));
  h.page.onCameraInit(); h.page.startLive();
  const pending = h.page._inference;
  await new Promise(setImmediate);
  h.page.stopLive();
  finish({status: 'ok', result: {speech: '旧画面', risk_level: 'low'}, task: {main_task: '旧任务'}});
  await pending;
  assert.equal(h.page.data.result, null);
  assert.equal(h.page.data.mainTaskText, '');
  assert.deepEqual(h.spoken, []);
});

test('expired and superseded responses cannot restore a task', () => {
  const h = openPage();
  for (const flags of [{expired: true}, {state_current: false}]) {
    h.page.handleInferPayload({...flags, status: 'ok', result: {speech: '旧画面'}, task: {main_task: '旧任务'}}, 'precise');
  }
  assert.equal(h.page.data.result, null);
  assert.equal(h.page.data.mainTaskText, '');
  assert.deepEqual(h.spoken, []);
});

test('high risk leads speech while server silence is respected', () => {
  const h = openPage();
  const payload = {status: 'ok', result: {speech: '先停下，有台阶。', risk_level: 'high'},
    task: {decision: 'refine', main_task: '找咖啡'}};
  h.page.handleInferPayload(payload, 'precise');
  assert.match(h.spoken[0], /^注意/);
  assert.doesNotMatch(h.spoken[0], /^继续帮你找/);
  h.page.handleInferPayload({...payload, speak: false}, 'precise');
  assert.equal(h.spoken.length, 1);
});
