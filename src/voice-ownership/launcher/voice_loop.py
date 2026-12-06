#!/usr/bin/env python3
"""Iris voice loop on the box (2026-12-01, Drayden t3322u-t3328u). Runs the architecture as designed:

  1 asr       Drayden's raw ASR turn, closed by the shadow watcher's turn detection (logs/shadow_pipeline/shadow_turns.jsonl)
  2 cortex    the watcher's cortex step: levers v2 + active_rules.json (Qwen between-call outputs) + fast lane +
              live tail + epicenter (stub resolution, Ep-live)
  3 package   Iris's package decision: the levers packager picks sections within the 8,000-token cap
  4 send      paste the packet into the box Grok Bot app, main "Iris" chat (guarded; live_sends_enabled) - or the
              local stand-in when sends are off
  5 read      G.read_new on the chat window (assistant bubble only, packet text dropped); or the reply inbox if
              reply_source is inbox
  6 triage1   silent sorter (answer/update/file, pressing/ancillary ledger; not piped into the turn)
  7 triage2   conscious pass: pass/edit/rewrite under the truth rules, logged to reply_decisions.jsonl
  8 tts       Piper, en_US-amy-medium (female), 22.05 kHz mono int16; speaks ONLY the curated conscious_pass
              output. If review fails or returns nothing, no audio; a "[NOT SPOKEN - review failed]" line is
              pasted into the chat. Spoken text capped at ~700 chars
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
MAX_CARRY_FAILS = 5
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


NOT_SPOKEN_MARK = "[NOT SPOKEN - review failed]"


def curated_output(cp) -> tuple[str, str]:
    """Return (curated_text, failure_reason). failure_reason is set when TTS must stay silent."""
    if not isinstance(cp, dict):
        return "", "review returned nothing"
    reasons = " ".join(str(r) for r in (cp.get("reasons") or []))
    if "pass on error" in reasons:
        return "", "review failed"
    out = (cp.get("output") or "").strip()
    if not out:
        return "", "review returned nothing"
    if G.looks_like_packet(out):
        return "", "curated output looked like packet text"
    return out, ""


def mark_not_spoken(rid, reason: str, raw: str = "") -> None:
    """Speak nothing. Paste a one-line marker into the Iris chat so Drayden sees the failure immediately.

    Safer and simpler than deferring a notice to the next packet: no wait for the next turn, no dependence
    on chat-Iris posting the note, and the marker is a user bubble so the assistant-only reader will not
    speak it. The assistant reply (if any) is already visible in the window. Never pastes the raw body
    (it may be packet text). Paste failures are logged; they do not trigger a retry or any audio.
    """
    try:
        if G.CFG.get("live_sends_enabled"):
            G.paste_send(NOT_SPOKEN_MARK)
            stage("not_spoken_mark", time.perf_counter(), reply_id=rid, pasted=True, mark=NOT_SPOKEN_MARK)
        else:
            stage("not_spoken_mark", time.perf_counter(), reply_id=rid, pasted=False, reason="live_sends_enabled false")
    except Exception as e:
        stage("not_spoken_mark", time.perf_counter(), reply_id=rid, pasted=False, error=repr(e)[:160])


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


def handle_turn(user_text, row=None, standin=False, url=None, check_newer=None, state=None):
    """Returns "merge" (reply held back, his new speech merges in), "retry" (api_loop path only: nothing was written, his
    words must be kept and retried on the next cycle), or None. `state` (optional dict): state["written"] is set True once
    the packet write is confirmed; run() uses it so an exception AFTER the write never re-sends words the packet holds."""
    T = time.perf_counter
    rid = None
    api_mode = False                  # True only on the api_loop path (deferred packet write + word retry)
    state = state if state is not None else {}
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
        from context_packager import api_loop as AL      # 2026-12-03: packet_send_profile=api_loop (not selected by default)
        if AL.selected():
            t = T(); t_sent = time.time()
            api_mode = True
            # 2026-12-03 ~5:45 PM MST: the packet write is deferred until the text to be spoken is known (see commit_cycle below).
            res = AL.cycle(user_text, defer_write=True)  # complete messages list via adapter.get_transport(); logs request; NO packet write yet
            if res.get("packet_read") is False:
                halt = (res.get("halt") or "The packet was not read.").strip()
                stage("read", t, mode="api_loop", error="packet was not read", reason=res.get("reason"),
                      reply_id=rid, action="no paste; no model reply; speaking the halt only")
                spoken = speak_text(halt)
                if not (spoken or "").strip():
                    return "retry"
                pcm, sr = tts(spoken)
                audio_s = round(len(pcm) / 2 / sr, 2) if sr else 0
                stage("tts", t, bytes=len(pcm), sr=sr, audio_s=audio_s, chars=len(spoken), halt=True)
                t = T()
                try:
                    play_res = asyncio.run(_play(pcm, sr, play_url(url)))
                    stage("return", t, result=play_res, halt=True)
                except Exception as e:
                    stage("return", t, error=repr(e)[:200], halt=True)
                return "retry"                           # nothing was sent or written: keep his words for the next cycle
            payload, reply = res.get("rendered") or "", (res.get("reply") or "").strip()
            if not reply:                                # transport failed / header refused / empty: no send is claimed
                stage("read", t, mode="api_loop", error=res.get("error") or "no reply", reply_id=rid,
                      send_confirmed=False, action="nothing written; his words kept for the next cycle")
                return "retry"
            stage("send", t, mode="api_loop:" + AL.transport_name(), chars=len(payload), target=G.CFG.get("send_target"),
                  reply_id=rid, cycle=res.get("cycle"), send_confirmed=True)
            t = T()
            stage("read", t, mode="api_loop", chars=len(reply), reply_id=rid)
            if check_newer and check_newer(t_sent) == "merge":
                stage("merge", T(), action="reply held back (not spoken); his new speech is merged into the next turn", reply_id=rid)
                return "merge"
        else:
            try:       # raw ASR text out, stale sections gated (flags raw_text_out_enabled / stale_sections_gate_enabled); fail-safe
                from context_packager import package_gate
                payload = package_gate.apply(payload, reply_id=rid, turn_id=(row or {}).get("turn_id", "injected"),
                                             user_text=user_text, merged_turns=(row or {}).get("merged_turns"))
            except Exception as e:
                stage("package_gate", T(), error=repr(e)[:160], action="payload unchanged")
            try:       # identity block only on first turn / every N / after RELOAD_IDENTITY; marker otherwise (2026-12-01, t3387u)
                from context_packager import package_gate as _pg
                if getattr(_pg, "is_minimal_packet", lambda _p: False)(payload):
                    pass   # later-turn thin packet (packet_send_profile=minimal); identity went out on this call's first turn
                else:
                    from context_packager import identity_gate
                    payload = identity_gate.apply(payload, reply_id=rid, turn_id=(row or {}).get("turn_id", "injected"))
            except Exception as e:
                stage("identity_gate", T(), error=repr(e)[:160], action="full payload sent")
            try:       # packet_send_profile=api or api_trim: paste to_api_messages() (system / context / user); no-op otherwise
                from context_packager import package_gate as _pg
                payload = getattr(_pg, "render_send", lambda _p: _p)(payload)
            except Exception as e:
                stage("api_render", T(), error=repr(e)[:160], action="payload unchanged")
            if reply_instruction_enabled():
                payload = payload.rstrip() + "\n\n" + reply_instruction(rid) + "\n"
            src_mode = reply_source()
            before = G.read_assistant() if src_mode == "window" else ""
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
    rid_log = (rid if "rid" in locals() and rid else None) or reply_id_for(row)
    t = T()
    try:
        cp = conscious_pass.review(reply, payload, (row or {}).get("turn_id", "injected"))
        stage("triage2", t, decision=cp.get("decision"), reasons=cp.get("reasons"), log=str(conscious_pass.LOG))
    except Exception as e:
        stage("triage2", t, error=repr(e)[:160])
        mark_not_spoken(rid_log, "review raised " + repr(e)[:120], raw=reply)
        return "retry" if api_mode else None
    curated, why_fail = curated_output(cp)
    try:       # box-side pass/edit/rewrite log (reply_decisions.jsonl); also records a failed review (final empty)
        if reply_source() == "window" or not reply_instruction_enabled():
            from triage import draft_decide as DD
            dd = DD.record_box(rid_log, (row or {}).get("turn_id", "injected"), reply, curated,
                               "error" if why_fail else cp.get("decision"),
                               ([why_fail] if why_fail else (cp.get("reasons") or [])),
                               sorter_kind=item.get("kind"))
            stage("decision", T(), reply_id=rid_log, decision=dd.get("decision"), tag_check=dd.get("tag_check"),
                  similarity=dd.get("similarity"), source="box", not_spoken=bool(why_fail))
    except Exception as e:
        stage("decision", T(), error=repr(e)[:160], not_spoken=bool(why_fail))
    if why_fail:
        mark_not_spoken(rid_log, why_fail, raw=reply)
        return "retry" if api_mode else None
    if check_newer and check_newer(t_sent if "t_sent" in locals() else time.time()) == "merge":
        stage("merge", T(), action="reply held back (not spoken); his new speech is merged into the next turn",
              reply_id=rid_log, when="before_tts")
        return "merge"
    spoken = speak_text(curated)       # curated only; never the raw window text
    if not (spoken or "").strip():
        mark_not_spoken(rid_log, "empty after speak_text", raw=reply)
        return "retry" if api_mode else None
    if api_mode:
        # Packet write happens HERE: after review and the hold-back checks, before TTS, with exactly the text that will be
        # spoken (sanitized the way TTS will say it; pause markers become spaces). If the checksum guard skips the write,
        # nothing is spoken and his words are kept for the next cycle. If TTS/play does not complete after this point the write stands
        # (words are not retried) and mark_unconfirmed flags that same cycle's packet below.
        packet_text = " ".join(re.sub(r"[\x00\x01]", " ", sanitize_for_tts(spoken)).split()) or spoken
        cw = AL.commit_cycle(res, packet_text)
        stage("write", T(), written=cw.get("state_written"), reason=cw.get("reason"), cycle=res.get("cycle"))
        if not cw.get("state_written"):
            return "retry"
        state["written"] = True
    confirmed, why = False, "play not attempted"
    try:
        t = T(); pcm, sr = tts(spoken)
        audio_s = round(len(pcm) / 2 / sr, 2) if sr else 0
        stage("tts", t, bytes=len(pcm), sr=sr, audio_s=audio_s,
              chars=len(spoken), truncated=len((curated or "").strip()) > SPEAK_MAX)
    except Exception as e:
        stage("tts", T(), error=repr(e)[:200])
        why = "tts failed: " + repr(e)[:100]
        if not api_mode:
            raise
    else:
        t = T()
        play_t0 = time.time()
        try:
            pres = asyncio.run(_play(pcm, sr, play_url(url)))
            stage("return", t, url=play_url(url).split("//")[1].split(".")[0][:12] + "...", result=pres)
            confirmed, why = play_confirmed(pres, len(pcm))
            if isinstance(pres, dict) and pres.get("type") == "played":
                record_played(spoken, rid, play_t0, audio_s)
        except Exception as e:
            stage("return", t, error=repr(e)[:200])
            why = "play failed: " + repr(e)[:100]
    if api_mode:
        # Playback confirmation: the packet was written before audio (the text that was to be spoken). If the observable
        # play result is not a clean completion, mark that same cycle's packet unconfirmed (words kept), via the checksum guard.
        if confirmed:
            stage("playback", T(), confirmed=True, detail=why)
        else:
            mu = AL.mark_unconfirmed(res, why)
            stage("playback", T(), confirmed=False, reason=why, marked=mu.get("marked"), mark_reason=mu.get("reason"))


def play_confirmed(pres, nbytes) -> tuple[bool, str]:
    """What the code can observe, no more: the PC host answered {"type":"played"} for this play, with device "default"
    (a real output stream; "none (counted only)" means nothing was played) and a byte count equal to the PCM sent.
    It does NOT know that the speaker was audible, unmuted, or that the last buffered audio finished sounding."""
    if not isinstance(pres, dict) or pres.get("type") != "played":
        return False, f"host did not report played: {str(pres)[:80]}"
    if pres.get("device") != "default":
        return False, f"no output device used: {pres.get('device')!r}"
    if int(pres.get("bytes") or -1) != int(nbytes):
        return False, f"host counted {pres.get('bytes')} bytes, sent {nbytes}"
    return True, "host reported played on the default device, all bytes written"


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


def _norm_txt(s):
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _already_has(piece, text):
    a, b = _norm_txt(piece), _norm_txt(text)
    return bool(a and b and (a in b or b in a))


def _load_word_events(path):
    out = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for ln in raw.splitlines():
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out


def unswept_mic_speech(after_s, already="", events=None, iris_events=None):
    """Non-echo mic finals (and a trailing complete partial) with box_unix_s > after_s.

    Used at dispatch so speech the watcher has not yet closed into a turn is still folded
    in, and again before TTS so a just-finished segment cannot sit queued until after play.
    Pass events/iris_events to replay a words.jsonl slice; otherwise read the live files.
    Returns (texts, last_box_s).
    """
    from context_packager import echo_guard as EG
    mic = list(events) if events is not None else _load_word_events(W.WORDS)
    iris = list(iris_events) if iris_events is not None else _load_word_events(W.WORDS_IRIS)
    try:
        wins = EG.playback_windows() if events is None else []
    except Exception:
        wins = []
    iris_pairs = [(float(r.get("box_unix_s") or 0), r.get("text") or "")
                  for r in iris if (r.get("text") or "").strip()]

    def keep(r):
        txt = (r.get("text") or "").strip()
        t = float(r.get("box_unix_s") or 0)
        if not txt or t <= after_s:
            return False
        try:
            return not EG.is_echo(t, txt, iris_pairs, wins)
        except Exception:
            return True

    finals = [r for r in mic if r.get("kind") == "final" and keep(r)]
    # echo_guard.filter_finals blanks echo; keep() already dropped those when events is live
    texts, last_s = [], after_s
    covered = already or ""
    for r in sorted(finals, key=lambda x: float(x.get("box_unix_s") or 0)):
        txt = (r.get("text") or "").strip()
        if _already_has(txt, covered):
            last_s = max(last_s, float(r.get("box_unix_s") or 0))
            continue
        texts.append(txt)
        covered = (covered + " " + txt).strip()
        last_s = max(last_s, float(r.get("box_unix_s") or 0))
    partials = [r for r in mic if r.get("kind") == "partial" and keep(r)
                and float(r.get("box_unix_s") or 0) > last_s]
    if partials:
        r = max(partials, key=lambda x: float(x.get("box_unix_s") or 0))
        txt = (r.get("text") or "").strip()
        if txt and not _already_has(txt, covered):
            texts.append(txt)
            last_s = max(last_s, float(r.get("box_unix_s") or 0))
    return texts, last_s


def fold_unswept(text, after_s, events=None, iris_events=None):
    """Append unswept mic speech to text. Returns (text, last_box_s, added_texts)."""
    added, last_s = unswept_mic_speech(after_s, already=text, events=events, iris_events=iris_events)
    if not added:
        return text, last_s, added
    return (text + " " + " ".join(added)).strip(), last_s, added


def run(standin=False, url=None):
    loop_start = time.time()
    send_opener(standin)                        # once per session (this process)
    pos = TURNS.stat().st_size if TURNS.exists() else 0
    carry = ""                                  # text of a turn whose reply was held back because he kept talking, or that failed before the packet write
    fails = 0                                   # consecutive failed cycles whose words are being carried
    included_through = 0.0                      # last box_unix_s already in a dispatched or carried turn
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
        fresh = [r for r in fresh if speech_time(r) > included_through]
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
            fresh += [r for r in more_fresh if speech_time(r) > included_through]
        if len(fresh) > 1 or carry:
            stage("merge", time.perf_counter(), merged_turns=len(fresh) + (1 if carry else 0),
                  texts=[(r.get("turn_text") or "")[:60] for r in fresh])
        text, row = merge_turns(fresh, carry)
        carry = ""
        # Fold in every finished mic final / trailing partial up to this moment, not just watcher-closed turns.
        after = max(included_through, max((speech_time(r) for r in fresh), default=0.0))
        text, extra_s, added = fold_unswept(text, after)
        if added:
            row = dict(row or {})
            row.pop("packet_file", None)         # folded text needs a fresh packet
            row["last_box_s"] = max(speech_time(row) if row else 0.0, extra_s)
            row["merged_turns"] = (row.get("merged_turns") or len(fresh)) + len(added)
            stage("merge", time.perf_counter(), action="folded unswept mic speech at dispatch",
                  added=len(added), texts=[t[:60] for t in added], last_box_s=extra_s)
        included_through = max(included_through, speech_time(row) if row else 0.0, extra_s)

        def speech_pending():
            """True if a not-yet-consumed closed turn or unswept mic speech exists after included_through."""
            more, _ = read_new_rows(pos)
            if any(speech_time(r) > included_through for r in select_fresh_turns(more, loop_start)[0]):
                return True
            texts, _last = unswept_mic_speech(included_through, already=text)
            return bool(texts)

        def check_newer(sent_t):
            """Hold and merge if he has finished speech not already in this turn: speech that ended
            before the send but was not folded in, or speech that finishes while the reply is generated
            (before TTS). A just-finished segment must not sit queued until after playback."""
            if W.last_user_activity() <= sent_t and not speech_pending():
                return "play"
            wait_until_quiet(max_wait)
            time.sleep(0.4)
            if speech_pending():
                return "merge"
            for _ in range(8):
                if speech_pending():
                    return "merge"
                time.sleep(0.5)
            return "play"
        hstate = {}
        try:
            res = handle_turn(text, row, standin, url, check_newer=check_newer, state=hstate)
            if res == "merge":
                carry = text
                fails = 0
            elif res == "retry":
                carry, fails = text, fails + 1
            else:
                fails = 0
        except Exception as e:
            stage("error", time.perf_counter(), error=repr(e)[:300], packet_written=bool(hstate.get("written")))
            if not hstate.get("written"):           # failed before the packet write: keep his words
                carry, fails = text, fails + 1
        if carry and fails > MAX_CARRY_FAILS:
            stage("retry_dropped", time.perf_counter(), fails=fails, chars=len(carry),
                  action=f"words dropped after {fails} failed cycles in a row")
            carry, fails = "", 0
        elif carry and fails:
            stage("retry_held", time.perf_counter(), fails=fails, chars=len(carry),
                  action="words kept; they are sent again, once, with his next speech")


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
