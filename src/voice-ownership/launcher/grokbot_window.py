#!/usr/bin/env python3
"""GrokBotWindow adapter for the Grok Bot desktop app on the BOX (2026-12-01, Drayden t3317s10209 / t3319u).

The app is Electron with no reachable DOM, so this drives it like a person: xdotool on DISPLAY=:2 (focus, fixed window
geometry, clicks, keys), xclip for paste (never keystroke-typed), ffmpeg x11grab + tesseract OCR to read the screen.

Safety: nothing is pasted or sent unless config live_sends_enabled is true AND send_target is in allowed_targets
(only the main "Iris" chat, Drayden t3328u) AND the chat header OCR reads exactly that target (any other bot's header,
e.g. "Iris Test 2", is refused). The call button is clicked only with call_start_enabled and only after the
hover tooltip OCR reads "Start voice chat".

Limits: the preferred reply source is the Grok Bot app's local transcript replica
(~/.config/Grok Bot/sand-client-persistence), which holds the full assistant text. OCR of the
visible window is the fallback when that store cannot be read. Coordinates assume the fixed
1440x960 window this module sets; an app update that moves the layout breaks the click points
(re-measure with `shot`). read_new waits until a new assistant message is present and stable
(not still growing / streaming) and drops packet-like or over-long text.

CLI: status | shot | targets | open-target NAME | send-dry FILE | send FILE | read | read-assistant | read-store | call-check | call-start | relaunch
"""
from __future__ import annotations

import base64
import difflib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / "config.json").read_text())
ENV = dict(os.environ, DISPLAY=CFG["display"])
SHOTS = HERE / "shots"
LOG = HERE / "logs" / "window_adapter.log"


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as fh:
        fh.write(time.strftime("%Y-%m-%d %I:%M:%S %p MST ") + msg + "\n")


def sh(args, inp=None, timeout=20):
    return subprocess.run(args, input=inp, capture_output=True, text=True, env=ENV, timeout=timeout)


def xdo(*a):
    return sh(["xdotool", *map(str, a)])


def app_running() -> bool:
    return sh(["pgrep", "-f", "^/opt/Grok Bot/grok-bot$"]).returncode == 0


def window_id() -> str | None:
    r = xdo("search", "--onlyvisible", "--name", CFG["window_name"])
    ids = r.stdout.split()
    return ids[-1] if ids else None


def relaunch(wait_s=25) -> str | None:
    if not app_running():
        subprocess.Popen(["nohup", CFG["app_bin"]], stdout=open(HERE / "logs" / "app_stdout.log", "a"),
                         stderr=subprocess.STDOUT, env=ENV, start_new_session=True)
        log("relaunched app")
    t = time.time()
    while time.time() - t < wait_s:
        w = window_id()
        if w:
            return w
        time.sleep(1)
    return None


def focus() -> str:
    w = window_id() or relaunch()
    if not w:
        raise RuntimeError("Grok Bot window not found")
    x, y, wd, ht = CFG["window_geometry"]
    xdo("windowmap", w); xdo("windowactivate", "--sync", w)
    xdo("windowsize", w, wd, ht); xdo("windowmove", w, x, y)
    time.sleep(0.3)
    return w


def shot(name="screen") -> Path:
    SHOTS.mkdir(exist_ok=True)
    p = SHOTS / f"{name}.png"
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-video_size", "1920x1200", "-i", CFG["display"],
        "-frames:v", "1", str(p)])
    return p


def _abs(rel):
    x, y = CFG["window_geometry"][:2]
    return [rel[0] + x, rel[1] + y] + ([rel[2] + x, rel[3] + y] if len(rel) == 4 else [])


def ocr(region_name, tsv=False, img=None):
    from PIL import Image
    img = img or shot("ocr")
    box = _abs(CFG["regions_rel"][region_name])
    crop = Image.open(img).crop(box)
    crop = crop.resize((crop.width * 2, crop.height * 2))
    tmp = SHOTS / f"ocr_{region_name}.png"
    crop.save(tmp)
    r = sh(["tesseract", str(tmp), "-", "--psm", "6"] + (["tsv"] if tsv else []), timeout=60)
    return r.stdout, box


