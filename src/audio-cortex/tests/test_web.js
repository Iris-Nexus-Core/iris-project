// Node tests for the capture page modules. No browser, no network. Run: node --test tests/
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const W = path.join(__dirname, '..', 'web');
const { Resampler, Framer } = require(path.join(W, 'worklet.js'));
const CS = require(path.join(W, 'capture_source.js'));
global.IrisAudioCortex = Object.assign(global.IrisAudioCortex || {}, CS);
const { FrameUplink } = require(path.join(W, 'uplink.js'));

function sine(n, rate, f, amp = 0.5, off = 0) {
  const x = new Float32Array(n);
  for (let i = 0; i < n; i++) x[i] = amp * Math.sin(2 * Math.PI * f * (i + off) / rate);
  return x;
}
function rms(x) { let s = 0; for (const v of x) s += v * v; return Math.sqrt(s / x.length); }
function zeroCrossRate(x, rate) { let z = 0; for (let i = 1; i < x.length; i++) if ((x[i - 1] < 0) !== (x[i] < 0)) z++; return z / 2 / (x.length / rate); }

test('resampler 48k -> 16k keeps tone frequency and level, streaming in 128-sample blocks', () => {
  const r = new Resampler(48000, 16000);
  const x = sine(48000, 48000, 440);
  const out = [];
  for (let i = 0; i < x.length; i += 128) out.push(...r.push(x.subarray(i, i + 128)));
  const y = Float32Array.from(out);
  assert.ok(Math.abs(y.length - 16000) <= 2, 'length ' + y.length);
  assert.ok(Math.abs(zeroCrossRate(y, 16000) - 440) < 8);
  assert.ok(Math.abs(rms(y) - 0.5 / Math.SQRT2) < 0.03);
});
test('resampler handles 44.1k (non-integer ratio) without drift', () => {
  const r = new Resampler(44100, 16000);
  const x = sine(44100, 44100, 1000);
  const out = [];
  for (let i = 0; i < x.length; i += 128) out.push(...r.push(x.subarray(i, i + 128)));
  assert.ok(Math.abs(out.length - 16000) <= 2, 'length ' + out.length);
  assert.ok(Math.abs(zeroCrossRate(Float32Array.from(out), 16000) - 1000) < 20);
});
test('resampler passes 16k through', () => {
  const x = sine(500, 16000, 300);
  assert.strictEqual(new Resampler(16000, 16000).push(x), x);
});
test('framer makes 320-sample int16 frames, clips and scales', () => {
  const f = new Framer(320);
  assert.strictEqual(f.push(new Float32Array(319)).length, 0);
  const frames = f.push(Float32Array.from([1.5, -1.5, 0.5]));
  assert.strictEqual(frames.length, 1);
  assert.strictEqual(frames[0].length, 320);
  const g = new Framer(4);
  const [fr] = g.push(Float32Array.from([1.5, -1.5, 0.5, 0]));
  assert.deepStrictEqual(Array.from(fr), [32767, -32768, 16384, 0]);
  const many = new Framer(320).push(new Float32Array(1000));
  assert.strictEqual(many.length, 3);
});
test('packFrame layout: uint32 LE seq, float64 LE epoch ms, int16 LE samples', () => {
  const s = Int16Array.from([1, -2, 3]);
  const b = CS.packFrame({ seq: 70000, epochMs: 1795000000123.5, samples: s });
  const dv = new DataView(b);
  assert.strictEqual(b.byteLength, 12 + 6);
  assert.strictEqual(dv.getUint32(0, true), 70000);
  assert.strictEqual(dv.getFloat64(4, true), 1795000000123.5);
  assert.deepStrictEqual(Array.from(new Int16Array(b, 12, 3)), [1, -2, 3]);
});

// ---- fake WebSocket
class FakeWS {
  static all = [];
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; this.bufferedAmount = 0; FakeWS.all.push(this); }
  send(d) { this.sent.push(d); }
  close(code) { this.readyState = 3; if (this.onclose) this.onclose({ code: code || 1000 }); }
  open() { this.readyState = 1; this.onopen(); }
  recv(o) { this.onmessage({ data: JSON.stringify(o) }); }
}
const frame = (k) => ({ seq: k, epochMs: 1000 + k * 20, samples: new Int16Array(320) });
const mk = () => { FakeWS.all = []; return new FrameUplink({ url: 'wss://x/ws', ticket: 'T', WebSocketImpl: FakeWS, pack: CS.packFrame }); };

