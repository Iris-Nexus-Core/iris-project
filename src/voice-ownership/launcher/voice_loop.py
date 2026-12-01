#!/usr/bin/env python3
"""Iris voice loop on the box (2026-12-01, Drayden t3322u-t3328u). Runs the architecture as designed:

  1 asr       Drayden's raw ASR turn, closed by the shadow watcher's turn detection (logs/shadow_pipeline/shadow_turns.jsonl)
  2 cortex    the watcher's cortex step: levers v2 + active_rules.json (Qwen between-call outputs) + fast lane +
              live tail + epicenter (stub resolution, Ep-live)
  3 package   Iris's package decision: the levers packager picks sections within the 8,000-token cap
  4 send      paste the packet into the box Grok Bot app, main "Iris" chat (guarded; live_sends_enabled) - or the
              local stand-in when sends are off
  5 read      OCR read of the reply when it stops changing
  6 triage1   silent sorter (answer/update/file, pressing/ancillary ledger; not piped into the turn)
  7 triage2   conscious pass: pass/edit/rewrite under the truth rules (logged)
  8 tts       Piper, en_US-amy-medium (female), 22.05 kHz mono int16
  9 return    box dials the PC capture host at /play (same pull-ticket scheme), PCM over wss -> PC speakers

The identity opener (opener_file) goes first, once per session. One log line per stage: logs/voice_loop.log.
Run (tts venv):  ../tts/venv-keep/bin/python -B voice_loop.py run [--standin]
Smoke:           ../tts/venv-keep/bin/python -B voice_loop.py inject "text" --standin [--play-url ws://127.0.0.1:8795]
Stop: touch launcher/LOOP_STOP"""
from __future__ import annotations

import asyncio, json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
VO = HERE.parent
ROOT = VO.parents[1]
sys.path[:0] = [str(VO), str(HERE), str(ROOT / "jobs" / "audio-cortex")]
import grokbot_window as G                                   # noqa: E402
from shadow_pipeline import shadow_watcher as W              # noqa: E402
from triage import sorter, conscious_pass                    # noqa: E402

TURNS = VO / "logs" / "shadow_pipeline" / "shadow_turns.jsonl"
LOG = HERE / "logs" / "voice_loop.log"
STOP = HERE / "LOOP_STOP"
VOICE = VO / "tts" / "voices" / "en_US-amy-medium.onnx"
TOKEN = ROOT / "jobs" / "audio-enrich" / "secrets" / "features_token.txt"
PULL_ADDR = Path("/dev/shm/iris-audio/pull_address.txt")
_voice = None


def stage(name, t0, **kw):
    ms = round((time.perf_counter() - t0) * 1000)
    line = f"{time.strftime('%Y-%m-%d %I:%M:%S %p MST')} stage={name} ms={ms} " + json.dumps(kw, default=str)[:600]
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as fh:
        fh.write(line + "\n")
    print(line, flush=True)
    return ms


def active_rules_version():
    try:
        return json.loads((VO / "live_cortex" / "adjustments" / "active_rules.json").read_text()).get("version")
    except Exception:
        return None


def standin_reply(user_text: str) -> str:
    return f"I heard you say: {user_text.strip()[:160]}. The loop is working end to end."


def tts(text: str) -> tuple[bytes, int]:
    global _voice
    from piper import PiperVoice
    if _voice is None:
        _voice = PiperVoice.load(str(VOICE))
    return b"".join(c.audio_int16_bytes for c in _voice.synthesize(text)), _voice.config.sample_rate


