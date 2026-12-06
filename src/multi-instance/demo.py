#!/usr/bin/env python3
"""Demo of the multi-instance harness with EXAMPLE DATA ONLY.

Every instance is minted with example=True (ids start EXAMPLE-, recall prints
[EXAMPLE DATA]). The memories are made up to show the mechanics. Everything is
written under examples/run-<time>/ in this folder; nothing live reads it.
Times are the real clock at the moment of writing, never backdated. Permissions
are simulated; no OS permission is requested and no hardware is touched beyond
read-only platform facts for the box itself.
"""
from pathlib import Path

from _foundation import pv
import device_probe as dp
import identity as idn
import recall_view as rv
from instances import Hub, IdentityError
from merge_control import MergeController, MergeRefused

run = pv.now_local().strftime("run-%Y%m%d-%H%M%S")
out = Path(__file__).parent / "examples" / run
hub = Hub(out / "hub", example=True)
devices = dp.DeviceRegistry(out / "hub" / "devices.jsonl", refuse_names=("Drayden", "Pilot"))


def say(*a):
    print(*a)


say(f"EXAMPLE DATA — written to {out}\n")
say("== 6. First contact with each device (simulated permission prompts) ==")
pc_prof, _ = devices.first_contact(
    dp.new_device_key(), "pc-voice-capture", "home office desk",
    {"has_microphone": True, "has_speaker": True, "has_storage": True, "cpu_count": 8},
    dp.SimulatedPermissions({"microphone": "granted", "speech_recognition": "granted",
                             "storage": "granted"}))
ph_prof, _ = devices.first_contact(
    dp.new_device_key(), "phone-app", "on the road",
    {"has_microphone": True, "has_camera": True, "has_speaker": True, "cpu_count": 6,
     "has_notifications": True},
    dp.SimulatedPermissions({"microphone": "denied", "camera": "not_asked",
                             "notifications": "not_asked", "storage": "granted"},
                            answers={"notifications": "granted"}))
box_prof, _ = devices.first_contact(dp.new_device_key(), "box-offline", "the box",
                                    dp.box_platform_info(), dp.SimulatedPermissions({}))
for p in (pc_prof, ph_prof, box_prof):
    say(f"  {p['device_class']} ({p['context']}): ceiling {p['richness_ceiling']}; "
        f"prompts shown {p['prompts_shown'] or 'none'}; permissions {p['permissions']}")
again, new = devices.first_contact(ph_prof["device_key"], "phone-app", "on the road", {},
                                   dp.SimulatedPermissions({}))
say(f"  phone seen again -> new profile? {new} (no re-probe, no prompt)\n")

say("== 1/3/5. Launch: two live Iris instances and one seeded instance ==")
pc = hub.launch(launcher_kind="iris-launcher", instance_class="iris", device="pc-voice-capture",
                context="home office desk", window_id="EXAMPLE-call-pc-01",
                richness="text+waveform", device_profile=pc_prof,
                feel="headset mic, clean signal, waveform features on, little echo",
                inputs=["transcript", "turn timing", "waveform features"])
ph = hub.launch(launcher_kind="iris-launcher", instance_class="iris", device="phone-app",
                context="on the road", window_id="EXAMPLE-call-phone-01", richness="text",
                device_profile=ph_prof, feel="phone app, typed text only, mic permission denied",
                inputs=["typed text"], dropped=["timing", "waveform"])
sd = hub.launch(launcher_kind="seeding-script", instance_class="seeded", device="box-offline",
                context="the box", window_id="EXAMPLE-seed-01", richness="text",
                feel="seed text written ahead of time, no live input")
try:
    hub.launch(launcher_kind="seeding-script", instance_class="iris", device="box-offline",
               context="the box", window_id="x", richness="text", feel="x")
except IdentityError as e:
    say(f"  seeding script tried to start an Iris instance -> refused: {e}")