test('uplink sends auth first, ticket only in the first message, never in the URL', () => {
  const u = mk(); u.start(); const ws = FakeWS.all[0]; ws.open();
  assert.strictEqual(JSON.parse(ws.sent[0]).type, 'auth');
  assert.strictEqual(JSON.parse(ws.sent[0]).ticket, 'T');
  assert.ok(!ws.url.includes('T'));
  u.stop();
});
test('uplink drops frames until the box says accepting; then sends binary', () => {
  const u = mk(); u.start(); const ws = FakeWS.all[0]; ws.open();
  assert.strictEqual(u.sendFrame(frame(0)), false);
  ws.recv({ type: 'ready', accepting: false, reason: 'standby' });
  assert.strictEqual(u.sendFrame(frame(1)), false);
  ws.recv({ type: 'state', accepting: true, reason: 'active' });
  assert.strictEqual(u.sendFrame(frame(2)), true);
  assert.ok(ws.sent[ws.sent.length - 1] instanceof ArrayBuffer);
  ws.recv({ type: 'state', accepting: false, reason: 'paused: guest_here is on' });
  assert.strictEqual(u.sendFrame(frame(3)), false);
  u.stop();
});
test('uplink drops frames instead of letting the send buffer (latency) grow', () => {
  const u = mk(); u.start(); const ws = FakeWS.all[0]; ws.open(); ws.recv({ type: 'ready', accepting: true });
  ws.bufferedAmount = 300 * 1024;
  assert.strictEqual(u.sendFrame(frame(0)), false);
  assert.strictEqual(u.status().dropped, 1);
  u.stop();
});
test('uplink reconnects with 1 s, 2 s, 4 s backoff and stops for good on unauthorized / replaced', async () => {
  const realSet = global.setTimeout; const delays = [];
  global.setTimeout = (fn, ms) => { delays.push(ms); return 0; };
  try {
    const u = mk(); u.start();
    FakeWS.all[0].readyState = 1; FakeWS.all[0].onclose({ code: 1006 });
    FakeWS.all[0].onclose({ code: 1006 });
    FakeWS.all[0].onclose({ code: 1006 });
    assert.deepStrictEqual(delays.slice(0, 3), [1000, 2000, 4000]);
    const n = delays.length;
    FakeWS.all[0].onclose({ code: 4401 });
    assert.strictEqual(delays.length, n, 'no retry after 4401');
    assert.strictEqual(u.status().fatal, 'unauthorized');
    const v = mk(); v.start(); const m = delays.length;
    FakeWS.all[0].onclose({ code: 4410 });
    assert.strictEqual(delays.length, m);
    assert.strictEqual(v.status().fatal, 'replaced');
  } finally { global.setTimeout = realSet; }
});
test('uplink clock: picks the min-RTT sample and reports server-minus-client offset', () => {
  const u = mk(); u.start(); const ws = FakeWS.all[0]; ws.open();
  const realNow = Date.now;
  try {
    Date.now = () => 10100; u._pong({ c: 10000, s: 20050 });   // rtt 100, off = 20050-(10000+50)=10000
    Date.now = () => 20040; u._pong({ c: 20000, s: 30020 });   // rtt 40,  off = 30020-(20000+20)=10000
    Date.now = () => 30500; u._pong({ c: 30000, s: 40250 });   // rtt 500 (ignored by min-RTT)
  } finally { Date.now = realNow; }
  assert.strictEqual(u.status().clock.rtt_ms, 40);
  assert.strictEqual(u.status().clock.offset_ms, 10000);
  const last = JSON.parse(ws.sent[ws.sent.length - 1]);
  assert.strictEqual(last.type, 'clock');
  u.stop();
});