def norm(s: str) -> str:
    """OCR-tolerant form: lowercase, l/|/1 read as i, only letters and digits."""
    s = (s or "").lower().translate(str.maketrans({"l": "i", "|": "i", "1": "i", "!": "i"}))
    return re.sub(r"[^a-z0-9]", "", s)


def same_title(seen: str, want: str) -> bool:
    """True when the OCR text is the title, allowing up to 3 junk characters in front (the avatar icon)."""
    a, b = norm(seen), norm(want)
    return bool(b) and (a == b or (a.endswith(b) and len(a) - len(b) <= 3))


def header_title() -> str:
    # 2026-12-03 3:39 PM MST: sidebar is icons only; the "selected" label region OCRs blank, which crashed
    # voice_loop on the opener (PermissionError header ''). Prefer the selected label when it actually reads;
    # otherwise fall back to the header name pill. Guard still requires the title to match send_target (Iris).
    txt = ""
    if "selected" in CFG["regions_rel"]:
        txt, _ = ocr("selected")
        words = [w for w in re.findall(r"[A-Za-z0-9][\w' -]*", txt) if w.strip() and w.strip().lower() != "share"]
        if not " ".join(w.strip() for w in words).strip():
            txt, _ = ocr("header")
    else:
        txt, _ = ocr("header")
    words = [w for w in re.findall(r"[A-Za-z0-9][\w' -]*", txt) if w.strip() and w.strip().lower() != "share"]
    return " ".join(w.strip() for w in words).strip()


