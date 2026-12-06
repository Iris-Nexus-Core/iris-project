"""Pick the ONE file that is Drayden's words (2026-12-03 ~6:10 PM MST, PC text channel build).

config/mic_text_source.json  source = "box_asr" (default, words.jsonl) | "pc_text" (words_pc.jsonl).
Never returns both. Consumers (voice loop, last_user_activity) only switch to pc_text when a shadow watcher running
this code has written an acknowledgement for pc_text and is alive, so the watcher's turns and the voice loop's
unswept speech always come from the same file. Any error -> box_asr (the behaviour before this module existed).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = Path(os.environ.get("IRIS_MIC_SOURCE_CONFIG") or ROOT / "config" / "mic_text_source.json")
ACK = Path(os.environ.get("IRIS_MIC_SOURCE_ACK") or Path(__file__).resolve().parents[1] / "logs" / "shadow_pipeline" / "mic_source_active.json")
BOX, PC = "box_asr", "pc_text"
FILES = {BOX: "words.jsonl", PC: "words_pc.jsonl"}
ACK_FRESH_S = 60.0
_last_ack = {"src": None, "t": 0.0}


def configured() -> str:
    try:
        return PC if json.loads(CONFIG.read_text()).get("source") == PC else BOX
    except Exception:
        return BOX


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def acked() -> str:
    try:
        a = json.loads(ACK.read_text())
        if a.get("source") == PC and _alive(a.get("pid")) and time.time() - float(a.get("t") or 0) <= ACK_FRESH_S:
            return PC
    except Exception:
        pass
    return BOX


def watcher_source() -> str:
    """Called by the shadow watcher each step: follows the config and records what it uses (rewritten on change or
    every 20 s, so the ack stays fresh while the watcher lives)."""
    src = configured()
    now = time.time()
    if src != _last_ack["src"] or now - _last_ack["t"] > 20:
        try:
            ACK.parent.mkdir(parents=True, exist_ok=True)
            tmp = ACK.with_suffix(".tmp")
            tmp.write_text(json.dumps({"source": src, "pid": os.getpid(), "t": now}))
            os.replace(tmp, ACK)
            _last_ack.update(src=src, t=now)
        except OSError:
            pass
    return src


def consumer_source() -> str:
    return PC if configured() == PC and acked() == PC else BOX


def path(shm: Path, source: str) -> Path:
    return Path(shm) / FILES.get(source, FILES[BOX])
