"""Box side: ambient 'weather' baseline and notices, from PC feature lines (no audio ever reaches the box).

Built 2026-11-24 (about 11:24 PM MST), voice call 8d6121ae. Pure arithmetic; no model calls, no network.

Each ambient block carries 9 numbers we track: 8 band levels (dB) and the overall RMS level (dB).
Per value we keep a slow exponential moving average (the baseline) and an exponential moving variance.
  departure z = (value - baseline) / sqrt(variance + floor^2)
A block is "departing" when the RMS of the 9 z-scores >= z_threshold (or one value >= 1.5 x that), AND some value
moved by at least min_delta_db. A NOTICE starts once departure lasts notice_seconds; it ends after end_hold_seconds
back inside. While a notice is active the baseline still learns, only at absorb_factor of the normal speed, so a
change that persists long enough (time constant baseline_tau/absorb_factor, about 20 min; in the tests a 12 dB step that stays
is absorbed after about 4.5 min, because the variance widens too)
quietly becomes the new weather ('absorbed').
A one-block spike in spectral flux with a level jump fires a 'transient' notice (door, clatter) without waiting.
Blocks with no ambient sketch (mostly speech) hold the baseline: speech never moves the weather.
"""
import math
import time

N = 9  # 8 bands + rms
GROUPS = (("low (under 250 Hz)", (0, 1, 2)), ("mid (250 Hz-2 kHz)", (3, 4, 5)), ("high (over 2 kHz)", (6, 7)))

DEFAULTS = {
    "baseline_tau_seconds": 120.0,
    "variance_tau_seconds": 300.0,
    "warmup_seconds": 30.0,
    "floor_db": 1.5,
    "z_threshold": 3.0,
    "min_delta_db": 6.0,
    "notice_seconds": 3.0,
    "end_hold_seconds": 5.0,
    "absorb_factor": 0.1,
    "transient_flux": 0.35,
    "transient_jump_db": 10.0,         # vs the previous block, so a clatter still registers during a fan notice
    "transient_refractory_seconds": 10.0,
    "max_notices": 20,
}


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