def targets() -> list[dict]:
    """Bots listed in the sidebar with their click points (from OCR word boxes)."""
    tsv, box = ocr("sidebar", tsv=True)
    lines = {}
    for row in tsv.splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or not c[11].strip() or float(c[10]) < 50:
            continue
        key = (c[2], c[3], c[4])
        l, t, w, h = (int(v) // 2 for v in c[6:10])
        lines.setdefault(key, []).append((l, t, w, h, c[11]))
    out = []
    for words in lines.values():
        text = " ".join(w[4] for w in words)
        l, t = min(w[0] for w in words), min(w[1] for w in words)
        out.append({"text": text, "x": box[0] + l + 5, "y": box[1] + t + 5})
    return out


def open_target(name: str) -> bool:
    focus()
    for t in targets():
        if same_title(t["text"], name):
            xdo("mousemove", t["x"], t["y"]); xdo("click", 1); time.sleep(1.5)
            ok = same_title(header_title(), name)
            log(f"open_target {name!r} -> header {header_title()!r}")
            return ok
    return False


def guard(require_send=True):
    tgt = CFG.get("send_target")
    if require_send and not CFG.get("live_sends_enabled"):
        raise PermissionError("live_sends_enabled is false (target not confirmed)")
    if not tgt:
        raise PermissionError("send_target not set")
    allowed = CFG.get("allowed_targets") or []
    if not any(norm(tgt) == norm(a) for a in allowed) or any(norm(tgt) == norm(f) for f in CFG.get("forbidden_targets") or []):
        raise PermissionError(f"send_target {tgt!r} is not an allowed target {allowed}")
    focus()
    h = header_title()
    if not same_title(h, tgt) or any(same_title(h, f) for f in CFG.get("forbidden_targets") or []):
        raise PermissionError(f"chat header reads {h!r}, not the target {tgt!r}; refusing")
    return h


def paste_send(text: str, dry=False) -> float:
    guard(require_send=not dry)
    if dry:
        log(f"send-dry ok: {len(text)} chars to {CFG['send_target']!r}")
        return 0.0
    # xclip forks to serve the clipboard and holds pipes open; don't capture its output
    subprocess.run(["xclip", "-selection", "clipboard"], input=text, text=True, env=ENV,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    xdo("mousemove", *_abs(CFG["points_rel"]["input"])); xdo("click", 1); time.sleep(0.2)
    xdo("key", "--clearmodifiers", "ctrl+v"); time.sleep(0.4)
    xdo("key", "Return")
    t = time.time()
    log(f"sent {len(text)} chars to {CFG['send_target']!r}")
    return t


def read_chat() -> str:
    txt, _ = ocr("chat")
    return txt


# Assistant bubbles are left-aligned; user packets sit in a dark right-aligned bubble.
# Measured 2026-12-01 3:54 PM MST on the 2x chat crop (1960 px): user lines started at x>=844 (~0.43);
# the visible assistant fragment started at x=165 (~0.08).
ASSISTANT_X_FRAC = 0.40
MAX_REPLY_CHARS = 2000
OCR_WORD_MIN_CONF = 30
LINE_Y_TOL = 24  # tesseract y on the 2x crop
# Fast read (2026-12-01 4:16 PM MST test: full-chat OCR of a 26k-char packet screen was ~2 s/poll
# plus a 1 s sleep and a 2.5 s wall-clock settle, ~29 s for a 91-char reply). Crop to the lower-left
# assistant column, poll quickly, and return after 2 identical polls (~1-1.5 s settle).
READ_POLL_S = 0.35
READ_STABLE_POLLS = 2
ASSISTANT_CROP_X_FRAC = 0.42   # left column; user bubble starts ~0.43 of the chat width
ASSISTANT_CROP_Y0_FRAC = 0.30  # skip the top 30% (newest bubble sits at the bottom)

PACKET_MARKERS = (
    "[Iris context",
    "=== PER-TURN",
    "--- live_tail",
    "--- fast_lane",
    "--- main_thread",
    "--- pinned",
    "--- epicenter",
    "--- recent_raw",
    "--- his turn",
    "--- his_turn",
    "[identity block",
    "identity block loaded",
    "This file holds who",
    "HOLISM_PRINCIPLE",
    "**Purpose.** This file holds",
    "Purpose. This file holds",
    "Purpose This file holds",
)


def _norm_mark(s: str) -> str:
    s = (s or "").lower().translate(str.maketrans({"|": "i", "1": "i"}))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def looks_like_packet(text: str) -> bool:
    """True when text is (or is mixed with) a user packet / identity file, or is far longer than a spoken reply."""
    t = (text or "").strip()
    if not t:
        return False
    if len(t) > MAX_REPLY_CHARS:
        return True
    n = _norm_mark(t)
    for m in PACKET_MARKERS:
        if m.lower() in t or _norm_mark(m) in n:
            return True
    return False


def guard_reply(text: str) -> str:
    """Return text only if it looks like a normal assistant reply; else ''."""
    t = (text or "").strip()
    if not t or looks_like_packet(t):
        return ""
    return t


def words_from_tsv(tsv: str):
    words = []
    for row in (tsv or "").splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        try:
            conf = float(c[10])
        except ValueError:
            conf = -1
        if conf < OCR_WORD_MIN_CONF:
            continue
        try:
            l, t, w, h = (int(v) for v in c[6:10])
        except ValueError:
            continue
        words.append((l, t, w, h, c[11].strip(), conf))
    return words


def words_from_image(path):
    """OCR an already-cropped (or 2x crop) image; used for checks against saved shots. Does not grab the screen."""
    from PIL import Image
    pth = Path(path)
    im = Image.open(pth)
    r = sh(["tesseract", str(pth), "-", "--psm", "6", "tsv"], timeout=60)
    return words_from_tsv(r.stdout), im.width, im.height


def ocr_words(region_name="chat", img=None):
    from PIL import Image
    img = img or shot("ocr")
    box = _abs(CFG["regions_rel"][region_name])
    crop = Image.open(img).crop(box)
    crop = crop.resize((crop.width * 2, crop.height * 2))
    tmp = SHOTS / f"ocr_{region_name}.png"
    crop.save(tmp)
    r = sh(["tesseract", str(tmp), "-", "--psm", "6", "tsv"], timeout=60)
    return words_from_tsv(r.stdout), crop.width, crop.height


def assistant_crop_box():
    """Screen box for the lower-left assistant column inside the chat region. Even width/height for x11grab."""
    x0, y0, x1, y1 = _abs(CFG["regions_rel"]["chat"])
    w, h = x1 - x0, y1 - y0
    cx0, cy0 = x0, y0 + int(h * ASSISTANT_CROP_Y0_FRAC)
    cx1, cy1 = x0 + int(w * ASSISTANT_CROP_X_FRAC), y1
    if (cx1 - cx0) % 2:
        cx1 += 1
    if (cy1 - cy0) % 2:
        cy1 += 1
    return [cx0, cy0, cx1, cy1]


def shot_region(box, name="ocr_assistant") -> Path:
    """Grab only the given screen box (not the full 1920x1200). Writes shots/<name>.png."""
    SHOTS.mkdir(exist_ok=True)
    pth = SHOTS / f"{name}.png"
    w, h = box[2] - box[0], box[3] - box[1]
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-video_size", f"{w}x{h}",
        "-i", f"{CFG['display']}+{box[0]},{box[1]}", "-frames:v", "1", str(pth)])
    return pth


