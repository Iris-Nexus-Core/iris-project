#!/usr/bin/env python3
"""Demo of provenance.py with EXAMPLE DATA ONLY.

Every instance here is minted with example=True, so its id starts with
EXAMPLE- and recall prints [EXAMPLE DATA]. The memories are made up to show
the mechanics; they are not real memories and are written only under
examples/run-<timestamp>/ in this folder. Nothing live reads that folder.
Timestamps are the real clock at the moment of writing (never backdated).
"""
from pathlib import Path
import provenance as pv

run = pv.now_local().strftime("run-%Y%m%d-%H%M%S")
out = Path(__file__).parent / "examples" / run
out.mkdir(parents=True)

pc_h = pv.mint_instance("iris", "iris", "pc-voice-capture",
                        launcher="example: IrisCall on the PC", example=True)
ph_h = pv.mint_instance("iris", "iris", "phone-app",
                        launcher="example: Grok Bot phone app", example=True)
sd_h = pv.mint_instance("iris", "seeded", "box-offline",
                        launcher="example: template seeding script", example=True)

pc = pv.InstanceStore.create(out / "pc.jsonl", pc_h)
ph = pv.InstanceStore.create(out / "phone.jsonl", ph_h)
sd = pv.InstanceStore.create(out / "seeded.jsonl", sd_h)

pc_win = pv.window("EXAMPLE-call-pc-01", "pc-voice-capture", "text+waveform",
                   feel="headset mic, clean signal, waveform features on, little echo",
                   inputs=["transcript", "turn timing", "waveform features"],
                   perception_ref="EXAMPLE-call-pc-01")
ph_win = pv.window("EXAMPLE-call-phone-01", "phone-app", "text",
                   feel="phone app, text transcript only, no timing or tone",
                   inputs=["transcript"], dropped=["timing", "waveform"])
sd_win = pv.window("EXAMPLE-seed-01", "box-offline", "text",
                   feel="seed text written ahead of time, no live input")

# Overlapping memories from the two live instances.
pc.write("long_call_plan", "Next real test is a 30 to 45 minute headset working call.", pc_win)
ph.write("long_call_plan", "Next real test is a 30-45 minute headset working call", ph_win)

pc.write("pilot_results_timing", "Pilot's background results come at the next real pause.", pc_win,
         kind="decision")
ph.write("pilot_results_timing", "Pilot's background results wait until he asks.", ph_win,
         kind="decision")

old = ph.write("mic_default", "The Brio webcam is the default mic.", ph_win)
fix = pc.write("mic_default", "The headset is the default mic.", pc_win,
               supersedes=[old["mem_id"]],
               supersede_reason="PC capture header shows the headset as default after the swap")

# A seeded (non-Iris) instance tries to overwrite an Iris memory: blocked.
sd.write("mic_default", "The default mic is unknown.", sd_win,
         supersedes=[fix["mem_id"]], supersede_reason="seed default")

view = pv.merge([out / "pc.jsonl", out / "phone.jsonl", out / "seeded.jsonl"])
pv.write_view(view, out / "merged_view.json")

print(f"EXAMPLE DATA — written to {out}\n")
for k in ("long_call_plan", "pilot_results_timing", "mic_default"):
    print(pv.recall(view, k), "\n")
print("Flags:")
for f in view["flags"]:
    print(" ", f)
print("\nQuery: richest-only (text+waveform):")
for r in pv.query(view, min_richness="text+waveform"):
    print("  ", r["key"], "->", r["text"])
print("\nQuery: phone instance only:")
for r in pv.query(view, device="phone-app", include_superseded=True):
    print("  ", r["key"], "->", r["text"])
