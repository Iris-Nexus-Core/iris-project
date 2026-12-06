/* Audio cortex capture-source interface (page side) + BrowserCaptureSource.
 * Created 2026-11-27, about 6:05 PM MST, Drayden, voice call 7af6abd8.
 *
 * The cortex (and the page glue in main.js) only ever calls this named interface:
 *     source.start(opts) / stop() / status() / onFrames(cb) -> off()
 * Frames are { seq, epochMs, samples: Int16Array(320) } in FRAME_FORMAT. A future owned app implements the same
 * interface natively (or speaks the same wire protocol v1 from its own code); main.js and the cortex do not change.
 * Capture only: nothing here plays audio, stores audio, or identifies a speaker. */
(function (root) {
  'use strict';
  const FRAME_FORMAT = Object.freeze({ codec: 'pcm_s16le', sampleRate: 16000, channels: 1, frameMs: 20, samplesPerFrame: 320 });

  class CaptureSource {
    constructor() { this._subs = new Set(); this._stateSubs = new Set(); }
    get name() { throw new Error('CaptureSource.name not implemented'); }
    get frameFormat() { return FRAME_FORMAT; }
    async start(_opts) { throw new Error('CaptureSource.start not implemented'); }
    async stop() { throw new Error('CaptureSource.stop not implemented'); }
    status() { throw new Error('CaptureSource.status not implemented'); }
    onFrames(cb) { this._subs.add(cb); return () => this._subs.delete(cb); }
    onState(cb) { this._stateSubs.add(cb); return () => this._stateSubs.delete(cb); }
    _emit(frame) { for (const cb of this._subs) { try { cb(frame); } catch (e) { /* one bad subscriber never stops capture */ } } }
    _state() { for (const cb of this._stateSubs) { try { cb(this.status()); } catch (e) { /* ignore */ } } }
  }

  class BrowserCaptureSource extends CaptureSource {
    constructor() {
      super();
      this.ctx = null; this.node = null; this.stream = null; this.src = null;
      this.state = 'idle'; this.error = null; this.aec = true; this.seq = 0; this.frames = 0; this.settings = null;
    }
    get name() { return 'browser'; }

    // opts: { aec: bool (default true), aecOffAlsoDisablesNsAgc: bool (default true) }
    async start(opts = {}) {
      const aec = opts.aec !== false;
      this.aec = aec;
      this.offAlso = opts.aecOffAlsoDisablesNsAgc !== false;
      this.state = 'starting'; this.error = null; this._state();
      try {
        await this._openStream(aec);
        if (!this.ctx) {
          let ctx;
          try { ctx = new AudioContext({ sampleRate: FRAME_FORMAT.sampleRate, latencyHint: 'interactive' }); }
          catch (e) { ctx = new AudioContext({ latencyHint: 'interactive' }); }
          this.ctx = ctx;
          await ctx.audioWorklet.addModule('/worklet.js');
          this.node = new AudioWorkletNode(ctx, 'cortex-capture', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], processorOptions: { inRate: ctx.sampleRate } });
          this.node.port.onmessage = (ev) => this._onWorklet(ev.data);
          const mute = ctx.createGain(); mute.gain.value = 0;      // keeps the worklet pulled; plays nothing
          this.node.connect(mute); mute.connect(ctx.destination);
        }
        this._connectStream();
        if (this.ctx.state === 'suspended') { try { await this.ctx.resume(); } catch (e) { /* needs a user gesture */ } }
        this.state = this.ctx.state === 'running' ? 'capturing' : 'needs_gesture';
      } catch (e) {
        this.state = 'error'; this.error = (e && e.name ? e.name + ': ' : '') + (e && e.message ? e.message : String(e));
        await this._closeStream();
      }
      this._state();
      return this.status();
    }

    async resume() {
      if (this.ctx && this.ctx.state === 'suspended') { try { await this.ctx.resume(); } catch (e) { /* still blocked */ } }
      if (this.ctx && this.ctx.state === 'running' && this.state === 'needs_gesture') { this.state = 'capturing'; this._state(); }
      return this.status();
    }

    // Echo-cancellation toggle: re-acquires the SAME microphone with new constraints. No new permission prompt
    // when permission is already granted for this origin.
    async setAec(aec) {
      if (!this.stream) { this.aec = aec; return this.status(); }
      this.aec = aec; this.state = 'starting'; this._state();
      try {
        if (this.src) { this.src.disconnect(); this.src = null; }
        this.stream.getTracks().forEach((t) => t.stop());
        await this._openStream(aec);
        this._connectStream();
        this.state = this.ctx && this.ctx.state === 'running' ? 'capturing' : 'needs_gesture';
      } catch (e) {
        this.state = 'error'; this.error = (e && e.name ? e.name + ': ' : '') + (e && e.message ? e.message : String(e));
      }
      this._state();
      return this.status();
    }

    async stop() {
      await this._closeStream();
      if (this.ctx) { try { await this.ctx.close(); } catch (e) { /* ignore */ } }
      this.ctx = null; this.node = null;
      this.state = 'idle'; this._state();
    }

    status() {
      return { source: this.name, state: this.state, error: this.error, aec: this.aec, frames: this.frames,
        settings: this.settings, contextState: this.ctx ? this.ctx.state : null, contextSampleRate: this.ctx ? this.ctx.sampleRate : null,
        frameFormat: FRAME_FORMAT };
    }

    async _openStream(aec) {
      const c = { channelCount: 1, echoCancellation: aec };
      if (!aec && this.offAlso) { c.noiseSuppression = false; c.autoGainControl = false; }
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: c, video: false });
      const t = this.stream.getAudioTracks()[0];
      this.settings = t && t.getSettings ? t.getSettings() : null;      // what the browser actually granted
      if (t) t.addEventListener('ended', () => { this.state = 'error'; this.error = 'microphone track ended'; this._state(); });
    }
    _connectStream() {
      this.src = this.ctx.createMediaStreamSource(this.stream);
      this.src.connect(this.node);
    }
    async _closeStream() {
      try { if (this.src) this.src.disconnect(); } catch (e) { /* ignore */ }
      this.src = null;
      if (this.stream) this.stream.getTracks().forEach((t) => t.stop());   // releases the mic (browser indicator off)
      this.stream = null;
    }
    _onWorklet(d) {
      // Timestamps are anchored to the audio clock: epoch(frame start) = K + contextTime*1000, where K is the smallest
      // (arrival time - frame end) seen over the last ~5 s. That is stable, drift-free, and never later than arrival.
      // Real acoustic capture is earlier than this by the microphone/input latency, which a page cannot measure.
      const arrival = performance.timeOrigin + performance.now();
      const k = arrival - (d.ctime + 0.02) * 1000;
      this.kWin = this.kWin || [];
      this.kWin.push(k);
      if (this.kWin.length > 250) this.kWin.shift();
      let kmin = this.kWin[0];
      for (const v of this.kWin) if (v < kmin) kmin = v;
      const epochMs = kmin + d.ctime * 1000;
      this.frames++;
      this._emit({ seq: this.seq++ >>> 0, epochMs, samples: d.pcm });
    }
  }

  // wire protocol v1 binary frame: <uint32 LE seq><float64 LE epoch ms><int16 LE samples>
  function packFrame(frame) {
    const n = frame.samples.length;
    const buf = new ArrayBuffer(12 + 2 * n);
    const dv = new DataView(buf);
    dv.setUint32(0, frame.seq >>> 0, true);
    dv.setFloat64(4, frame.epochMs, true);
    new Int16Array(buf, 12, n).set(frame.samples);
    return buf;
  }

  const api = { FRAME_FORMAT, CaptureSource, BrowserCaptureSource, packFrame };
  root.IrisAudioCortex = Object.assign(root.IrisAudioCortex || {}, api);
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