// ---- BrowserCaptureSource with a mocked browser
function mockBrowser() {
  const calls = { gum: [], stopped: 0, contexts: [] };
  const track = (c) => ({ stop() { calls.stopped++; }, addEventListener() {},
    getSettings() { return { echoCancellation: c.echoCancellation, noiseSuppression: c.noiseSuppression !== false, autoGainControl: c.autoGainControl !== false }; } });
  Object.defineProperty(globalThis, 'navigator', { configurable: true, writable: true, value: { mediaDevices: { async getUserMedia(c) { calls.gum.push(c.audio); const t = track(c.audio); return { getTracks: () => [t], getAudioTracks: () => [t] }; } } } });
  global.performance = global.performance || { now: () => 0, timeOrigin: 0 };
  global.AudioContext = class {
    constructor(o) { this.opts = o; this.sampleRate = 16000; this.state = 'suspended'; this.destination = {}; calls.contexts.push(this);
      this.audioWorklet = { async addModule() {} }; }
    createGain() { return { gain: {}, connect() {} }; }
    createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
    async resume() { this.state = 'running'; }
    async close() {}
    getOutputTimestamp() { return { contextTime: 1, performanceTime: 1000 }; }
  };
  global.AudioWorkletNode = class { constructor() { this.port = {}; } connect() {} };
  return calls;
}

test('BrowserCaptureSource: echo cancellation ON by default; toggle OFF re-acquires with explicit constraints', async () => {
  const calls = mockBrowser();
  const s = new CS.BrowserCaptureSource();
  assert.strictEqual(s.name, 'browser');
  assert.deepStrictEqual(Object.keys(CS.FRAME_FORMAT).sort(), ['channels', 'codec', 'frameMs', 'sampleRate', 'samplesPerFrame']);
  await s.start();
  assert.strictEqual(calls.gum[0].echoCancellation, true);
  assert.strictEqual(calls.gum[0].noiseSuppression, undefined, 'ns/agc left at browser defaults while AEC is on');
  assert.strictEqual(s.status().state, 'capturing');
  assert.deepStrictEqual(calls.contexts[0].opts.sampleRate, 16000);
  await s.setAec(false);
  assert.strictEqual(calls.gum[1].echoCancellation, false);
  assert.strictEqual(calls.gum[1].noiseSuppression, false);
  assert.strictEqual(calls.gum[1].autoGainControl, false);
  assert.strictEqual(s.status().settings.echoCancellation, false);
  assert.ok(calls.stopped >= 1, 'old track released');
  assert.strictEqual(calls.contexts.length, 1, 'same AudioContext reused');
  await s.setAec(true);
  assert.strictEqual(calls.gum[2].echoCancellation, true);
  await s.stop();
  assert.strictEqual(s.status().state, 'idle');
});
test('BrowserCaptureSource: aecOffAlsoDisablesNsAgc=false only touches echoCancellation', async () => {
  const calls = mockBrowser();
  const s = new CS.BrowserCaptureSource();
  await s.start({ aec: false, aecOffAlsoDisablesNsAgc: false });
  assert.deepStrictEqual(calls.gum[0], { channelCount: 1, echoCancellation: false });
  await s.stop();
});
test('BrowserCaptureSource: suspended context reports needs_gesture, resume() fixes it', async () => {
  mockBrowser();
  global.AudioContext = class extends global.AudioContext { async resume() { /* stays suspended */ } };
  const s = new CS.BrowserCaptureSource();
  await s.start();
  assert.strictEqual(s.status().state, 'needs_gesture');
  s.ctx.resume = async function () { this.state = 'running'; };
  await s.resume();
  assert.strictEqual(s.status().state, 'capturing');
});
test('BrowserCaptureSource: permission denied becomes an error state, mic released', async () => {
  mockBrowser();
  global.navigator.mediaDevices.getUserMedia = async () => { const e = new Error('Permission denied'); e.name = 'NotAllowedError'; throw e; };
  const s = new CS.BrowserCaptureSource();
  await s.start();
  assert.strictEqual(s.status().state, 'error');
  assert.match(s.status().error, /NotAllowedError/);
});
test('onFrames: unsubscribe works and a throwing subscriber does not break others', () => {
  const s = new CS.BrowserCaptureSource(); const got = [];
  s.onFrames(() => { throw new Error('x'); });
  const off = s.onFrames((f) => got.push(f)); s._emit(1); off(); s._emit(2);
  assert.deepStrictEqual(got, [1]);
});
test('CaptureSource base class is abstract', async () => {
  const b = new CS.CaptureSource();
  assert.throws(() => b.name); assert.throws(() => b.status()); await assert.rejects(b.start());
});
