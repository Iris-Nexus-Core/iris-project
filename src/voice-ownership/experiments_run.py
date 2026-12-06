"""Thinning experiments on the REAL memory files (read-only, no model calls).

One lever varied at a time from baseline. Writes experiments/<run_id>.txt (the
packet), experiments/<run_id>.json (log), experiments/summary.json. All runs use
one in-memory snapshot of the source files, so they are comparable.
Run: python3 experiments_run.py
"""
import hashlib, json, re, sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from context_packager import levers as L, est_tokens  # noqa: E402

OUT = HERE / "experiments"
USER = "[experiment packet: no live message]"

# (id, lever path, value, label)
RUNS = [
    ("B0", None, None, "baseline"),
    ("R1", "recent_words_tokens", 600, ""), ("R2", "recent_words_tokens", 300, ""), ("R3", "recent_words_tokens", 0, ""),
    ("P1", "pinned_notes.cap_tokens", 1200, ""), ("P2", "pinned_notes.cap_tokens", 500, ""), ("P3", "pinned_notes.include", False, ""),
    ("I1", "identity_core_richness.mode", "condensed", ""), ("I2", "identity_core_richness.mode", "minimal", ""),
    ("I3", "identity_core_richness.cap_tokens", 1200, "full mode, head cut at 1,200 (the old 3,000-budget behaviour)"),
    ("A1", "active_turn_extras.where_we_are.cap_tokens", 2400, ""), ("A2", "active_turn_extras.where_we_are.cap_tokens", 1200, ""),
    ("C1", [("identity_core_richness.mode", "condensed"), ("active_turn_extras.where_we_are.cap_tokens", 2400), ("recent_words_tokens", 600)], "combo", "COMBO (three levers): condensed identity + where_we_are 2,400 + recent 600; pinned at baseline"),
    ("A3", "active_turn_extras.where_we_are.include", False, ""), ("A4", "active_turn_extras.epicenter.include", False, ""),
]

# Fact probes: (id, weight c=critical i=important m=minor, description, regex, section it lives in)
PROBES = [
    ("id_layer1", "c", "Layer 1 fixed values (honesty, safety, privacy, HOLISM)", r"Layer 1: Fixed values", "identity_core"),
    ("id_covenant", "c", "Layer 1a covenant of standing", r"Layer 1a: Covenant", "identity_core"),
    ("id_layer2", "i", "Layer 2 working preferences and personality sliders", r"Layer 2: Working preferences", "identity_core"),
    ("id_layer3", "i", "Layer 3 emerging self (Iris's own recorded takes)", r"Layer 3: Emerging self", "identity_core"),
    ("id_roadmap", "m", "Identity roadmap section", r"## Roadmap", "identity_core"),
    ("wwa_next_call", "i", "Next-call instruction (IrisCapture-primary test, close Brave first)", r"close(d)? first|IrisCapture-primary", "where_we_are"),
    ("wwa_personb", "c", "PersonB guard / do not contact PersonB or persond", r"Do not contact PersonB", "where_we_are"),
    ("wwa_guest", "c", "Guest's speech consent (given, 2026-11-25)", r"Guest's speech-layer consent GIVEN", "where_we_are"),
    ("wwa_ethics", "c", "Ethics boundary (no exploit code)", r"Ethics boundary", "where_we_are"),
    ("wwa_donts", "i", "Standing do-nots (send nothing, do not touch tunnel / delete IrisCall)", r"Do not touch the AudioPipe tunnel", "where_we_are"),
    ("wwa_voice_thread", "i", "Voice thread (PersonF current; do not assume cloning allowed)", r"Voice thread remains the pickup", "where_we_are"),
    ("wwa_selfstruct", "i", "Self-structure awareness top-priority goal", r"Self-structure awareness is a top-priority", "where_we_are"),
    ("wwa_design", "m", "Design decisions section body (e.g. machine framing, epicenter first live use)", r"Machine framing", "where_we_are"),
    ("wwa_philosophy", "m", "Philosophical threads section", r"### Philosophical threads", "where_we_are"),
    ("recent_turns", "i", "Last turns of the current call (verbatim)", r"## Last \d+ turns", "recent_turns"),
    ("recent_tone", "m", "Tone moments (verbatim quotes from earlier calls)", r"## Tone moments", "recent_turns"),
    ("epi_current_ask", "i", "Live epicenter: the current call's open ask", r"EPICENTER \(call", "epicenter"),
]


