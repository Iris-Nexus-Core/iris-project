/* Audio cortex uplink: frames -> the box over one authenticated WebSocket (wire protocol v1, see browser_ingest.py).
 * Created 2026-11-27, about 6:10 PM MST, Drayden, voice call 7af6abd8.
 * This file OWNS page-side reconnect (the only reconnect logic for the browser source): 1 s, doubling to 10 s, reset
 * after a link that stayed up 5 s. It never reconnects after "unauthorized" (4401) or "replaced" (4410). */
(function (root) {
  'use strict';
  class FrameUplink {
    constructor({ url, ticket, clientName = 'browser-capture/1', WebSocketImpl, pack }) {
      this.url = url; this.ticket = ticket; this.clientName = clientName;
      this.WS = WebSocketImpl || WebSocket;
      this.pack = pack || root.IrisAudioCortex.packFrame;
      this.ws = null; this.conn = 'idle'; this.server = null; this.stopped = true;
      this.backoff = 1000; this.openedAt = 0; this.subs = new Set();
      this.sent = 0; this.dropped = 0; this.clock = null; this.samples = []; this.fatal = null; this.closeCode = null;
    }
    onState(cb) { this.subs.add(cb); return () => this.subs.delete(cb); }
    _emit() { const s = this.status(); for (const cb of this.subs) { try { cb(s); } catch (e) { /* ignore */ } } }
    status() {
      return { conn: this.conn, accepting: !!(this.server && this.server.accepting), reason: this.server ? this.server.reason : null,
        server: this.server, sent: this.sent, dropped: this.dropped, clock: this.clock, fatal: this.fatal, closeCode: this.closeCode, callEnded: !!this.callEnded };
    }
    start() { this.stopped = false; this.fatal = null; this._connect(); }
    stop() { this.stopped = true; clearTimeout(this._rt); clearInterval(this._pt); if (this.ws) try { this.ws.close(1000); } catch (e) { /* ignore */ } this.conn = 'idle'; this._emit(); }
    _connect() {
      if (this.stopped) return;
      this.conn = 'connecting'; this.server = null; this._emit();
      let ws;
      try { ws = new this.WS(this.url); } catch (e) { this._retry(); return; }
      ws.binaryType = 'arraybuffer';
      this.ws = ws;
      ws.onopen = () => {
        ws.send(JSON.stringify({ type: 'auth', ticket: this.ticket, client: this.clientName }));
        this.openedAt = Date.now(); this.samples = [];
        let n = 0;
        clearInterval(this._pt);
        this._pt = setInterval(() => { this._ping(); n++; }, 400);
        this._ping();
      };
      ws.onmessage = (ev) => {
        if (typeof ev.data !== 'string') return;
        let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
        if (m.type === 'ready' || m.type === 'state') { this.server = m; this.conn = 'open'; this._emit(); }
        else if (m.type === 'tpong') this._pong(m);
        else if (m.type === 'call_end') { this.callEnded = true; this._emit(); }   // 2026-11-27: the host says the call is over
      };
      ws.onclose = (ev) => {
        clearInterval(this._pt);
        this.closeCode = ev.code; this.conn = 'closed';
        if (ev.code === 4401) this.fatal = 'unauthorized';
        else if (ev.code === 4410) this.fatal = 'replaced';
        this.server = null; this._emit();
        if (this.openedAt && Date.now() - this.openedAt > 5000) this.backoff = 1000;
        this.openedAt = 0;
        if (!this.fatal) this._retry();
      };
      ws.onerror = () => { /* onclose follows */ };
    }
    _retry() {
      if (this.stopped) return;
      this._rt = setTimeout(() => this._connect(), this.backoff);
      this.backoff = Math.min(10000, this.backoff * 2);
    }
    _ping() {
      if (!this.ws || this.ws.readyState !== 1) return;
      this.ws.send(JSON.stringify({ type: 'tping', c: Date.now() }));
      if (this.samples.length >= 8) { clearInterval(this._pt); this._pt = setInterval(() => this._ping(), 3000); }
    }
    _pong(m) {
      const now = Date.now(), rtt = now - m.c, off = m.s - (m.c + rtt / 2);
      this.samples.push({ rtt, off }); if (this.samples.length > 8) this.samples.shift();
      const best = this.samples.reduce((a, b) => (b.rtt < a.rtt ? b : a));
      this.clock = { offset_ms: best.off, rtt_ms: best.rtt };
      if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify({ type: 'clock', offset_ms: best.off, rtt_ms: best.rtt }));
    }
    sendCapture(c) { if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify(Object.assign({ type: 'capture' }, c))); }
    sendCaptureStop() { if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify({ type: 'capture_stop' })); }
    sendFrame(frame) {
      const ws = this.ws;
      if (!ws || ws.readyState !== 1 || !this.server || !this.server.accepting) return false;
      if (ws.bufferedAmount > 256 * 1024) { this.dropped++; return false; }   // never let latency grow
      ws.send(this.pack(frame)); this.sent++; return true;
    }
  }
  root.IrisAudioCortex = Object.assign(root.IrisAudioCortex || {}, { FrameUplink });
  if (typeof module !== 'undefined') module.exports = { FrameUplink };
})(typeof window !== 'undefined' ? window : globalThis);
