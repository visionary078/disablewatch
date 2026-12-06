const {test} = require('node:test');
const assert = require('node:assert/strict');
const {phone, controller, tofAlert} = require('../../static/glasses/assist.js');
function setup() {
  const values = new Map(); let now = 0;
  const storage = {getItem:k=>values.get(k), setItem:(k,v)=>values.set(k,v), removeItem:k=>values.delete(k)};
  return {api:controller(storage,()=>now), tick:ms=>{now+=ms;}};
}
test('only a valid current contact and unexpired explicit consent can open dialing', () => {
  const {api,tick}=setup();
  assert.equal(api.confirm(),''); assert.equal(api.request(),null);
  api.save('家人','+86 138-0013-8000');
  assert.equal(api.confirm(),'');
  api.request(); assert.equal(api.confirm(),'tel:+8613800138000');
  assert.equal(api.confirm(),'');
  api.request();tick(30000);assert.equal(api.confirm(),'');
  api.request();api.cancel();assert.equal(api.confirm(),'');
  api.request();api.save('另一人','13900139000');assert.equal(api.confirm(),'');
  api.request();api.clear();assert.equal(api.confirm(),'');
});
test('danger never grants dialing consent, and negations are not confirmations', () => {
  const {api}=setup();api.save('家人','13800138000');
  assert.equal(api.warning({risk_level:'high',obstacles:['台阶']}),true);
  assert.equal(api.confirm(),'');
  for(const line of ['不要确认拨打','确认拨打吗','不是让你联系亲友','帮我找咖啡']) assert.equal(api.command(line),'');
  assert.equal(api.command('确认拨打'),'confirm');
  assert.equal(api.command('取消求助'),'cancel');
});
test('deduplicate same hazard for five seconds but warn immediately for a new hazard', () => {
  const {api,tick}=setup();const stairs={risk_level:'high',direction:'正前方',obstacles:['台阶']};
  assert.equal(api.warning(stairs),true);assert.equal(api.warning(stairs),false);
  assert.equal(api.warning({...stairs,obstacles:['车辆']}),true);
  tick(5000);assert.equal(api.warning(stairs),true);
});
test('phone cannot inject tel parameters or a different URL scheme', () => {
  for(const value of ['javascript:alert(1)','123456;ext=999','123456#','++8613800138000','', '12']) assert.equal(phone(value),'');
});
test('ToF alert only accepts fresh positive near readings, never assumes distance means safe', () => {
  assert.equal(tofAlert({mm:300,capturedAt:9500},10000).risk_level,'high');
  for(const reading of [{mm:0,capturedAt:10000},{mm:300,capturedAt:8000},
    {mm:300,capturedAt:11000},{mm:1000,capturedAt:10000},{mm:'NaN',capturedAt:10000}]) assert.equal(tofAlert(reading,10000),null);
});
