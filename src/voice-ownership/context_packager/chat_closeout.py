#!/usr/bin/env python3
"""chat_closeout: carry typed chat into THIS Iris's Awareness Core chain (2026-12-05 ~2:35 PM MST, Drayden t4110u).

Spec: /workspace/iris/research/Chat_Into_Chain_Final_Sketch_2026-12-05.md (settled with Drayden, t4094u-t4110u).
Procedure for Iris: context_packager/CHAT_CLOSEOUT_README.md.

What it does (stdlib, no model, no network, no background process, no schedule, no tick):
  * archive  : every carried chat stretch is saved WORD FOR WORD, both sides (Drayden's messages and Iris's
               replies are equally important, t4109u), with time / address / speaker, under
               ai-memory/chat_archive/stretches/<id>.jsonl (+ <id>.meta.json). The chain entry points to that range.
  * bookmark : chat_archive/bookmark.json holds the last chat message carried INTO THE CHAIN, per source.
               A message whose key (source + address) is already archived is never imported again. Nothing is ever
               dropped because its words match something else: same words at a different time = a separate moment.
  * closeout : Iris runs it on demand ("close out chat") or as catch-up at an opening. It archives what is new, then
               commits through awareness_core_chat.commit (unchanged rule: received this turn, sha matches, no live
               call). One commit per run; every pending stretch is its own entry inside the `chat_carry` layer.
  * live call: if a live call holds the chain (awareness_core_chat.lock() OR an armed app-voice hold), nothing is
               committed. The stretch is archived as queued_live_call (with the lock reason) and stays past the
               bookmark; the call's own close-out goes first; the next catch-up commits it as its own entry, its
               message times showing it ran alongside the call.
  * side     : --stream side archives a non-holder instance's chat as awaiting_merge (labeled side stream). `merge`
               is the deliberate step that commits it, with seams (disagreements) recorded as given, never averaged.
  * speaker  : a field only. Attribution is a later build (con 4).

Highlights are Iris's decision (t4095u). This script never picks, ranks, or rewrites them; it only validates shape.

Safety: writes only when the chain dir, the archive dir and the epicenter path are ALL live or ALL dry-run overrides
(API_LOOP_DIR, CHAT_ARCHIVE_DIR, EPICENTER_PATH). A mixed setup refuses before writing anything, so a test can never
write the live chain, the live epicenter, or the live archive. Never invents a packet: committing needs the sha from
`awareness_core_chat.py receive` run this turn.

CLI:
  python3 chat_closeout.py status
  python3 chat_closeout.py plan     --input msgs.jsonl [--source iris-chat]
  python3 chat_closeout.py closeout --input msgs.jsonl --highlights hl.json --sha SHA [--trigger "close out chat"]
  python3 chat_closeout.py catchup  --input msgs.jsonl --highlights hl.json --sha SHA [--trigger "chat open"|"call open"]
  python3 chat_closeout.py closeout --stream side --instance phone --input ... --highlights ...   (archive only)
  python3 chat_closeout.py merge    --stretch ID --sha SHA --seams seams.json [--highlights hl.json]
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path

VO = Path(__file__).resolve().parent.parent
if str(VO) not in sys.path:
    sys.path.insert(0, str(VO))
from context_packager import api_loop as AL  # noqa: E402
from context_packager import awareness_core_chat as ACC  # noqa: E402

LIVE_ARCHIVE = Path("/workspace/iris/ai-memory/chat_archive")
LIVE_CHAIN_DIR = (VO / "api_loop_state").resolve()
LIVE_EPICENTER = Path("/workspace/iris/ai-memory/hot/epicenter.md")
ARCHIVE = Path(os.environ.get("CHAT_ARCHIVE_DIR") or LIVE_ARCHIVE)
DEFAULT_SOURCE = "iris-chat"
KINDS = ("decision", "correction", "drayden_view", "drayden_value", "iris_proposal", "iris_reasoning",
         "iris_reflection", "iris_commitment", "iris_mistake", "identity", "open_question", "practical",
         "conflict", "other")
PENDING = ("queued_live_call", "commit_refused", "ready")


# ------------------------------------------------------------------------------------------------ paths / guards
def _stretch_dir() -> Path:
    return ARCHIVE / "stretches"


def _is_live(p: Path, live: Path) -> bool:
    try:
        return p.resolve() == live.resolve()
    except Exception:  # noqa: BLE001
        return False


def dir_mode() -> dict:
    """all live / all dry / mixed. Mixed refuses every write (the 13:46 epicenter lesson)."""
    chain_live = _is_live(Path(AL.DIR), LIVE_CHAIN_DIR)
    arch_live = _is_live(ARCHIVE, LIVE_ARCHIVE)
    epi_env = os.environ.get("EPICENTER_PATH", "").strip()
    epi_live = (not epi_env) or _is_live(Path(epi_env), LIVE_EPICENTER)
    flags = {"chain_live": chain_live, "archive_live": arch_live, "epicenter_live": epi_live}
    if all(flags.values()):
        mode = "live"
    elif not any(flags.values()):
        mode = "dry"
    else:
        mode = "mixed"
    return {"mode": mode, **flags, "chain_dir": str(AL.DIR), "archive": str(ARCHIVE),
            "epicenter": epi_env or str(LIVE_EPICENTER)}


def _now() -> str:
    return AL._now()


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p)


def _log(event: str, **kw) -> None:
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    with (ARCHIVE / "log.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": _now(), "event": event, **kw}, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------------------------------------ messages
def msg_key(source: str, m: dict) -> str:
    """Identity of one RECORDED message. Address when given; else time+speaker+text hash. Never text alone, so the
    same words said at another time are a different key (a separate moment)."""
    if str(m.get("address") or "").strip():
        return f"{source}:{str(m['address']).strip()}"
    h = hashlib.sha256((m.get("text") or "").encode("utf-8")).hexdigest()[:16]
    return f"{source}:noaddr:{m.get('time') or '-'}:{m.get('speaker') or '-'}:{h}"


def load_input(path: str | Path, source: str) -> list[dict]:
    """JSON lines of {address, time, speaker, text[, source]}. Text kept exactly as given (no trimming, no caps)."""
    out = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"input line {n}: not JSON ({e})")
        if not isinstance(d, dict):
            raise ValueError(f"input line {n}: not an object")
        if not isinstance(d.get("text"), str) or not d["text"].strip():
            raise ValueError(f"input line {n}: text missing or empty")
        if not str(d.get("speaker") or "").strip():
            raise ValueError(f"input line {n}: speaker missing (use drayden / iris / guest / unknown)")
        src = str(d.get("source") or source)
        if src != source:
            raise ValueError(f"input line {n}: source {src!r} differs from --source {source!r}; one source per run")
        m = {"address": (str(d["address"]).strip() if d.get("address") not in (None, "") else None),
             "time": (str(d["time"]) if d.get("time") not in (None, "") else None),
             "speaker": str(d["speaker"]).strip(), "text": d["text"], "source": source}
        m["key"] = msg_key(source, m)
        out.append(m)
    keys = [m["key"] for m in out]
    if len(keys) != len(set(keys)):
        dup = sorted({k for k in keys if keys.count(k) > 1})
        raise ValueError("input lists the same recorded message twice (same key): " + ", ".join(dup[:5]))
    return out


def load_highlights(path: str | Path | None) -> dict:
    if not path:
        raise ValueError("highlights file required: what gets written up is Iris's decision, not the script's")
    d = _read_json(Path(path), None)
    if not isinstance(d, dict):
        raise ValueError("highlights file is not a JSON object")
    if not str(d.get("summary") or "").strip():
        raise ValueError("highlights: summary required (one short write-up of the stretch)")
    hl = d.get("highlights") or []
    if not isinstance(hl, list):
        raise ValueError("highlights: 'highlights' must be a list")
    for i, h in enumerate(hl):
        if not isinstance(h, dict) or not str(h.get("text") or "").strip():
            raise ValueError(f"highlights[{i}]: needs text")
        if h.get("kind") not in KINDS:
            raise ValueError(f"highlights[{i}]: kind {h.get('kind')!r} not in {KINDS}")
    for key in ("links_back", "seams"):
        if d.get(key) is not None and not isinstance(d.get(key), list):
            raise ValueError(f"highlights: {key} must be a list")
    return {"summary": d["summary"], "highlights": hl, "links_back": d.get("links_back") or [],
            "seams": d.get("seams") or [], "note": d.get("note")}


def load_seams(path: str | Path | None) -> list:
    if not path:
        raise ValueError("merge needs --seams (an empty list [] is fine when nothing disagrees; say so on purpose)")
    d = _read_json(Path(path), None)
    if not isinstance(d, list):
        raise ValueError("seams file must be a JSON list")
    for i, s in enumerate(d):
        if not isinstance(s, dict) or not str(s.get("topic") or "").strip() or "holder" not in s or "side" not in s:
            raise ValueError(f"seams[{i}]: needs topic, holder, side (both views kept as written; never averaged)")
    return d


# ------------------------------------------------------------------------------------------------ archive state
def read_bookmark() -> dict:
    b = _read_json(ARCHIVE / "bookmark.json", None)
    return b if isinstance(b, dict) else {"schema": 1, "sources": {}}


def archived_keys() -> set:
    keys = set()
    p = ARCHIVE / "index.jsonl"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                keys.add(json.loads(line)["key"])
            except Exception:  # noqa: BLE001
                continue
    return keys


def list_stretches() -> list[dict]:
    d = _stretch_dir()
    if not d.is_dir():
        return []
    metas = [_read_json(p, None) for p in sorted(d.glob("*.meta.json"))]
    return sorted([m for m in metas if isinstance(m, dict)], key=lambda m: (m.get("created_at") or "", m.get("id") or ""))


def status_brief() -> dict:
    """Read-only. Never creates the archive dir. Used by receive() and epicenter_open.py."""
    if not ARCHIVE.is_dir():
        return {"archive": str(ARCHIVE), "exists": False, "bookmarks": {}, "pending": 0, "queued_live_call": 0,
                "awaiting_merge": 0, "commit_refused": 0,
                "note": "no chat archive yet: nothing carried; next close-out starts wherever Iris begins it"}
    st = list_stretches()
    cnt = {k: sum(1 for m in st if m.get("status") == k) for k in ("queued_live_call", "commit_refused", "ready", "awaiting_merge")}
    bm = read_bookmark().get("sources", {})
    return {"archive": str(ARCHIVE), "exists": True,
            "bookmarks": {s: {"last_address": v.get("last_address"), "last_time": v.get("last_time"),
                              "chain_cycle": v.get("chain_cycle")} for s, v in bm.items()},
            "pending": sum(cnt[k] for k in PENDING), **cnt, "stretches": len(st)}


def select_new(msgs: list[dict], source: str, allow_gap: bool = False) -> tuple[list[dict], list[str]]:
    """Messages past the bookmark and not already archived. Refuses (ValueError) when a bookmark exists but its
    message is not in the input (could leave a gap), unless allow_gap."""
    notes = []
    bm = read_bookmark().get("sources", {}).get(source)
    start = 0
    if bm and bm.get("last_key"):
        idx = next((i for i, m in enumerate(msgs) if m["key"] == bm["last_key"]), None)
        if idx is None:
            if not allow_gap:
                raise ValueError(f"bookmark message {bm.get('last_address') or bm['last_key']} ({bm.get('last_time')}) "
                                 "is not in the input; start the input at the bookmark so nothing is missed "
                                 "(or pass --allow-gap on purpose)")
            notes.append("bookmark message not in input; --allow-gap given")
        else:
            start = idx + 1
            if idx:
                notes.append(f"skipped {idx + 1} message(s) at or before the bookmark")
    have = archived_keys()
    rest = msgs[start:]
    new = [m for m in rest if m["key"] not in have]
    if len(new) != len(rest):
        notes.append(f"skipped {len(rest) - len(new)} message(s) already archived (queued or carried; never imported twice)")
    return new, notes


def live_call() -> dict:
    """Reuses the chat commit rule's lock() and adds the app-voice hold (armed app call)."""
    lk = ACC.lock()
    if lk.get("locked"):
        return {"live": True, "why": lk.get("why")}
    try:
        from context_packager import awareness_core_app_voice as AV
        h = AV.app_call_holds_chain()
        if h.get("holding"):
            return {"live": True, "why": h.get("why")}
    except Exception as e:  # noqa: BLE001
        return {"live": True, "why": "app voice hold check failed; failing closed: " + repr(e)[:120]}
    return {"live": False, "why": lk.get("why")}


