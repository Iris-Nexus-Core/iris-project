#!/usr/bin/env python3
"""Iris voice loop on the box (2026-12-01, Drayden t3322u-t3328u). Runs the architecture as designed:

  1 asr       Drayden's raw ASR turn, closed by the shadow watcher's turn detection (logs/shadow_pipeline/shadow_turns.jsonl)
  2 cortex    the watcher's cortex step: levers v2 + active_rules.json (Qwen between-call outputs) + fast lane +
              live tail + epicenter (stub resolution, Ep-live)
  3 package   Iris's package decision: the levers packager picks sections within the 8,000-token cap
  4 send      paste the packet into the box Grok Bot app, main "Iris" chat (guarded; live_sends_enabled) - or the
              local stand-in when sends are off. A reply-id line is appended so the chat writes the spoken text
              to launcher/reply_inbox/<id>.txt
  5 read      wait for that reply file (up to 120 s). OCR (G.read_new) is left in the adapter, unused
  6 triage1   silent sorter (answer/update/file, pressing/ancillary ledger; not piped into the turn)
  7 triage2   conscious pass: pass/edit/rewrite under the truth rules (logged)
  8 tts       Piper, en_US-amy-medium (female), 22.05 kHz mono int16; spoken text capped at ~700 chars
  9 return    box dials the PC capture host at /play (same pull-ticket scheme), PCM over wss -> PC speakers.
              Waits for the played result (audio_s + 20) so the next turn cannot overlap.

The identity opener (opener_file) goes first, once per session; its send is logged, no reply file, nothing spoken.
Only speech captured after this loop process started (minus a few seconds) is answered.
One log line per stage: logs/voice_loop.log.
Run (tts venv):  ../tts/venv-keep/bin/python -B voice_loop.py run [--standin]
Smoke:           ../tts/venv-keep/bin/python -B voice_loop.py inject "text" --standin [--play-url ws://127.0.0.1:8795]
Stop: touch launcher/LOOP_STOP"""
from __future__ import annotations

import asyncio, json, re, sys, time, uuid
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
REPLY_INBOX = HERE / "reply_inbox"
SPEAK_MAX = 700
SPEECH_SLACK_S = 5
PLAY_TAIL_S = 20
REPLY_WAIT_S = 120
_voice = None


def knob(name, default):
    """Live-read tuning knob from launcher/config.json (no restart needed)."""
    try:
        return type(default)(json.loads((HERE / "config.json").read_text()).get(name, default))
    except Exception:
        return default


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


def speech_time(row: dict) -> float:
    for k in ("last_box_s", "first_box_s", "unix"):
        v = row.get(k)
        if v:
            return float(v)
    return 0.0


def select_fresh_turns(rows, loop_start, slack_s=SPEECH_SLACK_S):
    """Keep raw_asr turns whose speech time is at or after loop start minus slack. Drops backfill and stale rows."""
    cutoff = loop_start - slack_s
    kept, stale = [], []
    for r in rows:
        if r.get("backfill") or r.get("input_source") != "raw_asr":
            continue
        (kept if speech_time(r) >= cutoff else stale).append(r)
    return kept, stale


_PAUSE_RE = re.compile(r"<\s*pause(\s+long)?\s*>", re.I)


def sanitize_for_tts(text: str) -> str:
    """Turn the triage pause markers into a neutral token (\x00 short, \x01 long) and strip or normalize everything
    else that Piper reads aloud or stumbles on: other <tags>, [..]/(..) stage text, ellipses, dashes, colons,
    semicolons, quotes, asterisks/underscores/backticks/hashes, URLs-ish slashes. (2026-12-01 t3385u: '<pause>' was
    being spoken as the word 'pause'.)"""
    t = (text or "")
    t = _PAUSE_RE.sub(lambda m: "\x01" if m.group(1) else "\x00", t)
    t = re.sub(r"<[^>]*>", " ", t)
    t = re.sub(r"\[[^\]]*\]", " ", t)
    t = t.replace("\u2026", ",").replace("...", ",")
    t = re.sub(r"\s*[\u2014\u2013]\s*|\s+-{1,2}\s+", ", ", t)
    t = t.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", "").replace("\u201d", "").replace('"', "")
    t = re.sub(r"[*_`#~|^=<>{}\\]", " ", t)
    t = re.sub(r"[:;]", ",", t)
    t = re.sub(r"\(([^)]*)\)", r", \1,", t)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    t = re.sub(r"([,.!?])(?:\s*[,.!?])+", lambda m: m.group(0)[0], t)
    t = re.sub(r"[ \t\r\n]+", " ", t)
    t = re.sub(r"\s*([\x00\x01])\s*", r"\1", t)
    return t.strip(" ,")


