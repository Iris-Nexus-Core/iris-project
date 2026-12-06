/* Capture page glue: ticket from the URL fragment -> uplink; BrowserCaptureSource feeds frames only while the box says
 * "accepting". Thin shell: a status line, a dot, one echo-cancellation checkbox. Created 2026-11-27, about 6:15 PM
 * MST, Drayden, voice call 7af6abd8. */
(function () {
  'use strict';
  const C = window.IrisAudioCortex;
  const $ = (id) => document.getElementById(id);
  const dot = $('dot'), line = $('line'), aecBox = $('aecoff'), warn = $('warn'), sub = $('sub');

  const m = /(?:^|[#&])t=([^&]+)/.exec(location.hash || '');
  const ticket = m ? decodeURIComponent(m[1]) : '';
  if (history.replaceState) history.replaceState(null, '', location.pathname);   // ticket leaves the address bar

  const source = new C.BrowserCaptureSource();       // swap point: any CaptureSource goes here
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const up = new C.FrameUplink({ url: proto + '//' + location.host + '/ws', ticket });
  let server = null, micOn = false, wantAec = true;

  function show(color, text, detail) {
    dot.className = 'dot ' + color; line.textContent = text; sub.textContent = detail || '';
    document.title = text;
  }
  function aecText() {
    const s = source.status().settings;
    const on = s && typeof s.echoCancellation === 'boolean' ? s.echoCancellation : wantAec;
    return on ? 'Echo cancellation: on' : 'Echo cancellation: OFF';
  }
  function render() {
    if (ended) return;
    const u = up.status(), s = source.status();
    if (!ticket) return show('red', 'No link ticket', 'Open the link Iris gives you.');
    if (u.fatal === 'unauthorized') return show('red', 'Link expired or invalid', 'Ask Iris for a new link.');
    if (u.fatal === 'replaced') return show('grey', 'Another page took over', 'This page is idle.');
    if (u.conn !== 'open') return show('amber', 'Connecting to Iris\u2026', u.conn === 'closed' ? 'Retrying.' : '');
    if (!u.accepting) return show('grey', 'Standby', (u.reason || '') + ' Microphone is not open.');
    if (s.state === 'error') return show('red', 'Microphone problem', s.error || '');
    if (s.state === 'needs_gesture') return show('amber', 'Click anywhere to start streaming', 'The browser needs one click to start audio.');
    if (s.state === 'capturing') return show('green', 'Streaming to Iris', aecText() + ' \u00b7 ' + (u.clock ? Math.round(u.clock.rtt_ms) + ' ms round trip' : ''));
    return show('amber', 'Starting\u2026', '');
  }

  async function reconcile() {
    const u = up.status();
    if (u.conn === 'open' && u.accepting && !micOn) {
      micOn = true;
      server = u.server;
      aecBox.disabled = !(server && server.allow_aec_off);
      wantAec = !aecBox.checked;                    // checkbox is "turn echo cancellation OFF"; unchecked = ON
      await source.start({ aec: wantAec, aecOffAlsoDisablesNsAgc: !server || server.aec_off_also_disables_ns_agc !== false });
      announce();
    } else if ((!u.accepting || u.conn !== 'open') && micOn) {
      micOn = false;
      up.sendCaptureStop();
      await source.stop();                          // releases the microphone
    }
    render();
  }
  function announce() {
    const s = source.status().settings || {};
    up.sendCapture({ aec: s.echoCancellation !== false, ns: s.noiseSuppression !== false, agc: s.autoGainControl !== false,
      sample_rate_in: source.status().contextSampleRate || 0 });
  }

  let ended = false;
  async function endCall() {
    // 2026-11-27 8:2x PM MST: the host sent call_end. Release the mic, stop reconnecting, close THIS tab if the browser
    // allows script-close (it does for a tab opened by the launcher with one history entry); otherwise show a calm message.
    if (ended) return; ended = true;
    if (micOn) { micOn = false; try { up.sendCaptureStop(); } catch (e) { /* ignore */ } await source.stop(); }
    up.stop();
    show('grey', 'Call ended', 'Microphone is off. You can close this tab.');
    try { window.close(); } catch (e) { /* the browser refused; the message above stays */ }
  }
  up.onState(() => { if (up.status().callEnded) { endCall(); return; } reconcile(); });
  source.onState(() => { if (micOn) announce2(); render(); });
  let lastAnn = '';
  function announce2() {
    const st = source.status();
    const key = st.state + JSON.stringify(st.settings && st.settings.echoCancellation);
    if (key !== lastAnn && (st.state === 'capturing' || st.state === 'needs_gesture')) { lastAnn = key; announce(); }
  }
  source.onFrames((f) => { up.sendFrame(f); });

  aecBox.addEventListener('change', async () => {
    const off = aecBox.checked;
    wantAec = !off;
    warn.hidden = !off;
    if (micOn) { await source.setAec(wantAec); announce(); }
    render();
  });
  const gesture = () => { source.resume().then(render); };
  addEventListener('pointerdown', gesture); addEventListener('keydown', gesture);
  setInterval(render, 1000);
  window.__cortexStatus = () => ({ uplink: up.status(), source: source.status(), micOn });
  window.__cortexSource = source;

  if (ticket) up.start(); render();
})();