def _new_id() -> str:
    import time as _t
    base = _t.strftime("%Y%m%d-%H%M%S")
    i = 1
    while (_stretch_dir() / f"s{base}-{i}.meta.json").exists():
        i += 1
    return f"s{base}-{i}"


def _archive_stretch(new: list[dict], source: str, stream: str, instance: str | None, trigger: str,
                     highlights: dict, status: str, live_why: str | None) -> dict:
    sid = _new_id()
    d = _stretch_dir()
    d.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps({k: m[k] for k in ("address", "time", "speaker", "text", "source", "key")},
                              ensure_ascii=False) + "\n" for m in new)
    jp = d / f"{sid}.jsonl"
    jp.write_text(body, encoding="utf-8")
    os.chmod(jp, 0o444)   # verbatim record: read-only once written
    meta = {"schema": 1, "id": sid, "created_at": _now(), "source": source, "stream": stream,
            "instance": instance, "trigger": trigger, "status": status,
            "archive_file": str(jp), "archive_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "message_count": len(new),
            "first": {"address": new[0]["address"], "time": new[0]["time"]},
            "last": {"address": new[-1]["address"], "time": new[-1]["time"], "key": new[-1]["key"]},
            "speakers": sorted({m["speaker"] for m in new}),
            "highlights": highlights, "ran_alongside": ({"live_call": live_why, "noted_at": _now()} if live_why else None),
            "seams": highlights.get("seams") or [], "chain": None, "history": [{"at": _now(), "status": status}]}
    _write_json(d / f"{sid}.meta.json", meta)
    with (ARCHIVE / "index.jsonl").open("a", encoding="utf-8") as fh:
        for m in new:
            fh.write(json.dumps({"key": m["key"], "stretch": sid, "source": source}, ensure_ascii=False) + "\n")
    return meta