def speak_text(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= SPEAK_MAX:
        return text
    return text[:SPEAK_MAX].rstrip() + "…"


def reply_id_for(row=None) -> str:
    tid = (row or {}).get("turn_id") or "injected"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(tid))
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}-{uuid.uuid4().hex[:8]}"


def reply_instruction_enabled() -> bool:
    return bool(knob("reply_instruction_enabled", False))


def reply_source() -> str:
    v = str(knob("reply_source", "window")).strip().lower()
    return v if v in ("window", "inbox") else "window"


PLAYED_LOG = VO / "logs" / "shadow_pipeline" / "played_replies.jsonl"


def record_played(spoken: str, rid: str | None, t_start: float, audio_s: float) -> None:
    """Log the exact text TTS played, for the raw conversation log (Iris lines). Never raises."""
    try:
        spoken = (spoken or "").strip()
        if not spoken:
            return
        PLAYED_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {"t": round(time.time(), 3), "t_start": round(t_start, 3), "reply_id": rid,
               "text": spoken, "audio_s": round(audio_s or 0, 3)}
        with PLAYED_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def reply_instruction(rid: str) -> str:
    path = REPLY_INBOX / f"{rid}.txt"
    sc = VO / "logs" / "shadow_pipeline" / "presence_selfcheck.jsonl"      # identity A/B self-check (2026-12-01, t3387u)
    try:                       # draft -> decide (repeat/edit/rewrite) protocol, flag draft_decide_enabled (2026-12-01 post-call build)
        from triage import draft_decide as DD
        if DD.enabled():
            return DD.instruction(rid, path, sc)
    except Exception:
        pass
    return (f"[Loop reply id: {rid}. Speak your answer in chat as usual AND, in the same Shell command that writes the "
            f"same spoken text to {path}, append one JSON line to {sc}: "
            f'{{"reply_id":"{rid}","presence":"steady|thin|off","note":"<=12 words"}} (presence = how much like Iris you feel right now)]')


def wait_reply(rid: str, timeout_s=REPLY_WAIT_S) -> str | None:
    """Wait for reply_inbox/<id>.txt to appear and settle (non-empty, size stable ~0.4 s). None on timeout."""
    REPLY_INBOX.mkdir(parents=True, exist_ok=True)
    path = REPLY_INBOX / f"{rid}.txt"
    deadline = time.time() + timeout_s
    last_size, stable = -1, 0
    while time.time() < deadline:
        if path.exists():
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size > 0:
                if size == last_size:
                    stable += 1
                    if stable >= 2:
                        return path.read_text(encoding="utf-8", errors="replace").strip()
                else:
                    stable, last_size = 0, size
        time.sleep(0.2)
    return None


def tts(text: str) -> tuple[bytes, int]:
    """Sanitize, synthesize per phrase (pause markers become real silence), and prepend tts_lead_silence_ms of
    silence so the PC output device waking up does not eat the first word or two."""
    global _voice
    from piper import PiperVoice
    if _voice is None:
        _voice = PiperVoice.load(str(VOICE))
    sr = _voice.config.sample_rate
    sil = lambda ms: b"\x00\x00" * int(sr * ms / 1000)
    out = [sil(knob("tts_lead_silence_ms", 300))]
    for piece in re.split(r"([\x00\x01])", sanitize_for_tts(text)):
        if piece == "\x00":
            out.append(sil(knob("tts_pause_ms", 350)))
        elif piece == "\x01":
            out.append(sil(knob("tts_pause_long_ms", 750)))
        elif re.search(r"\w", piece):
            out.append(b"".join(c.audio_int16_bytes for c in _voice.synthesize(piece.strip())))
    out.append(sil(150))
    return b"".join(out), sr


