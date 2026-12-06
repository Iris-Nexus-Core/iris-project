/* Audio cortex capture DSP: AudioWorklet processor + pure helpers (Resampler, Framer) that node can test.
 * Created 2026-11-27, about 6:00 PM MST, Drayden, voice call 7af6abd8.
 * Output: 20 ms frames (320 samples) of 16 kHz mono int16. Nothing here stores audio; frames are posted to the page
 * and streamed on, memory only. */
'use strict';
const OUT_RATE = 16000;
const FRAME_SAMPLES = 320;

/* Streaming box-average decimator (fallback only: the page asks the browser for a 16 kHz AudioContext first, which
 * resamples with the browser's own filter). inRate == outRate passes samples through. */
class Resampler {
  constructor(inRate, outRate = OUT_RATE) {
    this.ratio = inRate / outRate;
    this.buf = [];
    this.pos = 0; // position of next output window start, in buf coordinates
  }
  push(x) { // x: Float32Array -> Float32Array
    if (this.ratio === 1) return x;
    for (let i = 0; i < x.length; i++) this.buf.push(x[i]);
    const out = [];
    while (Math.ceil(this.pos + this.ratio) <= this.buf.length) {
      const a = this.pos, b = this.pos + this.ratio;
      let sum = 0, w = 0;
      for (let i = Math.floor(a); i < Math.ceil(b); i++) {
        const lo = Math.max(a, i), hi = Math.min(b, i + 1), wt = hi - lo;
        sum += this.buf[i] * wt; w += wt;
      }
      out.push(sum / w);
      this.pos += this.ratio;
    }
    const drop = Math.floor(this.pos);
    if (drop > 0) { this.buf.splice(0, drop); this.pos -= drop; }
    return Float32Array.from(out);
  }
}

class Framer {
  constructor(frameSamples = FRAME_SAMPLES) {
    this.n = frameSamples;
    this.acc = new Int16Array(frameSamples);
    this.fill = 0;
  }
  push(f32) { // -> array of Int16Array frames
    const frames = [];
    for (let i = 0; i < f32.length; i++) {
      const v = Math.max(-1, Math.min(1, f32[i]));
      this.acc[this.fill++] = v < 0 ? Math.round(v * 32768) : Math.round(v * 32767);
      if (this.fill === this.n) { frames.push(this.acc); this.acc = new Int16Array(this.n); this.fill = 0; }
    }
    return frames;
  }
}

if (typeof registerProcessor === 'function') {
  class CortexCapture extends AudioWorkletProcessor {
    constructor(options) {
      super();
      const inRate = (options && options.processorOptions && options.processorOptions.inRate) || sampleRate;
      this.rs = new Resampler(inRate, OUT_RATE);
      this.fr = new Framer(FRAME_SAMPLES);
      this.t0 = null; this.k = 0;
    }
    process(inputs) {
      const ch = inputs[0] && inputs[0][0];
      if (!ch) return true;
      if (this.t0 === null) this.t0 = currentTime;
      for (const f of this.fr.push(this.rs.push(ch))) {
        this.port.postMessage({ pcm: f, ctime: this.t0 + this.k * 0.02 }, [f.buffer]);
        this.k++;
      }
      return true;
    }
  }
  registerProcessor('cortex-capture', CortexCapture);
}

if (typeof module !== 'undefined') module.exports = { Resampler, Framer, OUT_RATE, FRAME_SAMPLES };