def _set_status(meta: dict, status: str, **kw) -> None:
    meta["status"] = status
    meta.update(kw)
    meta.setdefault("history", []).append({"at": _now(), "status": status, **{k: v for k, v in kw.items() if k != "chain"}})
    _write_json(_stretch_dir() / f"{meta['id']}.meta.json", meta)


def _verify_archive(meta: dict) -> bool:
    try:
        return hashlib.sha256(Path(meta["archive_file"]).read_bytes()).hexdigest() == meta["archive_sha256"]
    except Exception:  # noqa: BLE001
        return False


def _messages(meta: dict) -> list[dict]:
    return [json.loads(x) for x in Path(meta["archive_file"]).read_text(encoding="utf-8").splitlines() if x.strip()]


def _entry(meta: dict) -> dict:
    """The chain entry for one stretch: points to the exact archived range; carries Iris's highlights as written."""
    return {"stretch": meta["id"], "source": meta["source"], "stream": meta["stream"], "instance": meta.get("instance"),
            "trigger": meta.get("trigger"), "archive_file": meta["archive_file"],
            "archive_sha256": meta["archive_sha256"], "message_count": meta["message_count"],
            "first": meta["first"], "last": {k: meta["last"][k] for k in ("address", "time")},
            "speakers": meta["speakers"], "ran_alongside": meta.get("ran_alongside"),
            "summary": meta["highlights"]["summary"], "highlights": meta["highlights"]["highlights"],
            "links_back": meta["highlights"].get("links_back") or [], "seams": meta.get("seams") or []}