def ocr_assistant_words():
    """OCR the lower-left assistant column only, so a dense user-packet bubble is never tesseracted."""
    from PIL import Image
    box = assistant_crop_box()
    path = shot_region(box, "ocr_assistant")
    crop = Image.open(path)
    crop2 = crop.resize((crop.width * 2, crop.height * 2))
    crop2.save(path)
    r = sh(["tesseract", str(path), "-", "--psm", "6", "tsv"], timeout=60)
    return words_from_tsv(r.stdout), crop2.width, crop2.height


def cluster_lines(words, y_tol=LINE_Y_TOL):
    lines = []
    for l, t, w, h, txt, conf in sorted(words, key=lambda z: (z[1], z[0])):
        if lines and abs(t - lines[-1]["t_ref"]) <= y_tol:
            ln = lines[-1]
            ln["words"].append((l, t, w, h, txt, conf))
            ln["xmin"] = min(ln["xmin"], l)
            ln["xmax"] = max(ln["xmax"], l + w)
        else:
            lines.append({"t_ref": t, "xmin": l, "xmax": l + w, "words": [(l, t, w, h, txt, conf)]})
    for ln in lines:
        ln["words"].sort(key=lambda z: z[0])
        ln["text"] = " ".join(z[4] for z in ln["words"])
    return lines


def assistant_text_from_words(words, width, x_frac=ASSISTANT_X_FRAC) -> str:
    if not width:
        return ""
    thresh = width * x_frac
    parts = []
    for ln in cluster_lines(words):
        if ln["xmin"] < thresh:
            parts.append(ln["text"])
    return "\n".join(parts).strip()



# --- local transcript store (preferred reply source) ---
# The Grok Bot Electron app writes the open chat to
# ~/.config/Grok Bot/sand-client-persistence/*.blob, keyed in base32.
# Assistant replies are kind=send-message with the full text in message.content
# (no line-wrap clipping). User packets are kind=message / role=user. Messages
# with message.channel are inbound voice/channel posts, not chat replies to speak.
PERSIST_DIR = Path.home() / ".config" / "Grok Bot" / "sand-client-persistence"
STORE_POLL_S = 0.25
STORE_STABLE_POLLS = 2
STORE_READ_RETRIES = 5


def _b32_decode_name(stem: str) -> str:
    s = stem.upper()
    pad = "=" * ((8 - len(s) % 8) % 8)
    return base64.b32decode(s + pad).decode("utf-8", "replace")


def _account_key_part(slot: str) -> str:
    return urllib.parse.quote(slot or "", safe="")


def _load_persist_json(path: Path):
    last = None
    for _ in range(STORE_READ_RETRIES):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            last = e
            time.sleep(0.05)
    raise last or RuntimeError(f"could not read {path}")


def _blob_by_key_suffix(suffix: str):
    """Return parsed JSON for the persistence blob whose decoded key ends with suffix, or None."""
    if not PERSIST_DIR.is_dir():
        return None
    for pth in PERSIST_DIR.glob("*.blob"):
        try:
            key = _b32_decode_name(pth.stem)
        except Exception:
            continue
        if key.endswith(suffix):
            return _load_persist_json(pth)
    return None


def _account_slot() -> str | None:
    raw = _blob_by_key_suffix("client-meta.account-slot")
    if not raw:
        return None
    val = raw.get("value") if isinstance(raw, dict) else None
    return val if isinstance(val, str) and val else None


