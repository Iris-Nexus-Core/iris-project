"""Thinking-box hook for audio enrichment (box side). Called from Box.write_snapshot() when wired.

Built 2026-11-24 (about 11:28 PM MST), voice call 8d6121ae.
merge(triage_result, cfg_path, top_n) returns the triage result to put in the perception snapshot:
  * audio_enrich_enabled false / config missing / any error  -> the SAME object back, untouched (no-op).
  * enabled -> a COPY with "ambient" (weather summary + notices) and the ambient items merged into "relevant" by score.
    Weather sits at a low score (0.05 by default) so it usually stays below the turn items; a notice gets a boost
    (+0.6) that decays with a 90 s half-life after it ends. Stale state (no block for stale_seconds) adds nothing.
Never mutates the box's own triage.result, so the THOUGHT/model path never sees ambient items (and model calls are OFF).
Reads one small JSON file, cached by mtime; no audio, no network, no model.
"""
import json
import os
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
_cache = {"cfg": (None, None), "state": (None, None, None)}


def _cfg(cfg_path):
    try:
        m = os.stat(cfg_path).st_mtime_ns
    except OSError:
        return None
    if _cache["cfg"][0] != (str(cfg_path), m):
        try:
            blk = json.loads(Path(cfg_path).read_text(encoding="utf-8")).get("audio_enrich") or {}
        except (OSError, ValueError):
            blk = {}
        _cache["cfg"] = ((str(cfg_path), m), blk)
    return _cache["cfg"][1]


def _state(path):
    try:
        m = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if _cache["state"][0] != (str(path), m):
        try:
            st = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _cache["state"][1]
        _cache["state"] = ((str(path), m), st, None)
    return _cache["state"][1]


SHM = Path(os.environ.get("IRIS_AUDIO_SHM", "/dev/shm/iris-audio"))


def audio_section(blk, now, max_age=2.0):
    """The 'audio' stream (compressed-audio door, decoded by audio_receiver.py): the last 3 s of 30 Hz beats
    [t_capture, level_dbfs, speech, f0_hz] from RAM (/dev/shm). No samples. None when off, paused or stale."""
    if blk.get("audio_stream_enabled") is not True:
        return None
    try:
        b = json.loads((SHM / "beats.json").read_text())
    except (OSError, ValueError):
        return {"state": "no beats source (PC feature stream retired 2026-11-27; the browser page sends PCM only)"}
    if blk.get("guest_here") is True or b.get("paused"):
        return {"state": "paused (Guest's here)"}
    if now - float(b.get("written") or 0) > max_age:
        return {"state": "stale"}
    return {"state": "live", "fields": b.get("fields"), "beats": b.get("beats", [])[-90:],
            "note": "t_capture is PC capture epoch time; align with turn 't' (see receiver status for clock offset)"}


def merge(tr, cfg_path, top_n=10, now=None):
    try:
        blk = _cfg(cfg_path)
        if not blk or blk.get("audio_enrich_enabled") is not True:
            return tr
        now = now or time.time()
        aud = audio_section(blk, now)
        st = _state(blk.get("state_path") or HERE / "state" / "ambient_state.json")
        if not st:
            if aud is None:
                return tr
            out = dict(tr or {"thread_terms": []})
            out["audio"] = aud
            return out
        stale = now - float(st.get("updated_at") or 0) > float(blk.get("stale_seconds", 120))
        out = dict(tr or {"thread_terms": []})
        out["ambient"] = {"summary": st.get("summary"), "stale": stale, "updated": st.get("updated_human"),
                          "items": [] if stale else st.get("items", []),
                          "speech_recent": (st.get("speech_recent") or [])[-3:] if (blk.get("speech_enabled") is True and blk.get("guest_here") is not True) else [],
                          "guest_here": blk.get("guest_here") is True}
        if not stale:
            orig = list(out.get("relevant") or [])
            rel = orig + [dict(i) for i in st.get("items", [])]
            rel.sort(key=lambda r: -float(r.get("score") or 0))   # stable: ties keep triage's order
            out["relevant"] = rel[:max(int(top_n), len(orig), 1)]
        if aud is not None:
            out["audio"] = aud
        return out
    except Exception:
        return tr   # the heartbeat must never die because of this hook