def _commit(metas: list[dict], sha: str, trigger: str) -> dict:
    """One chain cycle through the unchanged chat commit rule. his_words = last non-Iris message verbatim;
    reply = Iris's summary line(s). Both sides of the final exchange go verbatim into chat_carry.final_exchange."""
    allmsgs = [m for meta in metas for m in _messages(meta)]
    his = next((m for m in reversed(allmsgs) if m["speaker"].lower() != "iris"), None)
    mine = next((m for m in reversed(allmsgs) if m["speaker"].lower() == "iris"), None)
    ids = ", ".join(m["id"] for m in metas)
    his_words = (f"[chat {his.get('address') or '-'} {his.get('time') or '-'} speaker={his['speaker']}] {his['text']}"
                 if his else f"[chat close-out {ids}: no non-Iris message in the carried range]")
    reply = f"[chat close-out {ids}; both sides verbatim in the chat archive] " + " | ".join(
        meta["highlights"]["summary"] for meta in metas)
    layer = {"chat_carry": {"schema": 1, "trigger": trigger, "built_at": _now(), "archive": str(ARCHIVE),
                            "entries": [_entry(m) for m in metas],
                            "final_exchange": {"drayden_or_other": his, "iris": mine},
                            "note": ("Carried chat. Every message (both sides) is word for word in the archive files "
                                     "named here; highlights are Iris's write-up. Carried forward unchanged by later "
                                     "cycles until the next chat close-out replaces it.")}}
    res = ACC.commit(sha, his_words, reply, layers=layer)
    return res


# ------------------------------------------------------------------------------------------------ commands
def _guard() -> dict | None:
    ok, cid, why = ACC.authorized()
    if not ok:
        return {"ok": False, "written": False, "reason": "not this Iris; nothing read or written", "caller": cid}
    dm = dir_mode()
    if dm["mode"] == "mixed":
        return {"ok": False, "written": False, "reason": "mixed live/dry-run paths; refusing to write anything", "dirs": dm}
    return None