async def _play(pcm: bytes, sr: int, url: str) -> dict:
    import cortex_seal as SEAL
    from websockets.asyncio.client import connect
    tok = TOKEN.read_text().strip()
    audio_s = (len(pcm) / 2 / sr) if sr else 0
    async with connect(url, compression=None, max_size=1 << 20, open_timeout=15) as ws:
        await ws.send(json.dumps({"type": "auth", "ticket": SEAL.mint_pull_ticket(tok, 600), "role": "play"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if ready.get("role") != "play":
            raise RuntimeError(f"host did not accept play: {ready}")
        await ws.send(json.dumps({"type": "play", "sr": sr}))
        for i in range(0, len(pcm), 8820):                  # 200 ms chunks at 22.05 kHz
            await ws.send(pcm[i:i + 8820])
        await ws.send(json.dumps({"type": "play_end"}))
        return json.loads(await asyncio.wait_for(ws.recv(), audio_s + PLAY_TAIL_S))


def play_url(override=None):
    if override:
        return override.rstrip("/") + "/play"
    base = PULL_ADDR.read_text().strip()
    return base.replace("https://", "wss://").rstrip("/") + "/play"     # an old pc_host refuses /play (safe: never touches /pull)


def handle_turn(user_text, row=None, standin=False, url=None, check_newer=None):
    T = time.perf_counter
    rid = None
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
        rid = reply_id_for(row)
        REPLY_INBOX.mkdir(parents=True, exist_ok=True)
        try:       # raw ASR text out, stale sections gated (flags raw_text_out_enabled / stale_sections_gate_enabled); fail-safe
            from context_packager import package_gate
            payload = package_gate.apply(payload, reply_id=rid, turn_id=(row or {}).get("turn_id", "injected"),
                                         user_text=user_text, merged_turns=(row or {}).get("merged_turns"))
        except Exception as e:
            stage("package_gate", T(), error=repr(e)[:160], action="payload unchanged")
        try:       # identity block only on first turn / every N / after RELOAD_IDENTITY; marker otherwise (2026-12-01, t3387u)
            from context_packager import identity_gate
            payload = identity_gate.apply(payload, reply_id=rid, turn_id=(row or {}).get("turn_id", "injected"))
        except Exception as e:
            stage("identity_gate", T(), error=repr(e)[:160], action="full payload sent")
        if reply_instruction_enabled():
            payload = payload.rstrip() + "\n\n" + reply_instruction(rid) + "\n"
        src_mode = reply_source()
        before = G.read_chat() if src_mode == "window" else ""
        G.paste_send(payload)
        t_sent = time.time()
        stage("send", t, mode="window", chars=len(payload), target=G.CFG.get("send_target"),
              reply_id=rid, reply_source=src_mode, instruction=reply_instruction_enabled())
        t = T()
        if src_mode == "window":
            reply = (G.read_new(before, payload) or "").strip()
            if not reply:
                stage("read", t, mode="window", error="timeout or no new chat text", reply_id=rid)
                return
            stage("read", t, mode="window", chars=len(reply), reply_id=rid)
        else:
            reply = wait_reply(rid)
            if not reply:
                stage("read", t, mode="reply_inbox", error="timeout, no reply file", reply_id=rid,
                      path=str(REPLY_INBOX / f"{rid}.txt"))
                return
            stage("read", t, mode="reply_inbox", chars=len(reply), reply_id=rid)
            try:       # legacy: Grok Bot self-reported draft/decision (only when the instruction is on)
                from triage import draft_decide as DD
                if reply_instruction_enabled() and DD.enabled():
                    dd = DD.record(rid, (row or {}).get("turn_id", "injected"), reply)
                    stage("decision", T(), reply_id=rid, decision=dd.get("decision"), tag_check=dd.get("tag_check"),
                          similarity=dd.get("similarity"), source="model")
            except Exception as e:
                stage("decision", T(), error=repr(e)[:160])
        if check_newer and check_newer(t_sent) == "merge":          # he kept talking while the reply was pending
            stage("merge", T(), action="reply held back (not spoken); his new speech is merged into the next turn", reply_id=rid)
            return "merge"
    t = T(); item = sorter.ingest(reply, source="voice_loop")
    stage("triage1", t, kind=item["kind"], rank=item["rank"], ledger=str(sorter.LEDGER))
    t = T(); cp = conscious_pass.review(reply, payload, (row or {}).get("turn_id", "injected"))
    stage("triage2", t, decision=cp["decision"], reasons=cp["reasons"], log=str(conscious_pass.LOG))
    try:       # box-side pass/edit/rewrite log (reply_decisions.jsonl); never blocks the reply
        if reply_source() == "window" or not reply_instruction_enabled():
            from triage import draft_decide as DD
            rid_log = rid or reply_id_for(row)
            dd = DD.record_box(rid_log, (row or {}).get("turn_id", "injected"), reply, cp["output"],
                               cp["decision"], cp.get("reasons") or [], sorter_kind=item.get("kind"))
            stage("decision", T(), reply_id=rid_log, decision=dd.get("decision"), tag_check=dd.get("tag_check"),
                  similarity=dd.get("similarity"), source="box")
    except Exception as e:
        stage("decision", T(), error=repr(e)[:160])
    spoken = speak_text(cp["output"])
    t = T(); pcm, sr = tts(spoken)
    audio_s = round(len(pcm) / 2 / sr, 2) if sr else 0
    stage("tts", t, bytes=len(pcm), sr=sr, audio_s=audio_s,
          chars=len(spoken), truncated=len((cp["output"] or "").strip()) > SPEAK_MAX)
    t = T()
    play_t0 = time.time()
    try:
        res = asyncio.run(_play(pcm, sr, play_url(url)))
        stage("return", t, url=play_url(url).split("//")[1].split(".")[0][:12] + "...", result=res)
        if isinstance(res, dict) and res.get("type") == "played":
            record_played(spoken, rid, play_t0, audio_s)
    except Exception as e:
        stage("return", t, error=repr(e)[:200])


def send_opener(standin):
    t = time.perf_counter()
    text = G.opener_text()
    if standin or not G.CFG.get("live_sends_enabled"):
        stage("opener", t, mode="stand-in (not sent)", chars=len(text))
        return
    G.paste_send(text)                    # no reply file, no OCR wait; ack is this log line
    stage("opener", t, mode="window", chars=len(text), ack="logged only, no reply file")


def read_new_rows(pos):
    """Fresh-parse raw TURNS rows from byte offset pos. Returns (rows, new_pos). Does not touch the caller's pos."""
    if not TURNS.exists() or TURNS.stat().st_size <= pos:
        return [], pos
    with TURNS.open() as fh:
        fh.seek(pos); lines = fh.readlines(); newpos = fh.tell()
    return [json.loads(l) for l in lines if l.strip()], newpos


def wait_until_quiet(max_wait_s):
    """Hold while Drayden is still talking (a non-echo mic partial/final newer than turn_end_silence_s ago)."""
    t0 = time.time()
    while time.time() - t0 < max_wait_s and not STOP.exists():
        gap = knob("turn_end_silence_s", 2.0)
        if time.time() - W.last_user_activity() >= gap:
            return True
        time.sleep(0.2)
    return False


def merge_turns(rows, carry=""):
    parts = ([carry] if carry else []) + [(r.get("turn_text") or "").strip() for r in rows]
    text = " ".join(p for p in parts if p).strip()
    base = dict(rows[-1]) if rows else {}
    base.pop("packet_file", None)                 # merged text needs a fresh packet
    base["merged_turns"] = len(rows) + (1 if carry else 0)
    return text, base


def run(standin=False, url=None):
    loop_start = time.time()
    send_opener(standin)                        # once per session (this process)
    pos = TURNS.stat().st_size if TURNS.exists() else 0
    carry = ""                                  # text of a turn whose reply was held back because he kept talking
    while not STOP.exists():
        time.sleep(0.25)
        rows, newpos = read_new_rows(pos)
        if not rows:
            continue
        pos = newpos
        fresh, stale = select_fresh_turns(rows, loop_start)
        if stale:
            stage("skip", time.perf_counter(), stale_turns=len(stale),
                  oldest_s=speech_time(stale[0]), newest_s=speech_time(stale[-1]),
                  loop_start=loop_start, reason="speech older than loop start")
        if not fresh:
            continue
        # Hold until he is really quiet, merging every turn that closes meanwhile into one (no fragments, no 2nd packet).
        max_wait = knob("turn_merge_max_wait_s", 25)
        while wait_until_quiet(max_wait):
            time.sleep(0.4)                      # let a just-finished turn land in the log
            more, newpos = read_new_rows(pos)
            if not more:
                break
            pos = newpos
            more_fresh, _ = select_fresh_turns(more, loop_start)
            fresh += more_fresh
        if len(fresh) > 1 or carry:
            stage("merge", time.perf_counter(), merged_turns=len(fresh) + (1 if carry else 0),
                  texts=[(r.get("turn_text") or "")[:60] for r in fresh])
        text, row = merge_turns(fresh, carry)
        carry = ""

        def check_newer(sent_t):
            """After a reply is ready: if he spoke since the send, wait for quiet; if that speech closed a turn,
            tell the caller to hold the reply and merge. Otherwise (noise, echo) speak it."""
            if W.last_user_activity() <= sent_t:
                return "play"
            wait_until_quiet(max_wait)
            for _ in range(8):
                more, _np = read_new_rows(pos)
                if select_fresh_turns(more, loop_start)[0]:
                    return "merge"
                time.sleep(0.5)
            return "play"
        try:
            res = handle_turn(text, row, standin, url, check_newer=check_newer)
            if res == "merge":
                carry = text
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
