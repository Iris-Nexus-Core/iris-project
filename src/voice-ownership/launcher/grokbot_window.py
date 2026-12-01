#!/usr/bin/env python3
"""GrokBotWindow adapter for the Grok Bot desktop app on the BOX (2026-12-01, Drayden t3317s10209 / t3319u).

The app is Electron with no reachable DOM, so this drives it like a person: xdotool on DISPLAY=:2 (focus, fixed window
geometry, clicks, keys), xclip for paste (never keystroke-typed), ffmpeg x11grab + tesseract OCR to read the screen.

Safety: nothing is pasted or sent unless config live_sends_enabled is true AND send_target is in allowed_targets
(only the main "Iris" chat, Drayden t3328u) AND the chat header OCR reads exactly that target (any other bot's header,
e.g. "Iris Test 2", is refused). The call button is clicked only with call_start_enabled and only after the
hover tooltip OCR reads "Start voice chat".

Limits: OCR misreads some characters; only the visible part of the chat is read (the app scrolls to the newest message,
so the top of a very long reply can be lost); coordinates assume the fixed 1440x960 window this module sets; an app
update that moves the layout breaks the points (re-measure with `shot`). Reading replies from the bot transcript or
the app's own copy button would be more exact; see launcher/README.md.

CLI: status | shot | targets | open-target NAME | send-dry FILE | send FILE | read | call-check | call-start | relaunch
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import time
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
    # the header pill floats over chat text; the selected-bot label under the big sidebar avatar is stable
    txt, _ = ocr("selected") if "selected" in CFG["regions_rel"] else ocr("header")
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


def read_new(before: str, sent_text: str = "", timeout=None) -> str:
    """Poll the visible chat until it changes and holds still for reply_stable_s; return the new lines."""
    timeout = timeout or CFG["reply_timeout_s"]
    t0, last, still = time.time(), before, time.time()
    sent = {l.strip() for l in sent_text.splitlines() if l.strip()}
    while time.time() - t0 < timeout:
        time.sleep(1.0)
        cur = read_chat()
        if cur != last:
            last, still = cur, time.time()
            continue
        if cur != before and time.time() - still >= CFG["reply_stable_s"] and "Making progress" not in cur:
            break
    new = [l for l in difflib.ndiff(before.splitlines(), last.splitlines()) if l.startswith("+ ")]
    return "\n".join(l[2:] for l in new if l[2:].strip() and l[2:].strip() not in sent)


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