def plan(input_path: str, source: str = DEFAULT_SOURCE, allow_gap: bool = False) -> dict:
    """Read-only preview: which messages would be carried. Writes nothing."""
    g = _guard()
    if g:
        return g
    msgs = load_input(input_path, source)
    new, notes = select_new(msgs, source, allow_gap)
    return {"ok": True, "written": False, "would_archive": len(new),
            "first": (new[0]["address"], new[0]["time"]) if new else None,
            "last": (new[-1]["address"], new[-1]["time"]) if new else None,
            "notes": notes, "live_call": live_call(), "status": status_brief(), "dirs": dir_mode()}


def closeout(input_path: str | None, highlights_path: str | None, sha: str | None, *, source: str = DEFAULT_SOURCE,
             stream: str = "holder", instance: str | None = None, trigger: str = "close out chat",
             allow_gap: bool = False) -> dict:
    g = _guard()
    if g:
        return g
    if stream not in ("holder", "side"):
        return {"ok": False, "written": False, "reason": "stream must be holder or side"}
    if stream == "side" and source == DEFAULT_SOURCE:
        return {"ok": False, "written": False,
                "reason": "a side stream needs its own --source (e.g. iris-chat-phone) so its bookmark stays separate"}
    try:
        msgs = load_input(input_path, source) if input_path else []
    except (OSError, ValueError) as e:
        return {"ok": False, "written": False, "reason": f"input: {e}"}
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    with (ARCHIVE / ".chat_closeout.lock").open("w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            new, notes = select_new(msgs, source, allow_gap) if msgs else ([], [])
        except ValueError as e:
            return {"ok": False, "written": False, "reason": str(e)}
        hl = None
        if new:
            try:
                hl = load_highlights(highlights_path)
            except ValueError as e:
                return {"ok": False, "written": False, "reason": str(e), "would_archive": len(new)}
        lc = live_call()
        out = {"ok": True, "trigger": trigger, "notes": notes, "live_call": lc, "archived": None,
               "committed": False, "written": False}
        if new:
            status = "awaiting_merge" if stream == "side" else ("queued_live_call" if lc["live"] else "ready")
            meta = _archive_stretch(new, source, stream, instance, trigger, hl, status, lc["why"] if lc["live"] else None)
            out["archived"] = {"stretch": meta["id"], "status": status, "messages": len(new),
                               "file": meta["archive_file"], "first": meta["first"], "last": meta["last"]}
            _log("archived", stretch=meta["id"], status=status, messages=len(new), source=source, stream=stream,
                 trigger=trigger, live_why=lc["why"] if lc["live"] else None)
        if stream == "side":
            out["reason"] = "side stream archived and labeled; awaiting a deliberate merge (merge --stretch ID)"
            return out
        if lc["live"]:
            out["reason"] = "live call holds the chain: archived and queued past the bookmark; not committed"
            return out
        pend = [m for m in list_stretches() if m.get("status") in PENDING]
        if not pend:
            out["reason"] = "nothing past the bookmark to carry"
            return out
        bad = [m["id"] for m in pend if not _verify_archive(m)]
        if bad:
            out.update(ok=False, reason="archive file changed since it was written; not committing: " + ", ".join(bad))
            return out
        if not sha:
            for m in pend:
                if m["status"] == "ready":
                    _set_status(m, "commit_refused", refused="no received sha")
            out.update(ok=False, reason="no received sha: run awareness_core_chat.py receive this turn first; "
                       "archived, not committed, bookmark not moved")
            return out
        res = _commit(pend, sha, trigger)
        out["commit"] = res
        if not (res.get("ok") and res.get("written")):
            for m in pend:
                if m["status"] != "commit_refused":
                    _set_status(m, "commit_refused", refused=res.get("reason"))
            _log("commit_refused", stretches=[m["id"] for m in pend], reason=res.get("reason"))
            out.update(ok=False, reason="commit refused: " + str(res.get("reason")) + "; archived, bookmark not moved")
            return out
        chain = {"cycle": res["cycle"], "sha": res["sha"], "prev_sha": res["prev_sha"]}
        bm = read_bookmark()
        for m in pend:
            _set_status(m, "committed", chain=chain)
            bm.setdefault("sources", {})[m["source"]] = {
                "last_address": m["last"]["address"], "last_time": m["last"]["time"], "last_key": m["last"]["key"],
                "stretch": m["id"], "chain_cycle": res["cycle"], "chain_sha": res["sha"], "updated_at": _now()}
        _write_json(ARCHIVE / "bookmark.json", bm)
        _log("committed", stretches=[m["id"] for m in pend], **chain)
        out.update(committed=True, written=True, chain=chain, carried=[m["id"] for m in pend],
                   reason="carried into the chain")
        return out


def merge(stretch_id: str, sha: str | None, seams_path: str | None, highlights_path: str | None = None,
          trigger: str = "merge side stream") -> dict:
    """Deliberate step: commit one archived side stream with its seams as written. No automation beyond that."""
    g = _guard()
    if g:
        return g
    try:
        seams = load_seams(seams_path)
        hl = load_highlights(highlights_path) if highlights_path else None
    except (OSError, ValueError) as e:
        return {"ok": False, "written": False, "reason": str(e)}
    with (ARCHIVE / ".chat_closeout.lock").open("w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        meta = _read_json(_stretch_dir() / f"{stretch_id}.meta.json", None)
        if not isinstance(meta, dict) or meta.get("stream") != "side" or meta.get("status") != "awaiting_merge":
            return {"ok": False, "written": False, "reason": "not an archived side stream awaiting merge"}
        if not _verify_archive(meta):
            return {"ok": False, "written": False, "reason": "archive file changed since it was written"}
        lc = live_call()
        if lc["live"]:
            return {"ok": False, "written": False, "reason": "live call holds the chain; merge later", "live_call": lc}
        if not sha:
            return {"ok": False, "written": False, "reason": "no received sha: receive this turn first"}
        if hl:
            meta["highlights"] = hl
        meta["seams"] = seams
        res = _commit([meta], sha, trigger)
        if not (res.get("ok") and res.get("written")):
            _write_json(_stretch_dir() / f"{meta['id']}.meta.json", meta)
            return {"ok": False, "written": False, "reason": "commit refused: " + str(res.get("reason")), "commit": res}
        chain = {"cycle": res["cycle"], "sha": res["sha"], "prev_sha": res["prev_sha"]}
        _set_status(meta, "merged", chain=chain)
        bm = read_bookmark()
        bm.setdefault("sources", {})[meta["source"]] = {
            "last_address": meta["last"]["address"], "last_time": meta["last"]["time"], "last_key": meta["last"]["key"],
            "stretch": meta["id"], "chain_cycle": res["cycle"], "chain_sha": res["sha"], "updated_at": _now()}
        _write_json(ARCHIVE / "bookmark.json", bm)
        _log("merged", stretch=meta["id"], seams=len(seams), **chain)
        return {"ok": True, "written": True, "committed": True, "chain": chain, "stretch": meta["id"], "seams": len(seams)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Carry chat into the Awareness Core chain (on demand; no background).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("plan")
    p.add_argument("--input", required=True)
    p.add_argument("--source", default=DEFAULT_SOURCE)
    p.add_argument("--allow-gap", action="store_true")
    for name in ("closeout", "catchup"):
        c = sub.add_parser(name)
        c.add_argument("--input", default=None)
        c.add_argument("--highlights", default=None)
        c.add_argument("--sha", default=None)
        c.add_argument("--source", default=DEFAULT_SOURCE)
        c.add_argument("--stream", default="holder", choices=("holder", "side"))
        c.add_argument("--instance", default=None)
        c.add_argument("--trigger", default=None)
        c.add_argument("--allow-gap", action="store_true")
    m = sub.add_parser("merge")
    m.add_argument("--stretch", required=True)
    m.add_argument("--sha", default=None)
    m.add_argument("--seams", default=None)
    m.add_argument("--highlights", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        out = {"ok": True, **status_brief(), "dirs": dir_mode(), "live_call": live_call()}
    elif a.cmd == "plan":
        try:
            out = plan(a.input, a.source, a.allow_gap)
        except (OSError, ValueError) as e:
            out = {"ok": False, "written": False, "reason": str(e)}
    elif a.cmd in ("closeout", "catchup"):
        trig = a.trigger or ("close out chat" if a.cmd == "closeout" else "catch-up at opening")
        out = closeout(a.input, a.highlights, a.sha, source=a.source, stream=a.stream, instance=a.instance,
                       trigger=trig, allow_gap=a.allow_gap)
    else:
        out = merge(a.stretch, a.sha, a.seams, a.highlights)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