def _roster_rows(slot: str) -> list:
    raw = _blob_by_key_suffix(f"account.{_account_key_part(slot)}.roster.last-roster")
    if not raw or not isinstance(raw, dict):
        return []
    val = raw.get("value") or {}
    rows = val.get("rows") if isinstance(val, dict) else None
    return rows if isinstance(rows, list) else []


def current_agent_id() -> str | None:
    """Agent id for the chat we are allowed to read: send_target, else the app's last-agent if it is that target."""
    slot = _account_slot()
    if not slot:
        return None
    tgt = CFG.get("send_target")
    rows = _roster_rows(slot)
    if tgt:
        for row in rows:
            if isinstance(row, dict) and same_title(str(row.get("name") or ""), str(tgt)):
                aid = row.get("id")
                if aid:
                    return str(aid)
    raw = _blob_by_key_suffix(f"account.{_account_key_part(slot)}.selection.last-agent")
    last = ((raw or {}).get("value") or {}).get("agentId") if isinstance(raw, dict) else None
    if not last:
        return None
    if not tgt:
        return str(last)
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or "") == str(last):
            if same_title(str(row.get("name") or ""), str(tgt)):
                return str(last)
            break
    return None


def load_transcript_entries(agent_id: str | None = None) -> list:
    aid = agent_id or current_agent_id()
    if not aid:
        raise RuntimeError("no current agent id for transcript")
    slot = _account_slot()
    suffix = f"account.{_account_key_part(slot)}.transcript.replicas.{aid}" if slot else f"transcript.replicas.{aid}"
    raw = _blob_by_key_suffix(suffix)
    if not raw or not isinstance(raw, dict):
        raise RuntimeError(f"transcript replica not found for agent {aid}")
    val = raw.get("value") or {}
    entries = val.get("entries") if isinstance(val, dict) else None
    if not isinstance(entries, list):
        raise RuntimeError("transcript replica has no entries")
    return entries


def _store_entry_text(entry: dict) -> str:
    if not isinstance(entry, dict):
        return ""
    if entry.get("kind") == "send-message":
        msg = entry.get("message") or {}
        if isinstance(msg, dict):
            return (msg.get("content") or "").strip()
        return ""
    return (entry.get("content") or "").strip()


def _entry_channel(entry: dict):
    if not isinstance(entry, dict):
        return None
    if entry.get("channel"):
        return entry.get("channel")
    msg = entry.get("message")
    if isinstance(msg, dict):
        return msg.get("channel")
    return None


def _is_streaming(entry: dict) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("isStreaming"):
        return True
    msg = entry.get("message")
    return bool(isinstance(msg, dict) and msg.get("isStreaming"))


def assistant_store_entries(entries: list) -> list:
    """Completed chat-window assistant replies, in store order. Skips voice/channel posts."""
    out = []
    for e in entries or []:
        if not isinstance(e, dict) or e.get("kind") != "send-message":
            continue
        if _entry_channel(e):
            continue
        if not _store_entry_text(e):
            continue
        out.append(e)
    return out


def _reply_read_source() -> str:
    try:
        v = str(json.loads((HERE / "config.json").read_text()).get("reply_read_source", "transcript")).strip().lower()
    except Exception:
        v = "transcript"
    return v if v in ("transcript", "window") else "transcript"


def store_available() -> bool:
    try:
        load_transcript_entries()
        return True
    except Exception as e:
        log(f"transcript store unavailable: {e!r}")
        return False


def read_assistant_from_store() -> tuple[str, int | None]:
    """Latest complete chat assistant reply from the local transcript: (text, seq). ('', None) if none."""
    entries = assistant_store_entries(load_transcript_entries())
    if not entries:
        return "", None
    last = entries[-1]
    seq = last.get("seq")
    return _store_entry_text(last), int(seq) if seq is not None else None


