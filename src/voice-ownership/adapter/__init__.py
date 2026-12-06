"""Swappable backend transport for the Iris voice ownership framework (Phase A).

Every transport takes a PackagedContext (see context_packager) and returns a
TransportResponse. The rest of the framework never knows which backend it is
talking to, so switching from the Grok Bot chat window to direct xAI API calls
is a one-line config change in /workspace/iris/config/voice_ownership.json.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

CONFIG_PATH = Path("/workspace/iris/config/voice_ownership.json")


@dataclass
class TransportResponse:
    text: str
    transport: str
    latency_s: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Transport(Protocol):
    name: str

    def send(self, packaged) -> TransportResponse: ...

    def health(self) -> dict[str, Any]: ...


class MockTransport:
    """Offline transport for tests. Returns canned or echo responses; no network."""

    name = "mock"

    def __init__(self, cfg: dict | None = None, canned: list[str] | None = None):
        self.cfg = cfg or {}
        self.canned = list(canned or [])
        self.sent: list[Any] = []

    def send(self, packaged) -> TransportResponse:
        t0 = time.monotonic()
        self.sent.append(packaged)
        if self.canned:
            text = self.canned.pop(0)
        else:
            fmt = getattr(packaged, "format", "unknown")
            text = f"[mock reply to {fmt} package of ~{getattr(packaged, 'est_tokens', 0)} tokens]"
        return TransportResponse(text=text, transport=self.name,
                                 latency_s=time.monotonic() - t0,
                                 meta={"calls": len(self.sent)})

    def send_request(self, messages, rendered: str = "") -> TransportResponse:
        """api_loop: takes the complete API messages list. Offline; fake reply (canned if given)."""
        t0 = time.monotonic()
        self.sent.append(messages)
        text = self.canned.pop(0) if self.canned else f"[mock reply, request had {len(messages)} messages]"
        return TransportResponse(text=text, transport=self.name, latency_s=time.monotonic() - t0,
                                 meta={"calls": len(self.sent)})

    def health(self) -> dict[str, Any]:
        return {"ok": True, "transport": self.name, "detail": "offline mock"}


class GrokBotWindowTransport:
    """PHASE B STUB. Drives the Grok Bot desktop chat window on Drayden's PC.

    Planned mechanics (see PHASE_B_PLAN.md; nothing here runs in Phase A):
      1. A small helper on the PC, running as <PC_USER>, finds the Grok Bot window
         (Windows UI Automation, by window title / automation id).
      2. send(): focus the message box, paste the formatted package from the
         clipboard (not keystroke-typed), press Enter, note the send time.
      3. Read: poll the conversation list's UIA tree for a new assistant message
         after the send time, wait until its text is stable for ~1.5 s (stream
         finished), return it.
      4. health(): window present, signed in (no login screen), input enabled.
      5. The box talks to the helper over the existing sealed PC-helper channel;
         no passwords or tokens ever pass through this class.
    Fragile by nature: any app update can move or rename UI elements. The API
    transport is the cleaner long-term route.
    """

    name = "grokbot_window"

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or {}

    # 2026-12-01 (Drayden t3317s10209): implemented against the Grok Bot app on the BOX (DISPLAY=:2), not the PC.
    # Mechanics live in jobs/voice-ownership/launcher/grokbot_window.py (xdotool + xclip paste + OCR read). Sends are
    # refused unless launcher/config.json has live_sends_enabled and a confirmed send_target (never the main Iris chat).
    # Each reply then goes through triage stage 1 (silent sorter, ledger only) and stage 2 (conscious pass, logged).

    def _win(self):
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "launcher"))
        import grokbot_window
        return grokbot_window

    def send(self, packaged) -> TransportResponse:
        from triage import conscious_pass, sorter   # voice-ownership dir is on sys.path for every runner
        G = self._win()
        text = getattr(packaged, "text", None) or str(packaged)
        before = G.read_assistant()
        t0 = time.monotonic()
        G.paste_send(text)
        reply = G.read_new(before, text)
        lat = time.monotonic() - t0
        sorter.ingest(reply, source="grokbot_window")
        cp = conscious_pass.review(reply, text, getattr(packaged, "turn_id", ""))
        out = (cp.get("output") or "").strip()
        reasons = " ".join(str(r) for r in (cp.get("reasons") or []))
        if "pass on error" in reasons or not out or G.looks_like_packet(out):
            out = ""
        return TransportResponse(text=out, transport=self.name, latency_s=lat,
                                 meta={"raw_reply": reply, "conscious_pass": cp.get("decision"), "reasons": cp.get("reasons")})

    def send_request(self, messages, rendered: str = "") -> TransportResponse:
        """api_loop (2026-12-03): paste the rendered request, read the reply back. NOTHING else: no triage, no
        review (voice_loop does those after). Strippable: delete this method with the window and implement the
        same signature on XaiApiTransport, which sends `messages` as-is."""
        G = self._win()
        before = G.read_assistant()
        t0 = time.monotonic()
        G.paste_send(rendered)
        reply = G.read_new(before, rendered)
        return TransportResponse(text=(reply or "").strip(), transport=self.name, latency_s=time.monotonic() - t0,
                                 meta={"rendered_chars": len(rendered)})

    def health(self) -> dict[str, Any]:
        try:
            G = self._win()
            w = G.window_id()
            return {"ok": bool(w) and bool(G.CFG.get("live_sends_enabled")) and bool(G.CFG.get("send_target")),
                    "transport": self.name, "window": w, "send_target": G.CFG.get("send_target"),
                    "live_sends_enabled": G.CFG.get("live_sends_enabled")}
        except Exception as e:
            return {"ok": False, "transport": self.name, "detail": repr(e)}


class XaiApiTransport:
    """STUB. Direct xAI API (OpenAI-compatible /chat/completions) transport.

    Config shape (config/voice_ownership.json -> "xai_api"): base_url, model,
    api_key_env (the NAME of an env var, never the key), timeout_s,
    max_output_tokens. Phase A never reads, stores or prints the key; health()
    only reports whether the configured env var name is set, not its value.
    The package from to_api_messages() is already in the request "messages" shape.
    """

    name = "xai_api"

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or {}

    def send(self, packaged) -> TransportResponse:
        raise NotImplementedError("XaiApiTransport is a stub; enabling it is a later, approved step.")

    def send_request(self, messages, rendered: str = "") -> TransportResponse:
        # api_loop slot: would POST `messages` unchanged to /chat/completions. Not implemented; the API bills
        # separately from SuperGrok and needs Drayden's explicit OK first.
        raise NotImplementedError("XaiApiTransport.send_request is a stub; enabling it is a later, approved step.")

    def health(self) -> dict[str, Any]:
        return {"ok": False, "transport": self.name, "detail": "stub, not implemented",
                "model": self.cfg.get("model"), "api_key_env": self.cfg.get("api_key_env")}


REGISTRY = {c.name: c for c in (MockTransport, GrokBotWindowTransport, XaiApiTransport)}


def load_config(path: Path | str | None = None) -> dict:
    p = Path(path) if path else CONFIG_PATH
    return json.loads(p.read_text()) if p.exists() else {"transport": "mock"}


def get_transport(config: dict | None = None) -> Transport:
    cfg = config if config is not None else load_config()
    name = cfg.get("transport", "mock")
    if name not in REGISTRY:
        raise ValueError(f"unknown transport {name!r}; choose one of {sorted(REGISTRY)}")
    return REGISTRY[name](cfg.get(name, {}))