try:
    hub.launch(launcher_kind="iris-launcher", instance_class="iris", device="phone-app",
               context="on the road", window_id="x", richness="text+timing",
               device_profile=ph_prof, feel="x")
except pv.ProvenanceError as e:
    say(f"  phone asked for timing past its permission ceiling -> refused: {e}")
for h in (pc, ph, sd):
    say(f"  {h.instance_id}  is_iris={h.is_iris}")

pc.perceive({"text": "Let's keep the waveform as the first thing to drop."})
ph.perceive({"text": "typed: merge only when Iris says"})
pc.remember("long_call_plan", "Next real test is a 30 to 45 minute headset working call.")
ph.remember("long_call_plan", "Next real test is a 30-45 minute headset working call")
pc.remember("pilot_results_timing", "Pilot's background results come at the next real pause.",
            kind="decision")
ph.remember("pilot_results_timing", "Pilot's background results wait until he asks.",
            kind="decision")
mic = pc.remember("mic_default", "The headset is the default mic.")
sd.remember("mic_default", "The default mic is unknown.")
say("  wrote overlapping memories; each instance sees only itself:",
    len(pc.own_memories()), "on PC,", len(ph.own_memories()), "on phone\n")

say("== 2. Merge control ==")
mc = MergeController(hub)
try:
    mc.propose("drayden", "go")
except MergeRefused as e:
    say(f"  Drayden tries to start a merge -> refused: {e}")
rid = mc.propose(pc, "both example calls are over; time to bring them together")
say(f"  Iris (PC) proposes {rid}")
hid = mc.hold("drayden", "not yet, finish the call first")
say(f"  Drayden says not yet -> {hid}")
say(f"  Iris fires -> {mc.fire(pc, rid)['status']}")
mc.release("drayden", hid)
say(f"  Drayden lifts the hold -> merges so far: {len(list((hub.root / 'merges').glob('*'))) if (hub.root / 'merges').exists() else 0} (release fires nothing)")
res = mc.fire(ph, rid)
say(f"  Iris (phone) fires again -> {res['status']}: {res['path']}\n")

try:
    sd.remember("mic_default", "unknown", supersedes=[mic["mem_id"]], supersede_reason="seed")
except IdentityError as e:
    say(f"== 5. Seeded tries to overwrite an Iris memory -> refused: {e}\n")

say("== 4. Recall after merge ==")
st = rv.Settlements(hub)
mi = rv.build(res["view"], st.entries())
for k in ("long_call_plan", "pilot_results_timing", "mic_default"):
    say(rv.recall(mi, k), "\n")
keep = [m for m in mi["keys"]["pilot_results_timing"]["iris"]
        if mi["records"][m]["window"]["device"] == "phone-app"]
st.settle(ph, mi, "pilot_results_timing", keep=keep,
          reason="EXAMPLE: Drayden confirmed on the call that results wait until Pilot asks")
rid2 = mc.propose(ph, "rebuild after settling")
mi2 = rv.build(mc.fire(ph, rid2)["view"], st.entries())
say("After Iris settles:\n" + rv.recall(mi2, "pilot_results_timing"), "\n")

say("== 7. Where Iris was (places, not people) ==")
for line in rv.whereabouts(mi2):
    say("  " + line)

say("\n== 8. Who is she talking with? (voice + conversation, no roster) ==")
r = idn.IdentityResolver(voice_consent=False)
r.turn("t1", diarized_label="A", voice_features=[0.2, 0.7, 0.1])
say("  before anything is said:", r.resolve("t1")["say"], "| features held:", bool(r._features))
r.observe("t1", "self_identification", "sam", "hey, it's Sam")
say("  after 'hey, it's Sam':", r.resolve("t1")["say"])
say("  saved state:", r.persisted_state())
say("  continuation:", idn.resolve_continuation(
    ["back to the merge brake and provenance"],
    {pc.instance_id: "multi instance merge provenance brake hold",
     ph.instance_id: "grocery list for the weekend"}))