def _base_assistant_seq(entries: list, before: str) -> int:
    assist = assistant_store_entries(entries)
    if not assist:
        return 0
    before_n = (before or "").strip()
    if not before_n:
        return int(assist[-1].get("seq") or 0)
    base = 0
    for e in assist:
        seq = int(e.get("seq") or 0)
        if _store_entry_text(e) == before_n or seq <= base:
            base = max(base, seq)
    # If `before` was not in the store (e.g. a leftover OCR snapshot), do not
    # treat already-visible store replies as new: start after the current last.
    if base == 0 and assist:
        return int(assist[-1].get("seq") or 0)
    return base


def read_new_from_store(before: str, sent_text: str = "", timeout=None) -> str:
    """Wait for a new complete assistant reply in the local transcript after `before`."""
    timeout = timeout or CFG["reply_timeout_s"]
    entries = load_transcript_entries()
    base_seq = _base_assistant_seq(entries, before)
    t0, last, last_seq, stable = time.time(), "", 0, 0
    while time.time() - t0 < timeout:
        time.sleep(STORE_POLL_S)
        try:
            entries = load_transcript_entries()
        except Exception as e:
            log(f"read_new store error: {e!r}")
            continue
        cands = []
        for e in assistant_store_entries(entries):
            seq = int(e.get("seq") or 0)
            if seq <= base_seq:
                continue
            text = _store_entry_text(e)
            if not text or looks_like_packet(text) or "Making progress" in text:
                continue
            if _is_streaming(e):
                continue
            # Drop lines that are just the sent packet (should not happen for send-message).
            if sent_text and _fuzzy_sent_line(text, sent_text):
                continue
            cands.append((seq, text))
        if not cands:
            last, last_seq, stable = "", 0, 0
            continue
        seq, cur = cands[0]
        if cur != last or seq != last_seq:
            last, last_seq, stable = cur, seq, 1
            continue
        stable += 1
        if stable >= STORE_STABLE_POLLS:
            cand = guard_reply(cur)
            if cand:
                log(f"read_new store seq={seq} chars={len(cand)}")
                return cand
            # New text was packet-like. Wait for a later assistant message.
            base_seq, last, last_seq, stable = seq, "", 0, 0
    return guard_reply(last)


def read_assistant_ocr(img=None) -> str:
    """Visible assistant text in the lower-left chat column only. User/packet bubbles are ignored."""
    if img is not None:
        words, width, _ = words_from_image(img)
        # Full 2x chat crops are ~1960 px wide and still need the x filter; a left-column crop does not.
        x_frac = ASSISTANT_X_FRAC if width >= 1200 else 1.0
        return assistant_text_from_words(words, width, x_frac=x_frac)
    words, width, _ = ocr_assistant_words()
    return assistant_text_from_words(words, width, x_frac=1.0)


def read_assistant(img=None) -> str:
    """Latest assistant reply text. Prefers the local transcript store; OCR is fallback or for a given image."""
    if img is not None:
        return read_assistant_ocr(img)
    if _reply_read_source() == "transcript":
        try:
            text, seq = read_assistant_from_store()
            if text:
                return text
        except Exception as e:
            log(f"read_assistant store error: {e!r}; falling back to OCR")
    return read_assistant_ocr()


def _fuzzy_sent_line(line: str, sent_text: str) -> bool:
    s = line.strip()
    if not s or not sent_text:
        return False
    if s in sent_text:
        return True
    ns = _norm_mark(s)
    if len(ns) < 12:
        return False
    for sl in sent_text.splitlines():
        nsl = _norm_mark(sl)
        if not nsl or len(nsl) < 12:
            continue
        if ns == nsl or ns in nsl or nsl in ns:
            return True
        if difflib.SequenceMatcher(None, ns, nsl).ratio() >= 0.75:
            return True
    return False


def new_assistant_text(before: str, current: str, sent_text: str = "") -> str:
    """Diff assistant-only snapshots; drop lines that belong to the sent packet."""
    new = [l for l in difflib.ndiff((before or "").splitlines(), (current or "").splitlines()) if l.startswith("+ ")]
    out = []
    for l in new:
        s = l[2:].strip()
        if not s or _fuzzy_sent_line(s, sent_text):
            continue
        out.append(l[2:])
    return "\n".join(out).strip()


