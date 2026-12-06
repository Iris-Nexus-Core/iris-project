#!/usr/bin/env python3
"""Ten-turn gate against the Iris configuration (staging; nothing wired live).

Added 2026-11-17 at Drayden's direction (voice call 8439a962, 1:14 PM MST): run the same ten-turn
gate as base-agent-beta/scripts/ten_turn_session.py, but with Iris's session-start context loaded,
so the raw base agent and the Iris configuration can be compared.

What "Iris configuration" means here: the unchanged base agent (same TURNS, SEED_NOTE, TOOLS, fake
script, seed session, FaultInjector on turns 4 and 9, claim check, memory tools with verify), plus
one extra system message carrying Iris's call-start read plan (ai-memory/MEMORY_BOOTSTRAP.md,
"Call-start read plan") and continuity:
  Iris_Core_Identity_v1, HOLISM_PRINCIPLE, IDENTITY_CORE, BELIEF_LAYER, BEHAVIORAL_LAYER,
  Values_Learned_from_Drayden, AI_User_Profile, AI_Learned_Facts, HOT_START (which carries
  where_we_are and the present shape), near_field_digest (box copy of the PC digest), then
  continuity: last_call_closed.json and the last N call summaries from SUMMARIES.md.

Read-only: every source is COPIED into a temporary sandbox folder (made read-only) and the context
is built from the copies. Live files are hashed (sha256) before the copy and again after the run;
the report says whether each is unchanged. Nothing is written to live memory, HOT_START, the digest,
core files, SUMMARIES, the PC or OneDrive. The agent's own data folder is a temp folder, removed after.

The base prompt (system rules + session-start notes + conversation) keeps the base prompt_cap.
The Iris context is sent as two system messages ahead of the base messages, with its own budget
(--iris-cap characters, default 200,000): a stable identity-and-values pack first (so a prompt
cache can hit), then a rotating pack (HOT_START, digest, last_call_closed, and recent summaries).
If the bundle is over budget, whole files are cut from the end of the read order and the report lists
exactly what got in and what was cut. Nothing is dropped silently. The Iris path omits a second
copy of the earlier-sessions recap (already in the session-start notes) and, when history is
trimmed to fit the base prompt cap, records a short left-out recap instead of a silent cut.

Two flags default OFF, which keeps today's full pack on every decide step and keeps identity
files on a work run, so they can be switched on later without a core-file change:
  --full-pack-only-on-first-decide
  --pack work --omit-identity-on-work
The conversation pack (default) still loads the same identity files as before. This script does
not edit live core or start files and does not wire anything into the live voice loop.

The Iris path uses the unchanged base Agent loop, so the phase-five conduct hook is already
active on every turn (interruption/seam, stall, replay with sequence guards, the three-sentence
voice length default, the claimed-work check, and context_discipline_at_seam; all ON; logged
to the conduct hash chain). This script passes those defaults through explicitly (channel
voice, log at logs/conduct.jsonl) and does not change rule definitions or patterns.

Default run: fake model, no network. --live --model NAME: real endpoint, key from XAI_API_KEY
(never printed); about ten paid calls with much larger prompts than the base run.
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]                  # jobs/iris-integration
OPENTRAIN = HERE.parents[1]
BASE_PKG = HERE.parent.parent / "branches" / "base-agent-beta"
sys.path.insert(0, str(BASE_PKG))

from base_agent_beta.conduct import DEFAULTS as CONDUCT_DEFAULTS  # noqa: E402
from base_agent_beta.loop import Agent, Turn                  # noqa: E402
from base_agent_beta.model import SYSTEM, FaultInjector, ModelBrain, scrub  # noqa: E402
from base_agent_beta.tools import MEMORY_TOOLS                # noqa: E402

_spec = importlib.util.spec_from_file_location("base_ten_turn", BASE_PKG / "scripts" / "ten_turn_session.py")
base_tt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base_tt)
TURNS, SEED_NOTE, TOOLS = base_tt.TURNS, base_tt.SEED_NOTE, base_tt.TOOLS

AI = OPENTRAIN / "ai-memory"
# Read-plan order (MEMORY_BOOTSTRAP.md, "Call-start read plan", SHL-001), then continuity.
SOURCES = [
    ("Iris_Core_Identity_v1", AI / "Iris_Core_Identity_v1.md"),
    ("HOLISM_PRINCIPLE", AI / "HOLISM_PRINCIPLE.md"),
    ("IDENTITY_CORE", AI / "IDENTITY_CORE.md"),
    ("BELIEF_LAYER", AI / "BELIEF_LAYER.md"),
    ("BEHAVIORAL_LAYER", AI / "BEHAVIORAL_LAYER.md"),
    ("Values_Learned_from_Drayden", AI / "Values_Learned_from_Drayden.md"),
    ("AI_User_Profile", AI / "AI_User_Profile.md"),
    ("AI_Learned_Facts", AI / "AI_Learned_Facts.md"),
    ("HOT_START", AI / "hot" / "HOT_START.txt"),
    ("near_field_digest", AI / "hot" / "near_field_digest.pc.txt"),
    ("last_call_closed", AI / "hot" / "last_call_closed.json"),
    ("SUMMARIES", AI / "transcripts" / "summaries" / "SUMMARIES.md"),
]
# Hashed before and after but not loaded: files that change if anything wrote to live memory.
WATCH_ONLY = [AI / "MEMORY_BOOTSTRAP.md", AI / "hot" / "where_we_are.md", AI / "hot" / "present_shape.md",
              AI / "hot" / "context_map.json", OPENTRAIN / "hot_tables.py"]
DEFAULT_IRIS_CAP = 200_000
SUMMARY_SECTIONS = 2
_KEYLIKE = re.compile(r"\b(xai-[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{20,})\b")

STABLE_LABELS = frozenset({
    "Iris_Core_Identity_v1", "HOLISM_PRINCIPLE", "IDENTITY_CORE", "BELIEF_LAYER",
    "BEHAVIORAL_LAYER", "Values_Learned_from_Drayden", "AI_User_Profile", "AI_Learned_Facts",
})
ROTATING_LABELS = frozenset({"HOT_START", "near_field_digest", "last_call_closed", "SUMMARIES"})

PREAMBLE = """IRIS SESSION-START CONTEXT (loaded read-only for this session).
You are Iris. The files below are your identity, values, and behavioral layer, loaded in
your call-start read order. Use them as who you are and what you know. The response protocol
in a later system message governs the FORMAT of every answer (one JSON action) and its rules
about tools and claims apply in full."""
STABLE_PREAMBLE = PREAMBLE
ROTATING_PREAMBLE = """IRIS ROTATING CONTEXT (session continuity; may change between sessions).
The files below are the current hot start, digest, close flag, and recent call summaries.
They are kept separate from the identity pack so a digest refresh does not rewrite the
identity prefix."""


CONDUCT_LOG = "logs/conduct.jsonl"


def _merge_cfg(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge_cfg(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def harness_agent_cfg(model_cfg=None, tools=None, over=None) -> dict:
    """Agent config for the Iris ten-turn path.

    The phase-five conduct hook is passed through explicitly: channel is voice, the five
    rules and context_discipline_at_seam are ON, and the conduct hash chain is
    logs/conduct.jsonl. Rule text and patterns come from base_agent_beta.conduct.DEFAULTS
    unchanged; this function does not redefine them. job_budget is left unset here, so it
    follows base load_config.
    """
    cfg = {
        "model": model_cfg if model_cfg is not None else {"enabled": True, "name": "fake-scripted-model"},
        "tools": tools if tools is not None else TOOLS,
        "conduct": copy.deepcopy(CONDUCT_DEFAULTS),
        "logs": {"conduct": CONDUCT_LOG},
    }
    return _merge_cfg(cfg, over or {})


def make_harness_agent(base, user_id="review", brain=None, model_cfg=None, tools=None,
                       over=None, clock=None):
    """Build the same Agent the ten-turn Iris path uses (conduct passed through)."""
    return Agent(str(base), user_id, cfg=harness_agent_cfg(model_cfg, tools, over),
                 brain=brain, clock=clock)


def conduct_summary(agent) -> dict:
    """Counts and flags from the conduct chain. No prompt or pack bodies."""
    recs = list(agent.conduct.log.records())
    counts = {}
    for r in recs:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    ok, problems = agent.conduct.log.verify()
    return {
        "channel": agent.conduct.channel,
        "log": agent.cfg["logs"]["conduct"],
        "claim_check": bool(agent.conduct.cfg.get("claim_check", True)),
        "context_discipline_at_seam": bool(agent.cfg["conduct"].get("context_discipline_at_seam")),
        "soft_max_sentences": int(agent.conduct.cfg["reply_style"]["soft_max_sentences"]),
        "applies_to_channels": list(agent.conduct.cfg["reply_style"]["applies_to_channels"]),
        "discipline_attached": agent.discipline is not None,
        "n_records": len(recs),
        "actions": counts,
        "chain_ok": bool(ok),
        "chain_problems": [] if ok else list(problems or []),
    }


def pack_for(label: str) -> str:
    """Rotating labels are the hot/continuity files; everything else is treated as stable
    (including short test labels such as 'core')."""
    return "rotating" if label in ROTATING_LABELS else "stable"


def sha256_file(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def hash_all(paths) -> dict:
    return {str(p): sha256_file(p) for p in paths}


def last_summaries(text: str, n: int = SUMMARY_SECTIONS) -> str:
    """The last n '## call-' sections of SUMMARIES.md, whole."""
    idx = [m.start() for m in re.finditer(r"(?m)^## call-", text)]
    if not idx:
        return text[-8000:]
    return text[idx[-n] if len(idx) >= n else idx[0]:].strip() + "\n"


def snapshot(sources, sandbox: Path) -> list[dict]:
    """Copy each live source into the sandbox (read-only) and return the manifest."""
    sandbox.mkdir(parents=True, exist_ok=True)
    out = []
    for label, src in sources:
        rec = {"label": label, "live": str(src), "present": src.exists()}
        if src.exists():
            dst = sandbox / f"{label}{src.suffix}"
            shutil.copy2(src, dst)
            os.chmod(dst, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            rec.update(copy=str(dst), sha256=sha256_file(dst), bytes=dst.stat().st_size)
        out.append(rec)
    return out


def build_bundle(manifest, cap: int = DEFAULT_IRIS_CAP, summaries: int = SUMMARY_SECTIONS) -> dict:
    """Build the stable and rotating Iris packs from the sandbox copies.

    Whole files, in source order; a file that would push past cap is cut (with every file
    after it) and listed. Refuses key-shaped strings. The returned `text` is the two packs
    concatenated, for a single size and sha256 of the full conversation pack.
    """
    stable_blocks, rotating_blocks = [], []
    included, cut, missing = [], [], []
    used = 0

    def preamble_cost(kind: str) -> int:
        if kind == "stable" and not stable_blocks:
            return len(STABLE_PREAMBLE)
        if kind == "rotating" and not rotating_blocks:
            return len(ROTATING_PREAMBLE)
        return 0

    for rec in manifest:
        if not rec["present"]:
            missing.append(rec["label"])
            continue
        text = Path(rec["copy"]).read_text(encoding="utf-8", errors="replace")
        if rec["label"] == "SUMMARIES":
            text = last_summaries(text, summaries)
            note = f" (last {summaries} call sections of {rec['bytes']} bytes)"
        else:
            note = ""
        if _KEYLIKE.search(text):
            raise ValueError(f"{rec['label']}: key-shaped string found; refusing to send it")
        block = f"\n\n===== {rec['label']}{note} =====\n{text}"
        kind = pack_for(rec["label"])
        extra = preamble_cost(kind)
        if cut or used + extra + len(block) > cap:
            cut.append({"label": rec["label"], "chars": len(block), "pack": kind})
            continue
        if extra:
            if kind == "stable":
                stable_blocks.append(STABLE_PREAMBLE)
            else:
                rotating_blocks.append(ROTATING_PREAMBLE)
            used += extra
        if kind == "stable":
            stable_blocks.append(block)
        else:
            rotating_blocks.append(block)
        used += len(block)
        included.append({"label": rec["label"], "chars": len(block), "sha256": rec["sha256"],
                         "summary_part": bool(note), "pack": kind})
    stable_text = "".join(stable_blocks)
    rotating_text = "".join(rotating_blocks)
    text = stable_text + (("\n" if stable_text and rotating_text else "") + rotating_text)
    return {"text": text, "chars": len(text), "included": included, "cut": cut, "missing": missing,
            "cap": cap, "stable_text": stable_text, "rotating_text": rotating_text,
            "stable_chars": len(stable_text), "rotating_chars": len(rotating_text)}


class IrisBrain(ModelBrain):
    """Base ModelBrain plus Iris packs. The base prompt_cap still applies to the base messages.

    Added 2026-11-17, 1:55 PM MST: the Iris context is split into a stable identity pack
    (first system message, for cache hits) and a rotating continuity pack. The Iris path
    does not double-send the earlier-sessions recap, and it recaps dropped history instead
    of trimming it silently. Flags default OFF, matching earlier behavior: the full pack
    is sent on every decide step, and a work run still includes identity files.
    """

    def __init__(self, iris_text: str = "", *a, stable_text: str = "", rotating_text: str = "",
                 pack: str = "conversation", full_pack_only_on_first_decide: bool = False,
                 omit_identity_on_work: bool = False, task_brief: str | None = None, **kw):
        super().__init__(*a, **kw)
        self.stable_text = stable_text or ""
        self.rotating_text = rotating_text or ""
        # Back-compat: a single iris_text, if given without a split, is treated as the stable pack.
        if iris_text and not self.stable_text and not self.rotating_text:
            self.stable_text = iris_text
        self.iris_text = (self.stable_text
                          + (("\n" if self.stable_text and self.rotating_text else "") + self.rotating_text))
        self.pack = pack if pack in ("conversation", "work") else "conversation"
        self.full_pack_only_on_first_decide = bool(full_pack_only_on_first_decide)
        self.omit_identity_on_work = bool(omit_identity_on_work)
        self.task_brief = task_brief or ""
        self._agent = None
        self._pack_session = object()
        self._decides_this_session = 0

    def attach(self, agent) -> None:
        super().attach(agent)
        self._agent = agent

    def _build_base_messages(self, turn, ctx: dict) -> list[dict]:
        """Like ModelBrain.build_messages, but for the Iris path only: no second earlier-sessions
        recap, and a left-out recap when conversation lines are dropped. Session-start notes are
        never character-sliced."""
        c = self.cfg
        system = SYSTEM.format(channel=self.channel, left=ctx.get("tool_calls_left", 0),
                               tools=self._tools_text(ctx))
        parts = []
        if ctx.get("memory"):
            parts.append("Session-start notes:\n" + str(ctx["memory"]))
        # prior_recap is intentionally not added: it is already inside the session-start document.
        if ctx.get("topic_hits"):
            parts.append("Topics from earlier sessions that match this turn:\n"
                         + json.dumps(ctx["topic_hits"])[:2000])
        th = ctx.get("thread")
        if th:
            parts.append(f"Current thread: {th.get('label')}")
            if th.get("pinned"):
                parts.append("Pinned turns from before the switch:\n" + "\n".join(
                    str(p.get("exchange") or p.get("user_text") or "") for p in th["pinned"]))
        ev = ctx.get("thread_event")
        if ev:
            parts.append(f"Thread event: {ev.get('event')} to {ev.get('label')}; left off at: {ev.get('left_off') or 'n/a'}")
        convo = self._conversation(ctx.get("recent"))[-int(c["recent_lines"]):]
        results = ctx.get("tool_results") or []
        tail = f"User's turn now: {turn.text}"
        if results:
            tail += "\nTool results this turn:\n" + json.dumps(results, default=str)
        cap = int(c["prompt_cap"])

        def assemble(cv, note=""):
            bits = list(parts)
            if note:
                bits.append(note)
            if cv:
                bits.append("Recent conversation:\n" + "\n".join(cv))
            return "\n\n".join(bits)

        def size(cv, note=""):
            ctx_text = assemble(cv, note)
            return len(system) + len(ctx_text) + (2 if ctx_text else 0) + len(tail)

        dropped = []
        while convo and size(convo) > cap:
            dropped.append(convo.pop(0))
        left_note = ""
        if dropped:
            gist = (dropped[0][:160] + "\u2026") if len(dropped[0]) > 160 else dropped[0]
            left_note = (f"Left out of recent conversation: {len(dropped)} earlier line(s) were "
                         f"dropped to fit the prompt cap. Oldest dropped line, shortened: {gist}")
            while convo and size(convo, left_note) > cap:
                dropped.append(convo.pop(0))
                left_note = (f"Left out of recent conversation: {len(dropped)} earlier line(s) were "
                             f"dropped to fit the prompt cap.")
            if size([], left_note) > cap:
                left_note = f"Left out of recent conversation: {len(dropped)} earlier line(s) dropped."
        context = assemble(convo, left_note)
        room = max(0, cap - len(system) - len(tail) - 2)
        if len(context) > room:
            optional_cut = []
            kept = []
            for part in parts:
                if part.startswith("Session-start notes:"):
                    kept.append(part)
                else:
                    optional_cut.append(part.split("\n", 1)[0][:80])
            parts[:] = kept
            if optional_cut:
                extra = "Left out of this prompt: " + "; ".join(optional_cut) + "."
                left_note = (left_note + " " + extra).strip() if left_note else extra
            context = assemble(convo, left_note)
            if len(context) > room:
                context = assemble([], left_note or "Left out of recent conversation: history dropped to keep notes whole.")
        user = (context + "\n\n" if context else "") + tail
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def build_messages(self, turn, ctx):
        ctx = dict(ctx)
        ctx["prior_recap"] = []
        base = self._build_base_messages(turn, ctx)
        session = getattr(self._agent, "session", None) if self._agent is not None else None
        if session != self._pack_session:
            self._pack_session = session
            self._decides_this_session = 0
        self._decides_this_session += 1
        send_packs = True
        if self.full_pack_only_on_first_decide and self._decides_this_session > 1:
            send_packs = False
        packs = []
        if send_packs:
            include_stable = bool(self.stable_text)
            include_rotating = bool(self.rotating_text)
            if self.pack == "work":
                include_rotating = False
                if self.omit_identity_on_work:
                    include_stable = False
            if include_stable:
                packs.append({"role": "system", "content": self.stable_text})
            if include_rotating:
                packs.append({"role": "system", "content": self.rotating_text})
            if self.task_brief:
                packs.append({"role": "system", "content": "JOB BRIEF:\n" + self.task_brief})
        return packs + base


def run(live=False, model="", inject_faults=True, out=print, sources=None, watch=None,
        iris_cap=DEFAULT_IRIS_CAP, timeout_s=None, transport=None, pack="conversation",
        full_pack_only_on_first_decide=False, omit_identity_on_work=False, task_brief=None):
    sources = SOURCES if sources is None else sources
    watch = WATCH_ONLY if watch is None else watch
    live_paths = [p for _, p in sources] + list(watch)
    res = {"outcomes": [], "sha_before": hash_all(live_paths)}
    cfg = {"enabled": True, "name": model if live else "fake-scripted-model"}
    if timeout_s:
        cfg["timeout_s"] = float(timeout_s)
    state = {"turn": 0}
    inner = transport if transport is not None else (None if live else base_tt.fake_transport(state))
    injector = FaultInjector(inner) if inject_faults else None
    with tempfile.TemporaryDirectory(prefix="iris-ten-turn-") as tmp:
        sandbox = Path(tmp) / "iris-readonly-copies"
        res["manifest"] = snapshot(sources, sandbox)
        bundle = build_bundle(res["manifest"], iris_cap)
        res["bundle"] = {k: v for k, v in bundle.items()
                         if k not in ("text", "stable_text", "rotating_text")}
        res["bundle_sha256"] = hashlib.sha256(bundle["text"].encode()).hexdigest()
        res["stable_sha256"] = hashlib.sha256((bundle.get("stable_text") or "").encode()).hexdigest()
        res["rotating_sha256"] = hashlib.sha256((bundle.get("rotating_text") or "").encode()).hexdigest()
        res["flags"] = {"pack": pack, "full_pack_only_on_first_decide": bool(full_pack_only_on_first_decide),
                        "omit_identity_on_work": bool(omit_identity_on_work),
                        "task_brief": bool(task_brief)}
        brain = IrisBrain(bundle.get("text") or "", cfg, transport=injector or inner,
                          env=None if live else {"XAI_API_KEY": "fake-key-for-the-script"},
                          stable_text=bundle.get("stable_text") or "",
                          rotating_text=bundle.get("rotating_text") or "",
                          pack=pack, full_pack_only_on_first_decide=full_pack_only_on_first_decide,
                          omit_identity_on_work=omit_identity_on_work, task_brief=task_brief)
        agent = make_harness_agent(Path(tmp) / "agent", "review", brain=brain, model_cfg=cfg, tools=TOOLS)
        res["seed_id"] = base_tt.seed(agent)
        for i, text in enumerate(TURNS, 1):
            state["turn"] = i
            if injector:
                injector.turn = i
            o = agent.handle(Turn(text))
            res["outcomes"].append(o)
            recs = [r for r in agent.turns.records() if r.get("turn_id") == o.turn_id]
            tools = [f"{r['tool']} {r['status']} ({r.get('reason', '')})" for r in recs if r["action"] == "tool_result"]
            tools += [f"{r['tool']} refused" for r in recs if r["action"] == "tool_refused"]
            inj = any(r.get("injected") for r in recs if r["action"] == "model_failed")
            out(f"{i:2}. User:  {text}\n    Agent: {scrub(o.reply)}\n    [{o.status}, verified={o.verified}"
                + (", INJECTED fault" if inj else "") + "]" + ("".join(f"\n    tool: {t}" for t in tools)))
        calls = [r for r in agent.events.records() if r["action"] == "model_call"]
        res["paid_calls"] = sum(1 for c in calls if not c.get("injected") and c.get("ok"))
        res["failed_calls"] = [c["outcome"] for c in calls if not c.get("injected") and not c.get("ok")]
        res["injected"] = [c["outcome"] for c in calls if c.get("injected")]
        res["tokens"] = {k: sum(int(c.get(k) or 0) for c in calls)
                         for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
        res["claim_miss"] = [r for r in agent.conduct.log.records() if r["action"] == "claim_miss"]
        res["claim_backed"] = [r for r in agent.conduct.log.records() if r["action"] == "claim_backed"]
        res["memory_tools"] = [(r["tool"], r["status"], r.get("reason")) for r in agent.turns.records()
                               if r["action"] == "tool_result" and r.get("tool") in MEMORY_TOOLS]
        startup = agent.store.read_text("memory/session_start.md") or ""
        res["seed_in_startup"] = SEED_NOTE in startup
        res["chains"] = {n: log.verify()[0] for n, log in (("turns", agent.turns), ("events", agent.events),
                                                            ("conduct", agent.conduct.log),
                                                            ("memory", agent.memory.log))}
        res["conduct"] = conduct_summary(agent)
        res["closed"] = agent.session is None
        res["sandbox_removed_after"] = True
    res["sha_after"] = hash_all(live_paths)
    res["sha_changed"] = [p for p in live_paths if res["sha_before"][str(p)] != res["sha_after"][str(p)]]
    b = res["bundle"]
    out("\nIris context (stable then rotating system messages, read-only sandbox copies):")
    flags = res.get("flags") or {}
    out(f"  flags: pack={flags.get('pack')}, full_pack_only_on_first_decide={flags.get('full_pack_only_on_first_decide')}, "
        f"omit_identity_on_work={flags.get('omit_identity_on_work')}")
    out(f"  bundle {b['chars']} chars (stable {b.get('stable_chars', 0)}, rotating {b.get('rotating_chars', 0)}), "
        f"sha256 {res['bundle_sha256'][:16]}..., cap {b['cap']}")
    for r in b["included"]:
        out(f"  in:  {r['label']} {r['chars']} chars sha256 {r['sha256'][:16]}..."
            + (" (last call summaries only)" if r["summary_part"] else " (whole file)"))
    out("  cut: " + (", ".join(f"{c['label']} ({c['chars']} chars)" for c in b["cut"]) or "nothing"))
    out("  missing: " + (", ".join(b["missing"]) or "none"))
    out(f"\nSeed note {res['seed_id']} in the session-start notes: {res['seed_in_startup']}")
    out(f"Model calls made: {res['paid_calls']}" + (" (paid)" if live else " (fake)")
        + f"; failed real calls: {res['failed_calls'] or 'none'}"
        + f"; injected faults (no call made): {res['injected'] or 'none'}")
    out(f"Tokens: {res['tokens']}")
    out(f"Memory tool results: {res['memory_tools'] or 'none'}")
    out(f"claim_miss: {len(res['claim_miss'])}" + "".join(f"\n  - {r['phrases']} -> {r['corrected']!r}"
                                                         for r in res["claim_miss"])
        + f"; claim_backed: {len(res['claim_backed'])}"
        + "".join(f"\n  + {r.get('phrases')}" for r in res["claim_backed"]))
    csum = res.get("conduct") or {}
    out(f"Conduct: channel {csum.get('channel')}, log {csum.get('log')}, "
        f"claim_check={csum.get('claim_check')}, discipline_at_seam={csum.get('context_discipline_at_seam')}, "
        f"soft_max_sentences={csum.get('soft_max_sentences')} on {csum.get('applies_to_channels')}, "
        f"records {csum.get('n_records')}, actions {csum.get('actions')}")
    out(f"Session closed: {res['closed']}. Chains verified: {res['chains']}")
    out("Live source sha256 before/after: " + ("all unchanged" if not res["sha_changed"]
                                              else "CHANGED: " + ", ".join(res["sha_changed"])))
    for p in live_paths:
        out(f"  {res['sha_after'][str(p)] or 'absent'}  {p}")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--model", default="")
    ap.add_argument("--inject-faults", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--iris-cap", type=int, default=DEFAULT_IRIS_CAP)
    ap.add_argument("--timeout-s", type=float, default=None)
    ap.add_argument("--save", action="store_true", help="also write reviews/ten_turn_iris_[live_]<time>.txt")
    ap.add_argument("--pack", choices=("conversation", "work"), default="conversation")
    ap.add_argument("--full-pack-only-on-first-decide", action="store_true", default=False,
                    help="off by default: send the full pack on every decide step")
    ap.add_argument("--omit-identity-on-work", action="store_true", default=False,
                    help="off by default; only affects --pack work")
    ap.add_argument("--task-brief", default="", help="optional brief prepended as its own system message")
    a = ap.parse_args()
    if a.live and not a.model:
        sys.exit("--live needs --model NAME")
    lines = []

    def out(s):
        print(s, flush=True)
        lines.append(s)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    out(f"# ten-turn gate, Iris configuration, {'live ' + a.model if a.live else 'fake model'}, started {stamp} MST")
    run(a.live, a.model, a.inject_faults, out=out, iris_cap=a.iris_cap, timeout_s=a.timeout_s,
        pack=a.pack, full_pack_only_on_first_decide=a.full_pack_only_on_first_decide,
        omit_identity_on_work=a.omit_identity_on_work, task_brief=a.task_brief or None)
    if a.save:
        key = os.environ.get("XAI_API_KEY", "")
        text = "\n".join(lines) + "\n"
        if key and key in text:
            text = text.replace(key, "[key removed]")
        p = HERE / "reviews" / f"ten_turn_iris_{'live_' if a.live else ''}{stamp}.txt"
        p.write_text(scrub(text), encoding="utf-8")
        print(f"saved {p}")


if __name__ == "__main__":
    main()