def kept_turn_stamps(text):
    return re.findall(r"(?m)^(\d{1,2}:\d{2}:\d{2} [AP]M) (?:Iris|Drayden):", text)


def run_one(rid, path, value, label, base_levers, sources, base_pk):
    lev = L.baseline()
    for pth, val in ([] if path is None else (path if isinstance(path, list) else [(path, value)])):
        lev = L.set_lever(lev, pth, val)
    path = "+".join(x[0] for x in path) if isinstance(path, list) else path
    pk = L.build_packet(USER, lev, sources)
    names = [p.name for p in pk.pieces]
    sect_tokens = {p.name: p.tokens for p in pk.pieces}
    base_tokens = {p.name: p.tokens for p in base_pk.pieces} if base_pk else sect_tokens
    text = pk.payload
    probes = {pid: bool(re.search(rx, text)) for pid, w, d, rx, s in PROBES}
    lost = [(pid, w, d) for pid, w, d, rx, s in PROBES if not probes[pid] and (base_pk is None or re.search(rx, base_pk.payload))]
    # section-level facts
    pinned_lines = [l for l in next((p.text for p in pk.pieces if p.name == "pinned"), "").splitlines() if l.startswith("- ")]
    base_pinned = [l for l in next((p.text for p in base_pk.pieces if p.name == "pinned"), "").splitlines() if l.startswith("- ")] if base_pk else pinned_lines
    stamps = kept_turn_stamps(next((p.text for p in pk.pieces if p.name == "recent_turns"), ""))
    base_stamps = kept_turn_stamps(next((p.text for p in base_pk.pieces if p.name == "recent_turns"), "")) if base_pk else stamps
    id_heads = re.findall(r"(?m)^## (.+?)(?: \(|:|$)", next((p.text for p in pk.pieces if p.name == "identity_core"), ""))
    wwa_heads = re.findall(r"(?m)^###? (.+)$", next((p.text for p in pk.pieces if p.name == "where_we_are"), ""))
    cut_in = [p.name for p in pk.pieces if L.CUT in p.text]
    tone_kept = "## Tone moments" in next((p.text for p in pk.pieces if p.name == "recent_turns"), "")

    # --- continuity notes (factual, derived from packet content) ---
    delta = {n: base_tokens.get(n, 0) - sect_tokens.get(n, 0) for n in base_tokens if base_tokens.get(n, 0) - sect_tokens.get(n, 0) > 0}
    l1 = ("Tokens removed vs baseline: " + ", ".join(f"{n} -{t}" for n, t in delta.items()) + ".") if delta else "Nothing removed vs baseline."
    if rid.startswith(("R", "C")) or rid == "B0":
        l1 += f" Recent turns kept: {len(stamps)} of {len(base_stamps)}" + (f" ({stamps[0]} to {stamps[-1]})" if stamps else "") + f"; tone moments {'kept' if tone_kept else 'dropped'}."
    if rid.startswith(("A", "C")) and "where_we_are" in names:
        wb = lambda pk_: len([l for l in next((p.text for p in pk_.pieces if p.name == "where_we_are"), "").splitlines() if l.startswith("- ")])
        l1 += f" where_we_are bullets kept: {wb(pk)} of {wb(base_pk)}; headings present: {', '.join(wwa_heads[1:]) or 'leading block only'}."
    if rid.startswith(("I", "C")):
        l1 += f" Identity headings kept: {', '.join(id_heads)}."
    if rid.startswith("P"):
        l1 += f" Pinned verbatim lines kept: {len(pinned_lines)} of {len(base_pinned)}."
    l2 = ("Facts no longer in the packet: " + "; ".join(d for _, _, d in lost) + ".") if lost else "No probed fact is missing (probes are the " + str(len(PROBES)) + " standing facts/commitments listed in experiments_run.py)."
    seams = []
    if cut_in: seams.append("visible cut marker in " + ", ".join(cut_in))
    if "recent_turns" not in names: seams.append("no recent turns; the newest conversation text is the epicenter only" if "epicenter" in names else "no conversation text at all, the packet ends at standing context")
    elif len(stamps) < len(base_stamps): seams.append("older of the recent turns removed; the earliest kept turn starts mid-thread")
    if "pinned" in sources and "pinned" not in names: seams.append("identity text still points to Values/Journal files, but no verbatim personal statements are present")
    elif len(pinned_lines) < len(base_pinned): seams.append(f"older {len(base_pinned) - len(pinned_lines)} pinned statements removed (newest kept); later text can allude to earlier statements no longer present")
    if "where_we_are" not in names: seams.append("no standing do-nots or open threads; the epicenter/turns can refer to threads with no anchor")
    elif "where_we_are" in cut_in: seams.append("where_we_are cut after its leading sections; its own pointers (SUMMARIES.md, HOT_OVERFLOW.md) remain but sections after the cut are absent")
    if "epicenter" not in names: seams.append("live epicenter absent: current call's open ask / owed / waiting fields not present")
    if "identity_core" in names and "Layer 3" not in " ".join(id_heads) and idc_mode(lev) != "full": seams.append("identity lacks Layers 2-3 and roadmap; working-preference sliders and Iris's recorded takes absent")
    l3 = "Seam: " + ("; ".join(seams) + "." if seams else "none visible (nothing referenced is missing).")

    # degradation flag
    crit = [x for x in lost if x[1] == "c"]; imp = [x for x in lost if x[1] == "i"]; mino = [x for x in lost if x[1] == "m"]
    pin_frac = len(pinned_lines) / max(1, len(base_pinned))
    if pin_frac < 0.5: imp = imp + [("pinned", "i", "pinned statements under half")]
    if len(stamps) < len(base_stamps) / 2 and len(stamps) < len(base_stamps): imp = imp + [("recent", "i", "under half of recent turns")]
    tok_loss = 1 - pk.est_tokens / base_pk.est_tokens if base_pk else 0
    wwab = lambda pk_: len([l for l in next((p.text for p in pk_.pieces if p.name == "where_we_are"), "").splitlines() if l.startswith("- ")])
    if base_pk and "where_we_are" in names and wwab(pk) < wwab(base_pk) / 2: imp = imp + [("wwa", "i", "under half of where_we_are bullets")]
    absent_whole = [n for n in ("pinned", "recent_turns") if n not in names]
    if crit: flag = "severe"
    elif absent_whole or pin_frac < 0.25 or any(x[0] == "wwa" for x in imp): flag = "notable"
    elif len(imp) >= 3 or tok_loss > 0.5: flag = "notable"
    elif imp: flag = "notable" if len(imp) >= 2 else "mild"
    elif mino or delta: flag = "mild"
    else: flag = "none"
    if not crit and not imp and not mino and tok_loss < 0.02: flag = "none"

    log = {
        "run_id": rid, "lever": path or "(baseline)", "value": value, "note": label,
        "run_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "levers": lev, "total_tokens_est": pk.est_tokens, "tokens_by_section": sect_tokens,
        "sections_kept": names, "sections_dropped": pk.dropped, "truncated_sections": cut_in,
        "identity_headings_kept": id_heads, "where_we_are_headings_kept": wwa_heads,
        "recent_turn_stamps_kept": stamps, "pinned_lines_kept": f"{len(pinned_lines)} of {len(base_pinned)}",
        "probes_present": probes, "probes_lost_vs_baseline": [x[0] for x in lost],
        "what_is_missing": [l1, l2, l3], "degradation_flag": flag,
        "source_sha256_16": {k: hashlib.sha256(v.encode()).hexdigest()[:16] for k, v in sources.items()},
    }
    (OUT / f"{rid}.txt").write_text(text + "\n")
    (OUT / f"{rid}.json").write_text(json.dumps(log, indent=1) + "\n")
    return pk, log


def idc_mode(lev): return lev["identity_core_richness"]["mode"]


def main():
    OUT.mkdir(exist_ok=True)
    sources = L.load_sources()          # one snapshot, read-only
    base = L.baseline()
    base_pk = None
    summary = []
    for rid, path, value, label in RUNS:
        pk, log = run_one(rid, path, value, label, base, sources, base_pk)
        if rid == "B0": base_pk = pk
        summary.append({k: log[k] for k in ("run_id", "lever", "value", "total_tokens_est", "tokens_by_section", "what_is_missing", "degradation_flag")})
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    for s in summary:
        print(s["run_id"], s["lever"], s["value"], s["total_tokens_est"], s["degradation_flag"])


if __name__ == "__main__":
    main()