def parse_assistant_reply(words, width, before: str = "", sent_text: str = "") -> str:
    """Pure parse used by read_new and by the nuts-and-bolts check. Returns '' if the candidate is packet-like."""
    current = assistant_text_from_words(words, width)
    return guard_reply(new_assistant_text(before, current, sent_text))


def read_new_ocr(before: str, sent_text: str = "", timeout=None) -> str:
    """OCR fallback: poll the lower-left assistant column until a new bubble is stable."""
    timeout = timeout or CFG["reply_timeout_s"]
    t0, last, stable = time.time(), before or "", 0
    while time.time() - t0 < timeout:
        time.sleep(READ_POLL_S)
        try:
            cur = read_assistant()
        except Exception as e:
            log(f"read_new ocr error: {e!r}")
            continue
        if cur != last:
            last, stable = cur, 1
            continue
        stable += 1
        if cur != before and stable >= READ_STABLE_POLLS and "Making progress" not in cur:
            cand = guard_reply(new_assistant_text(before, last, sent_text))
            if cand:
                return cand
            # New text was packet-like (or empty after the guard). Wait for a later assistant bubble.
            before, stable = last, 0
    return guard_reply(new_assistant_text(before, last, sent_text))


def read_new(before: str, sent_text: str = "", timeout=None) -> str:
    """Wait for a new assistant reply after `before` (the snapshot from read_assistant just before paste_send).

    Prefers the local transcript store, which has the full text and is not cut at window line wraps.
    Waits until the new message is present and stable (not still streaming / growing). Falls back to
    OCR only when the store cannot be opened at the start. Packet-like or over-long text is dropped.
    """
    if _reply_read_source() == "transcript":
        if store_available():
            return read_new_from_store(before, sent_text, timeout)
        log("read_new: transcript store unavailable, falling back to OCR")
    return read_new_ocr(before, sent_text, timeout)


def call_check() -> bool:
    """Hover the voice-chat button and confirm its tooltip. Does not click."""
    focus()
    xdo("mousemove", *_abs(CFG["points_rel"]["voice_chat"])); time.sleep(1.2)
    txt, _ = ocr("tooltip_voice")
    xdo("mousemove", *_abs([700, 400]))
    ok = "start voice chat" in txt.lower()
    log(f"call_check tooltip={txt.strip()!r} ok={ok}")
    return ok


def call_start() -> bool:
    if not CFG.get("call_start_enabled"):
        raise PermissionError("call_start_enabled is false")
    guard(require_send=False)
    if not call_check():
        raise RuntimeError("voice chat button not where expected; refusing to click")
    xdo("mousemove", *_abs(CFG["points_rel"]["voice_chat"])); xdo("click", 1)
    log("call started (voice chat clicked)")
    return True


def opener_text() -> str:
    t = (HERE / CFG["opener_file"]).read_text()
    return re.sub(r"<!--.*?-->", "", t, flags=re.S).strip()


def main(a):
    cmd = a[0] if a else "status"
    if cmd == "status":
        w = window_id()
        print(json.dumps({"app_running": app_running(), "window": w, "header": header_title() if w else None,
                          "send_target": CFG.get("send_target"), "live_sends_enabled": CFG.get("live_sends_enabled")}))
    elif cmd == "shot":
        focus(); print(shot(a[1] if len(a) > 1 else "screen"))
    elif cmd == "targets":
        focus(); print(json.dumps(targets(), indent=1))
    elif cmd == "open-target":
        print(open_target(a[1]))
    elif cmd in ("send-dry", "send"):
        text = opener_text() if a[1] == "opener" else Path(a[1]).read_text()
        before = read_chat()
        t = paste_send(text, dry=(cmd == "send-dry"))
        print("dry ok" if cmd == "send-dry" else read_new(before, text))
    elif cmd == "read":
        print(read_chat())
    elif cmd == "read-assistant":
        print(read_assistant())
    elif cmd == "read-store":
        text, seq = read_assistant_from_store()
        print(json.dumps({"source": "transcript", "seq": seq, "chars": len(text or ""), "text": text}, ensure_ascii=False))
    elif cmd == "call-check":
        print(call_check())
    elif cmd == "call-start":
        print(call_start())
    elif cmd == "relaunch":
        print(relaunch())
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