async def _play(pcm: bytes, sr: int, url: str) -> dict:
    import cortex_seal as SEAL
    from websockets.asyncio.client import connect
    tok = TOKEN.read_text().strip()
    async with connect(url, compression=None, max_size=1 << 20, open_timeout=15) as ws:
        await ws.send(json.dumps({"type": "auth", "ticket": SEAL.mint_pull_ticket(tok, 600), "role": "play"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if ready.get("role") != "play":
            raise RuntimeError(f"host did not accept play: {ready}")
        await ws.send(json.dumps({"type": "play", "sr": sr}))
        for i in range(0, len(pcm), 8820):                  # 200 ms chunks at 22.05 kHz
            await ws.send(pcm[i:i + 8820])
        await ws.send(json.dumps({"type": "play_end"}))
        return json.loads(await asyncio.wait_for(ws.recv(), 30))


def play_url(override=None):
    if override:
        return override.rstrip("/") + "/play"
    base = PULL_ADDR.read_text().strip()
    return base.replace("https://", "wss://").rstrip("/") + "/play"     # an old pc_host refuses /play (safe: never touches /pull)


def handle_turn(user_text, row=None, standin=False, url=None):
    T = time.perf_counter
    t = T()
    stage("asr", t, text=user_text[:120], source=(row or {}).get("input_source", "injected"),
          closed_by=(row or {}).get("closed_by", "injected"), turn_id=(row or {}).get("turn_id"))
    t = T()
    if row and row.get("packet_file") and Path(row["packet_file"]).exists():
        payload, rep = Path(row["packet_file"]).read_text(), row        # the watcher already ran cortex + package
    else:
        live = {"ask_t": time.time(), "call_start": None, "speech": [], "items": []}
        try:
            from context_packager import live_context as LC
            raw = LC.RawSpeechLog(VO / "logs" / "shadow_pipeline" / "raw_speech.jsonl")
            live["speech"] = raw.lines(time.time() - 3 * 3600, time.time())
            day = time.strftime("%Y-%m-%d")
            live["items"] = LC.load_live_items([day])
        except Exception:
            pass
        pkt, rep = W.build_shadow_packet(user_text, live=live)
        payload = pkt.payload
    fl = rep.get("fast_lane") or {}
    stage("cortex", t, levers_profile=rep.get("profile") or "v2", active_rules_version=active_rules_version(),
          fast_lane_hits=len(fl.get("hits") or []), fast_lane_miss=fl.get("miss_reason"),
          live_context={k: v for k, v in (rep.get("live_context") or {}).items() if k != "speech"})
    t = T()
    stage("package", t, tokens=rep.get("packet_tokens"), cap=rep.get("cap_tokens"),
          sections=list((rep.get("sections") or {}).keys()), dropped=rep.get("dropped"))
    t = T()
    if standin or not G.CFG.get("live_sends_enabled"):
        stage("send", t, mode="stand-in (live_sends_enabled false; nothing pasted)", chars=len(payload), target=G.CFG.get("send_target"))
        t = T(); reply = standin_reply(user_text)
        stage("read", t, mode="stand-in", chars=len(reply))
    else:
        before = G.read_chat()
        G.paste_send(payload)
        stage("send", t, mode="window", chars=len(payload), target=G.CFG.get("send_target"))
        t = T(); reply = G.read_new(before, payload)
        stage("read", t, mode="ocr", chars=len(reply))
    t = T(); item = sorter.ingest(reply, source="voice_loop")
    stage("triage1", t, kind=item["kind"], rank=item["rank"], ledger=str(sorter.LEDGER))
    t = T(); cp = conscious_pass.review(reply, payload, (row or {}).get("turn_id", "injected"))
    stage("triage2", t, decision=cp["decision"], reasons=cp["reasons"], log=str(conscious_pass.LOG))
    t = T(); pcm, sr = tts(cp["output"])
    stage("tts", t, bytes=len(pcm), sr=sr, audio_s=round(len(pcm) / 2 / sr, 2))
    t = T()
    try:
        res = asyncio.run(_play(pcm, sr, play_url(url)))
        stage("return", t, url=play_url(url).split("//")[1].split(".")[0][:12] + "...", result=res)
    except Exception as e:
        stage("return", t, error=repr(e)[:200])


def send_opener(standin):
    t = time.perf_counter()
    text = G.opener_text()
    if standin or not G.CFG.get("live_sends_enabled"):
        stage("opener", t, mode="stand-in (not sent)", chars=len(text))
        return
    before = G.read_chat(); G.paste_send(text); ack = G.read_new(before, text)
    stage("opener", t, mode="window", chars=len(text), ack=ack[:80])


def run(standin=False, url=None):
    send_opener(standin)                        # once per session (this process)
    pos = TURNS.stat().st_size if TURNS.exists() else 0
    while not STOP.exists():
        time.sleep(0.25)
        if not TURNS.exists() or TURNS.stat().st_size <= pos:
            continue
        with TURNS.open() as fh:
            fh.seek(pos); lines = fh.readlines(); pos = fh.tell()
        rows = [json.loads(l) for l in lines if l.strip()]
        rows = [r for r in rows if not r.get("backfill") and r.get("input_source") == "raw_asr"]
        if not rows:
            continue
        if len(rows) > 1:
            stage("skip", time.perf_counter(), dropped_older_turns=len(rows) - 1)
        r = rows[-1]                            # stay current: answer the newest closed turn
        try:
            handle_turn(r.get("turn_text") or "", r, standin, url)
        except Exception as e:
            stage("error", time.perf_counter(), error=repr(e)[:300])


if __name__ == "__main__":
    a = sys.argv[1:]
    standin = "--standin" in a
    url = a[a.index("--play-url") + 1] if "--play-url" in a else None
    if a and a[0] == "inject":
        send_opener(standin); handle_turn(a[1], None, standin, url)
    elif a and a[0] == "run":
        run(standin, url)
    else:
        print(__doc__)
