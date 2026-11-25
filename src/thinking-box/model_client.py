#!/usr/bin/env python3
"""Thin xAI chat-completions wrapper for the thinking box's THOUGHT entries (Drayden, call 8d6121ae,
2026-11-24 10:58 PM MST: approved overriding the subscription-only rule for tonight's test only).

* Endpoint https://api.x.ai/v1/chat/completions, model from config (default grok-4.3), reasoning off
  (reasoning_effort "none"; if the API rejects that field the call is retried once without it and the
  outcome is recorded in state/model_client.json).
* The key comes ONLY from the XAI_API_KEY environment variable of the process. It is never printed,
  logged, written to a file, or put in an exception message. No key file is opened.
* Standard library HTTP (urllib). Every call goes through budget.Budget (calls/min, tokens/hour,
  dollars/day, breaker); timeouts and errors trip the breaker and are returned, never raised.
* Output is a THOUGHT: never a reply, never spoken, never wired into the live voice loop.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

API_URL = "https://api.x.ai/v1/chat/completions"
SYSTEM = ("You are the quiet background 'thinking box' of Iris, an AI companion. You see items that were just "
          "marked relevant to the current conversation thread. In 1 to 3 short sentences, note privately what "
          "connects them and what might matter next. This is an internal thought, never a reply to anyone. "
          "Each item shows its age: older notes and summaries may be outdated, and a newer turn overrides an older "
          "note on the same topic.")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_DIGITS = re.compile(r"\b\d[\d\s-]{6,}\d\b")


def redact(text):
    """Keep account numbers, phone numbers and emails out of the prompt."""
    return _DIGITS.sub("[number]", _EMAIL.sub("[email]", text or ""))


def age_note(it):
    """' (written 3.6 h ago)' for summaries, ' (said 12 min ago)' for turns; '' when the age is unknown.
    A summary aged by file mtime (no write stamp) says so."""
    a = it.get("age_s")
    if a is None:
        return ""
    a = float(a)
    span = f"{a / 60:.0f} min" if a < 5400 else (f"{a / 3600:.1f} h" if a < 172800 else f"{a / 86400:.1f} days")
    if it.get("kind") == "turn":
        return f" (said {span} ago)"
    src = it.get("age_src") or ""
    return f" (written {span} ago{', by file date, may be older' if 'mtime' in src else ''})"


def build_messages(thread_terms, items, per_item_chars=300):
    lines = ["Thread terms: " + ", ".join(thread_terms[:12]), "", "Newly marked items:"]
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. [{it.get('label', it.get('ref'))}]{age_note(it)} {redact(it.get('text', ''))[:per_item_chars]}")
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join(lines)}]


CONTEMPLATE_SYSTEM = ("You are Iris, an AI companion, in a quiet moment of private contemplation while Drayden sits "
                      "silently. Answer in the first person, 2 to 4 sentences, as an honest inner reflection, not a reply "
                      "to anyone. You may be uncertain; say so if you are. Build on your earlier thoughts below rather than "
                      "repeating them: go one step further, or question them.")


def build_contemplation_messages(question, previous, context="", per_thought_chars=600):
    """Messages for one contemplation THOUGHT: the pinned focus question plus the earlier thoughts in order."""
    lines = ["Contemplation focus (pinned): " + redact(question)]
    if context:
        lines.append("Context: " + redact(context))
    if previous:
        lines += ["", "Your earlier thoughts on this, oldest first:"]
        for i, p in enumerate(previous, 1):
            lines.append(f"{i}. ({p.get('time', '')}) {redact(p.get('text', ''))[:per_thought_chars]}")
        lines += ["", "Continue the reflection: build on these, do not repeat them."]
    else:
        lines += ["", "This is your first thought on it."]
    return [{"role": "system", "content": CONTEMPLATE_SYSTEM}, {"role": "user", "content": "\n".join(lines)}]


def estimate_tokens(messages, max_tokens):
    return sum(len(m["content"]) for m in messages) // 4 + 20 + int(max_tokens)


def cost_of(usage, price_in, price_out):
    pin = int(usage.get("prompt_tokens") or 0)
    pout = int(usage.get("completion_tokens") or 0)
    return round(pin * price_in / 1e6 + pout * price_out / 1e6, 8)


class HttpError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}")
        self.status, self.body = status, body


def urllib_post(url, headers, payload, timeout):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        raise HttpError(e.code, body) from None


def think(items, thread_terms, cfg, budget, post=urllib_post, env=None, clock=time.monotonic, state_path=None,
          messages=None, max_tokens=None):
    """One THOUGHT call. Returns a dict with ok, and either the thought fields or an error.
    Never raises; never includes the key in anything it returns."""
    env = os.environ if env is None else env
    key = env.get("XAI_API_KEY", "")
    if not key:
        budget.trip("model error: XAI_API_KEY not set in the box process environment")
        return {"ok": False, "error": "no API key in the process environment", "stage": "key"}
    messages = build_messages(thread_terms, items) if messages is None else messages
    max_tokens = int(cfg["model_max_tokens"] if max_tokens is None else max_tokens)
    est = estimate_tokens(messages, max_tokens)
    est_cost = round(est * cfg["price_out_per_million"] / 1e6, 8)  # worst case: every token at the output price
    gate = budget.request(est, est_cost)
    if not gate["allowed"]:
        return {"ok": False, "error": gate["reason"], "stage": "budget", "estimated_tokens": est}
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    payload = {"model": cfg["model_name"], "messages": messages, "max_tokens": max_tokens, "temperature": 0.4,
               "reasoning_effort": "none"}
    reasoning_note = "sent reasoning_effort=none"
    t0 = clock()
    try:
        try:
            status, data = post(API_URL, headers, payload, cfg["model_timeout_seconds"])
        except HttpError as e:
            if e.status in (400, 422) and "reasoning" in (e.body or "").lower():
                reasoning_note = f"reasoning_effort rejected (HTTP {e.status}: {e.body[:160]}); retried without it"
                payload.pop("reasoning_effort")
                status, data = post(API_URL, headers, payload, cfg["model_timeout_seconds"])
            else:
                raise
    except HttpError as e:
        budget.record(0, gate["ticket"], 0.0)
        budget.trip(f"model error: HTTP {e.status}")
        _note(state_path, {"last_error": f"HTTP {e.status}: {(e.body or '')[:200]}", "reasoning": reasoning_note})
        return {"ok": False, "error": f"HTTP {e.status}: {(e.body or '')[:200]}", "stage": "http", "status": e.status,
                "latency_s": round(clock() - t0, 3)}
    except Exception as e:  # timeout, DNS, TLS, bad JSON ...
        budget.record(0, gate["ticket"], 0.0)
        budget.trip(f"model error: {type(e).__name__}")
        msg = str(e).replace(key, "[key]")[:200]
        _note(state_path, {"last_error": f"{type(e).__name__}: {msg}", "reasoning": reasoning_note})
        return {"ok": False, "error": f"{type(e).__name__}: {msg}", "stage": "transport", "latency_s": round(clock() - t0, 3)}
    latency = round(clock() - t0, 3)
    usage = data.get("usage") or {}
    tin, tout = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    cost = cost_of(usage, cfg["price_in_per_million"], cfg["price_out_per_million"])
    budget.record(tin + tout, gate["ticket"], cost)
    try:
        text = (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        text = ""
    _note(state_path, {"last_ok": time.time(), "reasoning": reasoning_note, "model": data.get("model")})
    if not text:
        return {"ok": False, "error": "empty response", "stage": "parse", "status": status, "latency_s": latency,
                "tokens_in": tin, "tokens_out": tout, "cost_usd": cost}
    return {"ok": True, "status": status, "latency_s": latency, "tokens_in": tin, "tokens_out": tout,
            "cost_usd": cost, "text": text, "model": data.get("model") or cfg["model_name"], "reasoning": reasoning_note,
            "items": [it.get("ref") for it in items]}


def _note(path, d):
    if not path:
        return
    try:
        from budget import _atomic_write
        from pathlib import Path
        p = Path(path)
        old = {}
        if p.exists():
            old = json.loads(p.read_text(encoding="utf-8"))
        old.update(d)
        _atomic_write(p, old)
    except Exception:
        pass