class Weather:
    def __init__(self, cfg=None, state=None):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(cfg or {})
        s = state or {}
        self.mean = s.get("mean")
        self.var = s.get("var")
        self.seen_s = s.get("seen_s", 0.0)
        self.depart_s = s.get("depart_s", 0.0)
        self.inside_s = s.get("inside_s", 0.0)
        self.active = s.get("active")
        self.notices = s.get("notices", [])
        self.next_id = s.get("next_id", 1)
        self.steady_since = s.get("steady_since")
        self.last_t = s.get("last_t")
        self.last = s.get("last")
        self.speech_hist = s.get("speech_hist", [])
        self.held_blocks = s.get("held_blocks", 0)
        self.blocks = s.get("blocks", 0)
        self.prev_x = s.get("prev_x")
        self.last_transient_t = s.get("last_transient_t")

    def state(self):
        return {k: getattr(self, k) for k in ("mean", "var", "seen_s", "depart_s", "inside_s", "active", "notices", "next_id",
                                              "steady_since", "last_t", "last", "speech_hist", "held_blocks", "blocks",
                                              "prev_x", "last_transient_t")}

    # ------------------------------------------------------------------
    def feed(self, rec):
        """One PC 'ambient' line. Returns a list of notice events started/ended/absorbed in this block."""
        if rec.get("type") != "ambient":
            return []
        t = float(rec.get("t") or time.time())
        dt = float(rec.get("dur") or 1.0)
        self.blocks += 1
        self.last_t = t
        if rec.get("speech_frac") is not None:
            self.speech_hist = (self.speech_hist + [[round(t, 1), rec["speech_frac"]]])[-300:]
        a = rec.get("ambient")
        if not a or a.get("rms_db") is None or None in (a.get("bands_db") or [None]):
            self.held_blocks += 1          # mostly speech: weather holds, nothing invented
            return []
        x = list(a["bands_db"]) + [a["rms_db"]]
        self.last = {"t": t, "x": x, "centroid_hz": a.get("centroid_hz"), "flatness": a.get("flatness"), "flux_max": a.get("flux_max")}
        c = self.cfg
        if self.mean is None:
            self.mean, self.var = list(x), [c["floor_db"] ** 2] * N
            self.steady_since = t
            self.seen_s = dt
            return []
        z = [(x[i] - self.mean[i]) / math.sqrt(self.var[i] + c["floor_db"] ** 2) for i in range(N)]
        delta = [x[i] - self.mean[i] for i in range(N)]
        zr = math.sqrt(sum(v * v for v in z) / N)
        zmax = max(abs(v) for v in z)
        bigd = max(abs(v) for v in delta)
        warm = self.seen_s >= c["warmup_seconds"]
        departing = warm and (zr >= c["z_threshold"] or zmax >= 1.5 * c["z_threshold"]) and bigd >= c["min_delta_db"]
        events = []
        # transient: single-block flux spike with a level jump
        prev = self.prev_x
        self.prev_x = list(x)
        jd = [x[i] - (prev[i] if prev else self.mean[i]) for i in range(N)]
        spike = False
        if warm and (a.get("flux_max") or 0) >= c["transient_flux"] and jd[-1] >= c["transient_jump_db"] \
                and t - (self.last_transient_t or -1e18) >= c["transient_refractory_seconds"]:
            # transient: measured against the previous block, so a clatter still registers during a fan notice
            spike = True
            self.last_transient_t = t
            events.append(self._new_notice(t, "transient", z, jd, zr, status="ended", from_db=prev[-1] if prev else None))
        if departing:
            self.depart_s += dt
            self.inside_s = 0.0
        else:
            self.inside_s += dt
            if self.inside_s >= c["end_hold_seconds"]:
                self.depart_s = 0.0
        if self.active is None and self.depart_s >= c["notice_seconds"]:
            self.active = self._new_notice(t - self.depart_s + dt, "sustained", z, delta, zr)
            self.steady_since = None
            events.append(self.active)
        elif self.active is not None:
            n = self.active
            n["last_t"] = round(t, 2)
            if not spike:   # description follows the current departure; peak_z keeps the maximum
                pk = max(n["peak_z"], round(zr, 2))
                n.update(self._describe(z, delta, zr), peak_z=pk)
            if self.inside_s >= c["end_hold_seconds"]:
                # back inside the weather: either the room went back ('ended') or the slowly-learning baseline
                # caught up with a change that stayed ('absorbed' = it is the new normal now)
                gone_back = abs(x[-1] - n["from_rms_db"]) < 0.5 * c["min_delta_db"]
                n.update(status="ended" if gone_back else "absorbed", end_t=round(t, 2))
                events.append(n)
                self.active = None
                self.steady_since = t
        # learn: normal speed when calm, absorb_factor speed during a departure/notice
        slow = c["absorb_factor"] if (departing or self.active is not None) else 1.0
        am = 1 - math.exp(-dt * slow / c["baseline_tau_seconds"])
        av = 1 - math.exp(-dt * slow / c["variance_tau_seconds"])
        for i in range(N):
            d = x[i] - self.mean[i]
            self.mean[i] += am * d
            self.var[i] = (1 - av) * self.var[i] + av * min(d * d, 100.0)
        if self.steady_since is None and self.active is None:
            self.steady_since = t
        self.seen_s += dt
        return events

    def _describe(self, z, delta, zr):
        parts = []
        for name, ix in GROUPS:
            d = sum(delta[i] for i in ix) / len(ix)
            if abs(d) >= 0.5 * self.cfg["min_delta_db"]:
                parts.append(f"{name} {'+' if d > 0 else ''}{d:.0f} dB")
        return {"peak_z": round(zr, 2), "delta_rms_db": round(delta[-1], 1), "bands": parts,
                "direction": "louder" if delta[-1] > 0 else "quieter"}

    def _new_notice(self, start_t, kind, z, delta, zr, status="active", from_db=None):
        n = {"id": self.next_id, "kind": kind, "status": status, "start_t": round(start_t, 2), "last_t": round(start_t, 2),
             "from_rms_db": round(self.mean[-1] if from_db is None else from_db, 1)}
        if status == "ended":
            n["end_t"] = n["start_t"]
        n.update(self._describe(z, delta, zr))
        self.next_id += 1
        self.notices = (self.notices + [n])[-self.cfg["max_notices"]:]
        return n

    # ------------------------------------------------------------------ text for the perception window
    def summary(self, now=None):
        if self.mean is None:
            return None
        now = now or self.last_t or time.time()
        g = []
        for name, ix in GROUPS:
            g.append((sum(10 ** (self.mean[i] / 10) for i in ix), name.split(" ")[0]))
        dom = max(g)[1]
        lf = self.last or {}
        flat = lf.get("flatness")
        char = "broadband hiss-like" if (flat or 0) > 0.4 else ("tonal / hum-like" if (flat or 1) < 0.1 else "mixed")
        steady = f"steady for {int((now - self.steady_since) // 60)} min" if self.steady_since else "changing now"
        sp = [s for t, s in self.speech_hist if now - t <= 60]
        voices = f"; voices in about {round(100 * sum(sp) / len(sp))}% of the last minute" if sp else ""
        return f"Room weather: about {self.mean[-1]:.0f} dBFS, mostly {dom}-frequency, {char}, {steady}{voices}."

    def notice_text(self, n):
        b = ", ".join(n["bands"]) if n["bands"] else "overall level"
        what = {"transient": "Sudden sound", "sustained": "Room sound changed"}.get(n["kind"], "Change")
        tail = {"active": "still going", "ended": "settled back", "absorbed": "now the new normal"}.get(n["status"], n["status"])
        ref = "just before" if n["kind"] == "transient" else "steady weather"
        return f"{what}: {n['direction']} by {abs(n['delta_rms_db']):.0f} dB ({b}) from {n['from_rms_db']:.0f} dBFS ({ref}); {tail}."


def triage_items(w, now=None, base=0.05, boost=0.6, half_life_s=90.0, max_items=3):
    """Ambient items for the perception window. Weather is always low; notices get a boost that decays after they end."""
    now = now or time.time()
    out = []
    s = w.summary(now)
    if s:
        out.append({"ref": "ambient:weather", "kind": "ambient", "label": "room weather (ambient sketch)", "score": round(base, 4),
                    "why": "ambient baseline, low weight by default", "text": s})
    for n in reversed(w.notices):
        if n["status"] == "active":
            sc = base + boost
        else:
            age = max(0.0, now - n.get("end_t", n["last_t"]))
            sc = base + boost * 0.5 ** (age / half_life_s)
        if sc < base + 0.01:
            continue
        out.append({"ref": f"ambient:notice:{n['id']}", "kind": "ambient", "label": f"ambient notice ({n['kind']}, {n['status']})",
                    "score": round(sc, 4), "why": "departure from the room's weather" + (" (decaying)" if n["status"] != "active" else ""),
                    "text": w.notice_text(n)})
        if len(out) > max_items:
            break
    return out
