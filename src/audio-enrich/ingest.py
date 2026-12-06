#!/usr/bin/env python3
"""Box side ingest for audio enrichment: PC feature lines -> weather baseline + notices -> state/ambient_state.json.

Built 2026-11-24 (about 11:26 PM MST), voice call 8d6121ae. No audio, no model calls, no network.
Reads *.jsonl feature files dropped into incoming/ (the PC script's outbox, copied over the same way call capture's
stage.zip is today). Remembers a byte offset per file, so files can grow and be re-copied safely.

  ingest.py once [--force]      process whatever is in incoming/ and write the state
  ingest.py run  [--force]      poll incoming/ every second (separate process; never inside the thinking box)
  ingest.py status              print the weather summary and the latest notices
  ingest.py guest on|off|status  'Guest's here' switch: pauses the speech layer on the box (plain flag, no voiceprint)
  ingest.py simulate            synthetic room (no files, nothing saved) through the PC DSP + weather, prints the result

Gate: config/thinking_box.json -> "audio_enrich": {"audio_enrich_enabled": false, ...}. once/run refuse while it is
false unless --force (tests). Missing/unreadable config = OFF.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import weather as weather_mod  # noqa: E402

ROOT = HERE.parent.parent
CONFIG = Path(os.environ.get("THINKING_BOX_CONFIG") or ROOT / "config" / "thinking_box.json")
ACCEPT = {"ambient", "speech_segment", "hello", "mode"}
ALLOWED_AMBIENT_KEYS = {"type", "t", "dur", "frames", "nonspeech_frames", "speech_frac", "clip_frac", "ambient", "noise_floor_db",
                        "speech_paused"}


def load_cfg(path=None):
    try:
        raw = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
        blk = raw.get("audio_enrich") or {}
    except (OSError, ValueError):
        blk = {}
    return {
        "enabled": blk.get("audio_enrich_enabled") is True,
        "speech_enabled": blk.get("speech_enabled") is True,
        "guest_here": blk.get("guest_here") is True,
        "incoming_dir": str(blk.get("incoming_dir") or HERE / "incoming"),
        "state_path": str(blk.get("state_path") or HERE / "state" / "ambient_state.json"),
        "weather": {k: blk[k] for k in weather_mod.DEFAULTS if k in blk},
        "triage_base": float(blk.get("triage_base", 0.05)),
        "triage_boost": float(blk.get("triage_boost", 0.6)),
        "triage_half_life_s": float(blk.get("triage_half_life_s", 90.0)),
        "stale_seconds": float(blk.get("stale_seconds", 120.0)),
    }


def atomic_write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def validate(rec, speech_enabled, guest_here=False):
    """Defence in depth on the box: only small numeric feature lines get through; nothing that looks like audio."""
    if not isinstance(rec, dict) or rec.get("type") not in ACCEPT:
        return None
    if rec["type"] == "speech_segment" and (not speech_enabled or guest_here):
        return None   # speech layer off, or 'Guest's here' on: drop prosody even if the PC sent it
    if rec["type"] == "ambient":
        rec = {k: v for k, v in rec.items() if k in ALLOWED_AMBIENT_KEYS}
    if len(json.dumps(rec)) > 4096:
        return None
    return rec


class Ingest:
    def __init__(self, cfg):
        self.cfg = cfg
        st = load_state(cfg["state_path"])
        self.offsets = st.get("offsets", {})
        self.w = weather_mod.Weather(cfg["weather"], st.get("weather"))
        self.speech = st.get("speech_recent", [])
        self.counts = st.get("counts", {"lines": 0, "rejected": 0, "files": 0})
        self.events = st.get("events", [])
        self.set_cfg(cfg)

    def feed(self, rec):
        rec = validate(rec, self.cfg["speech_enabled"], self.cfg.get("guest_here", False))
        if rec is None:
            self.counts["rejected"] = self.counts.get("rejected", 0) + 1
            return
        self.counts["lines"] = self.counts.get("lines", 0) + 1
        if rec["type"] == "ambient":
            for e in self.w.feed(rec):
                self.events = (self.events + [{"id": e["id"], "status": e["status"], "t": e.get("end_t", e["start_t"])}])[-50:]
        elif rec["type"] == "speech_segment":
            self.speech = (self.speech + [rec])[-20:]

    def set_cfg(self, cfg):
        self.cfg = cfg
        if cfg.get("guest_here") or not cfg.get("speech_enabled"):
            self.speech = []   # nothing from the speech layer is kept while it is paused or off

    def scan(self):
        d = Path(self.cfg["incoming_dir"])
        n = 0
        for f in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
            key = f.name
            off = self.offsets.get(key, 0)
            try:
                size = f.stat().st_size
                if size < off:
                    off = 0  # replaced by a shorter copy: start over
                if size == off:
                    continue
                with open(f, "rb") as fh:
                    fh.seek(off)
                    data = fh.read()
            except OSError:
                continue
            end = data.rfind(b"\n")
            if end < 0:
                continue  # only a partial line so far
            for line in data[:end + 1].splitlines():
                try:
                    self.feed(json.loads(line))
                except ValueError:
                    self.counts["rejected"] = self.counts.get("rejected", 0) + 1
                n += 1
            if key not in self.offsets:
                self.counts["files"] = self.counts.get("files", 0) + 1
            self.offsets[key] = off + end + 1
        return n

    def snapshot(self, now=None):
        now = now or time.time()
        c = self.cfg
        return {"schema": "audio-enrich-ambient/1", "updated_at": now,
                "updated_human": time.strftime("%Y-%m-%d %I:%M:%S %p MST", time.localtime(now)),
                "last_block_t": self.w.last_t, "summary": self.w.summary(),
                "items": weather_mod.triage_items(self.w, self.w.last_t or now, c["triage_base"], c["triage_boost"], c["triage_half_life_s"]),
                "speech_recent": self.speech if (c["speech_enabled"] and not c.get("guest_here")) else [],
                "guest_here": bool(c.get("guest_here")),
                "counts": self.counts, "events": self.events, "offsets": self.offsets, "weather": self.w.state(),
                "note": "Feature numbers only (no audio, no words, no identity). Written by jobs/audio-enrich/ingest.py."}

    def save(self):
        atomic_write_json(self.cfg["state_path"], self.snapshot())


def simulate(seconds=240):
    import numpy as np
    sys.path.insert(0, str(HERE / "pc"))
    import iris_audio_dsp as D
    import synth
    rng = np.random.default_rng(7)
    n = int(seconds * D.SR)
    x = synth.pink(n, rng, -50) + synth.hum(n, -56)
    sp, truth, _ = synth.speech_like(60, rng, level_db=-26)
    x[60 * D.SR:120 * D.SR] += sp                      # a minute of talking
    x[150 * D.SR:] += synth.pink(n - 150 * D.SR, rng, -36)   # a fan comes on at 150 s and stays
    x[200 * D.SR:200 * D.SR + 2000] += rng.standard_normal(2000) * 0.3   # a clatter at 200 s
    cfg = {"enabled": True, "speech_enabled": True, "incoming_dir": "/nonexistent", "state_path": "/nonexistent/x",
           "weather": {}, "triage_base": 0.05, "triage_boost": 0.6, "triage_half_life_s": 90.0, "stale_seconds": 120}
    ing = Ingest.__new__(Ingest)
    ing.cfg, ing.offsets, ing.w, ing.speech, ing.counts, ing.events = cfg, {}, weather_mod.Weather(), [], {"lines": 0}, []
    p = D.Processor({"speech_enabled": True}, clock0=1_000_000.0)
    t0 = time.process_time()
    for i in range(0, n, D.SR // 4):
        for rec in p.push(x[i:i + D.SR // 4]):
            ing.feed(D.public(rec))
    cpu = time.process_time() - t0
    print(f"simulated {seconds}s: talk 60-120 s, fan on at 150 s, clatter at 200 s; CPU {cpu:.2f}s ({1000 * cpu / seconds:.1f} ms per s of audio)")
    for nn in ing.w.notices:
        print(f"  notice {nn['id']} at {nn['start_t'] - 1_000_000:.0f}s: {ing.w.notice_text(nn)}")
    print("  " + str(ing.w.summary()))
    print(f"  speech segments: {len(ing.speech)} (blocks held during speech: {ing.w.held_blocks})")


def cmd_guest(arg, path=None):
    """'Guest's here' switch on the box: guest on | guest off | guest status. Writes only audio_enrich.guest_here,
    atomically; a running ingest applies it within about a second, the snapshot hook on its next snapshot."""
    path = Path(path or CONFIG)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"cannot read {path}; not changed", file=sys.stderr)
        return 1
    blk = raw.setdefault("audio_enrich", {})
    if arg == "status":
        print("guest_here:", blk.get("guest_here") is True, "(speech layer paused)" if blk.get("guest_here") is True else "")
        return 0
    if arg not in ("on", "off"):
        print("usage: ingest.py guest on|off|status", file=sys.stderr)
        return 2
    blk["guest_here"] = arg == "on"
    atomic_write_json(path, raw)
    print(f"guest_here -> {blk['guest_here']}: speech layer {'paused' if blk['guest_here'] else 'resumed'} on the box; ambient keeps running")
    return 0


def main(argv):
    cmd = argv[0] if argv else "status"
    force = "--force" in argv
    cfg = load_cfg()
    if cmd == "simulate":
        simulate()
        return 0
    if cmd == "guest":
        return cmd_guest(argv[1] if len(argv) > 1 else "status")
    if cmd == "status":
        st = load_state(cfg["state_path"])
        print(json.dumps({k: st.get(k) for k in ("updated_human", "summary", "items", "counts")}, indent=1) if st else "no state yet")
        print("audio_enrich_enabled:", cfg["enabled"], "| speech_enabled:", cfg["speech_enabled"], "| guest_here:", cfg["guest_here"])
        return 0
    if cmd in ("once", "run"):
        if not cfg["enabled"] and not force:
            print("audio_enrich_enabled is false: not ingesting (use --force for a manual test)")
            return 2
        ing = Ingest(cfg)
        ing.save()   # state file exists from the start (empty weather until the first block arrives)
        while True:
            if ing.scan():
                ing.save()
            if cmd == "once":
                ing.save()
                return 0
            time.sleep(1.0)
            cfg2 = load_cfg()
            if not cfg2["enabled"] and not force:
                return 0
            if cfg2 != ing.cfg:
                ing.set_cfg(cfg2)
                ing.save()
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
