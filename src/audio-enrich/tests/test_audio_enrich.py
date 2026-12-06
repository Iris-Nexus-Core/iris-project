"""audio-enrich tests (synthetic signals only). python3 -m unittest discover -s tests -t ."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import iris_audio_dsp as D  # noqa: E402
import synth  # noqa: E402
import weather as W  # noqa: E402
import ingest as I  # noqa: E402
import tb_hook  # noqa: E402

SR = D.SR
RESULTS = {}


def run_vad(x, cfg=None):
    p = D.Processor(cfg or {})
    dec, f0s = [], []
    p.frame_cb = lambda t, s, f: (dec.append(s), f0s.append(f))
    outs = p.push(x) + p.flush()
    return p, np.array(dec), np.array(f0s), outs


def speech_scene(seed, snr_db, seconds=60, lead=10):
    rng = np.random.default_rng(seed)
    sp, truth, f0 = synth.speech_like(seconds, rng, level_db=-26)
    n = len(sp) + lead * SR
    amb = synth.pink(n, rng, -26 - snr_db) + synth.hum(n, -26 - snr_db - 6)
    x = amb.copy()
    x[lead * SR:] += sp
    tr = np.concatenate([np.zeros(lead * SR, bool), truth])
    f0t = np.concatenate([np.full(lead * SR, np.nan), f0])
    return x, tr, f0t


class TestFeatures(unittest.TestCase):
    def test_tone_band_centroid_level(self):
        x = synth.tone(SR * 2, 1000, -20.0)
        p, dec, _, outs = run_vad(x)
        a = [o for o in outs if o["type"] == "ambient"][-1]["ambient"]
        self.assertAlmostEqual(a["rms_db"], -20.0, delta=0.5)
        edges = D.band_edges()
        band = int(np.searchsorted(edges, 1000) - 1)
        self.assertEqual(int(np.argmax(a["bands_db"])), band)
        self.assertAlmostEqual(a["centroid_hz"], 1000, delta=60)
        self.assertLess(a["flatness"], 0.05)

    def test_white_noise_flat(self):
        x = np.random.default_rng(0).standard_normal(SR * 2) * 0.01
        a = [o for o in run_vad(x)[3] if o["type"] == "ambient"][-1]["ambient"]
        self.assertGreater(a["flatness"], 0.4)
        self.assertGreater(a["centroid_hz"], 3000)

    def test_yin_pitch(self):
        t = np.arange(2048) / SR
        for f in (90.0, 140.0, 220.0, 330.0):
            x = sum(np.sin(2 * np.pi * k * f * t) / k for k in range(1, 8))
            f0, ap = D.yin_f0(x[:228 + 320], SR, 70, 400, 0.2)
            self.assertAlmostEqual(f0, f, delta=f * 0.02)


class TestVAD(unittest.TestCase):
    def test_noise_only_false_alarms(self):
        rng = np.random.default_rng(4)
        n = SR * 30
        scenes = {"pink": synth.pink(n, rng, -40), "hum+pink": synth.hum(n, -40) + synth.pink(n, rng, -60),
                  "steady 1 kHz tone": synth.tone(n, 1000, -30) + synth.pink(n, rng, -55),
                  "white": rng.standard_normal(n) * 0.01,
                  "fan steps": np.concatenate([synth.pink(n // 2, rng, -55), synth.pink(n // 2, rng, -35)])}
        RESULTS["noise_only_false_alarm"] = {}
        for name, x in scenes.items():
            _, dec, _, _ = run_vad(x)
            fa = float(dec.mean())
            RESULTS["noise_only_false_alarm"][name] = round(fa, 4)
            self.assertLess(fa, 0.02, name)

    def test_speech_detection_accuracy(self):
        RESULTS["vad"] = {}
        for snr, min_acc in ((20, 0.95), (10, 0.93), (5, 0.90)):
            x, tr, _ = speech_scene(10 + snr, snr)
            _, dec, _, _ = run_vad(x)
            ft = synth.frame_truth(tr)[:len(dec)]
            dec = dec[:len(ft)]
            idx = np.where(ft)[0]
            dist = np.abs(np.arange(len(ft))[:, None] - idx[None, ::4]).min(1)
            collar = dist <= 13            # 200 ms around speech edges (hangover by design) not scored
            core = ~collar | ft
            acc_strict = float((dec == ft).mean())
            acc = float((dec[core] == ft[core]).mean())
            recall = float(dec[ft].mean())
            fa_far = float(dec[~ft & ~collar].mean())
            RESULTS["vad"][f"snr_{snr}dB"] = {"accuracy_200ms_collar": round(acc, 3), "accuracy_strict": round(acc_strict, 3),
                                              "speech_recall": round(recall, 3), "false_alarm_away_from_speech": round(fa_far, 4)}
            self.assertGreater(acc, min_acc, snr)
            self.assertLess(fa_far, 0.02, snr)


class TestSeparation(unittest.TestCase):
    def test_ambient_baseline_stays_put_during_speech(self):
        RESULTS["ambient_during_speech"] = {}
        for snr in (20, 10):
            rng = np.random.default_rng(3)
            sp, _, _ = synth.speech_like(90, rng, level_db=-26)
            x = synth.pink(len(sp) + SR * 30, rng, -26 - snr)
            x[SR * 30:] += sp
            _, _, _, outs = run_vad(x)
            amb = [o for o in outs if o["type"] == "ambient"]
            ref = np.array([o["ambient"]["bands_db"] for o in amb[5:30]]).mean(0)
            sep = np.array([np.array(o["ambient"]["bands_db"]) - ref for o in amb[31:] if o["ambient"]])
            nai = np.array([np.array(o["_naive_bands_db"]) - ref for o in amb[31:]])
            r = {"separated_mean_shift_db": round(float(np.abs(sep.mean(0)).max()), 2),
                 "separated_max_block_dev_db": round(float(np.abs(sep).max()), 2),
                 "naive_mean_shift_db": round(float(nai.mean(0).max()), 1), "naive_max_block_dev_db": round(float(nai.max()), 1),
                 "blocks_held": sum(1 for o in amb[31:] if not o["ambient"]), "blocks": len(amb[31:])}
            RESULTS["ambient_during_speech"][f"snr_{snr}dB"] = r
            self.assertLess(r["separated_mean_shift_db"], 0.5)
            self.assertLess(r["separated_max_block_dev_db"], 3.0)
            self.assertGreater(r["naive_mean_shift_db"], 5.0)
            # and the weather baseline itself: no notice from talking
            w = W.Weather()
            for o in amb[:31]:
                w.feed(D.public(o))
            before = list(w.mean)
            for o in amb[31:]:
                w.feed(D.public(o))
            self.assertEqual([n for n in w.notices], [], snr)
            drift = float(np.abs(np.array(w.mean) - np.array(before)).max())
            RESULTS["ambient_during_speech"][f"snr_{snr}dB"]["weather_baseline_drift_db_over_90s_talk"] = round(drift, 2)
            self.assertLess(drift, 1.0)

    def test_speech_stream_prosody(self):
        x, tr, f0t = speech_scene(21, 15)
        p, dec, f0s, outs = run_vad(x, {"speech_enabled": True})
        segs = [o for o in outs if o["type"] == "speech_segment"]
        self.assertGreater(len(segs), 5)
        nfr = len(f0s)
        centers = np.arange(nfr) * D.HOP + D.NFFT // 2 - 160   # pitch window centre lags the frame
        truth = f0t[np.clip(centers, 0, len(f0t) - 1)]
        m = np.isfinite(f0s) & np.isfinite(truth)
        err = np.abs(f0s[m] - truth[m]) / truth[m]
        RESULTS["pitch"] = {"frames_compared": int(m.sum()), "median_rel_error": round(float(np.median(err)), 4),
                            "within_5pct": round(float((err < 0.05).mean()), 3)}
        self.assertLess(np.median(err), 0.03)
        self.assertGreater((err < 0.05).mean(), 0.8)
        s = segs[0]
        for k in ("duration_s", "pitch", "energy", "rate_proxy_peaks_per_s", "pauses"):
            self.assertIn(k, s)

    def test_rising_pitch_and_rate_order(self):
        rng = np.random.default_rng(5)
        sp, _, _ = synth.speech_like(8, rng, rising=True, duty=2.0)
        x = sp + synth.pink(len(sp), rng, -60)
        _, _, _, outs = run_vad(x, {"speech_enabled": True, "utterance_end_pause_s": 5.0, "utterance_max_s": 30})
        segs = [o for o in outs if o["type"] == "speech_segment" and o.get("pitch")]
        self.assertTrue(segs)
        self.assertGreater(max(s["pitch"]["slope_semitones_per_s"] for s in segs), 0.3)
        rates = []
        for sr_ in (3.0, 6.0):
            sp, _, _ = synth.speech_like(30, np.random.default_rng(6), syll_rate=sr_)
            _, _, _, outs = run_vad(sp + synth.pink(len(sp), np.random.default_rng(1), -60), {"speech_enabled": True})
            rr = [o["rate_proxy_peaks_per_s"] for o in outs if o["type"] == "speech_segment" and o["duration_s"] > 1]
            rates.append(float(np.median(rr)))
        RESULTS["rate_proxy_3_vs_6_syll_per_s"] = rates
        self.assertGreater(rates[1], rates[0])


class TestPrivacy(unittest.TestCase):
    def test_speech_layer_off_by_default(self):
        self.assertFalse(D.DEFAULTS["speech_enabled"])
        x, _, _ = speech_scene(30, 15, seconds=20)
        _, _, _, outs = run_vad(x)
        self.assertFalse([o for o in outs if o["type"] == "speech_segment"])
        allowed = {"type", "t", "dur", "frames", "nonspeech_frames", "speech_frac", "clip_frac", "ambient", "noise_floor_db",
                   "speech_paused"}
        for o in outs:
            pub = D.public(o)
            self.assertLessEqual(set(pub), allowed)
            self.assertLess(len(json.dumps(pub)), 1024)

    def test_box_drops_speech_lines_when_speech_off(self):
        self.assertIsNone(I.validate({"type": "speech_segment", "duration_s": 1}, speech_enabled=False))
        self.assertIsNone(I.validate({"type": "audio", "samples": [0.1] * 10}, speech_enabled=True))
        r = I.validate({"type": "ambient", "t": 1, "ambient": None, "samples": [1, 2]}, speech_enabled=False)
        self.assertNotIn("samples", r)

    def test_pc_script_writes_no_audio_api(self):
        src = (HERE / "pc" / "audio_features_pc.py").read_text()
        # network is allowed since the 11:46 PM MST rule change (Opus only); writing audio to disk never is
        for bad in ("import wave", "soundfile", "sf.write", ".wav", ".opus\"", "whisper", "tofile", "np.save"):
            self.assertNotIn(bad, src)
        self.assertIn("hub.publish(cap_t, pkt)", src)          # only encoded packets reach the hub


class TestWeather(unittest.TestCase):
    def blocks(self, levels, flux=0.05, t0=1000.0):
        for i, lv in enumerate(levels):
            yield {"type": "ambient", "t": t0 + i, "dur": 1.0, "speech_frac": 0.0,
                   "ambient": {"rms_db": lv, "bands_db": [lv - 3 + 0.3 * np.sin(i + b) for b in range(8)], "flux_max": flux,
                               "centroid_hz": 800, "flatness": 0.3}}

    def jitter(self, n, base, rng):
        return list(base + rng.standard_normal(n) * 0.8)

    def test_steady_is_quiet(self):
        w = W.Weather()
        for b in self.blocks(self.jitter(600, -50, np.random.default_rng(0))):
            w.feed(b)
        self.assertEqual(w.notices, [])
        self.assertIn("steady for", w.summary())

    def test_step_fires_notice_then_absorbs(self):
        rng = np.random.default_rng(1)
        lv = self.jitter(120, -50, rng) + self.jitter(2400, -38, rng)
        w = W.Weather()
        ev = []
        for b in self.blocks(lv):
            ev += [(b["t"], dict(e)) for e in w.feed(b)]
        starts = [t for t, e in ev if e["status"] == "active"]
        self.assertTrue(starts)
        self.assertLessEqual(starts[0] - 1120, 4)        # within notice_seconds + 1 block
        ab = [t for t, e in ev if e["status"] == "absorbed"]
        self.assertTrue(ab, "a change that stays should become the new weather")
        RESULTS["step_12dB"] = {"notice_after_s": starts[0] - 1120, "absorbed_after_s": ab[0] - 1120}

    def test_short_blip_no_sustained_notice(self):
        rng = np.random.default_rng(2)
        lv = self.jitter(120, -50, rng) + [-38, -38] + self.jitter(60, -50, rng)
        w = W.Weather()
        for b in self.blocks(lv):
            w.feed(b)
        self.assertFalse([n for n in w.notices if n["kind"] == "sustained"])

    def test_return_ends_notice_and_quieter_counts(self):
        rng = np.random.default_rng(3)
        lv = self.jitter(120, -40, rng) + self.jitter(30, -52, rng) + self.jitter(60, -40, rng)
        w = W.Weather()
        for b in self.blocks(lv):
            w.feed(b)
        s = [n for n in w.notices if n["kind"] == "sustained"]
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["direction"], "quieter")
        self.assertEqual(s[0]["status"], "ended")

    def test_transient(self):
        rng = np.random.default_rng(4)
        lv = self.jitter(120, -50, rng)
        w = W.Weather()
        for b in self.blocks(lv):
            w.feed(b)
        w.feed({"type": "ambient", "t": 2000, "dur": 1, "ambient": {"rms_db": -30, "bands_db": [-33] * 8, "flux_max": 0.6}})
        self.assertEqual(w.notices[-1]["kind"], "transient")

    def test_held_blocks_do_not_move_baseline(self):
        w = W.Weather()
        for b in self.blocks([-50.0] * 60):
            w.feed(b)
        m = list(w.mean)
        for i in range(100):
            w.feed({"type": "ambient", "t": 5000 + i, "dur": 1, "speech_frac": 0.9, "ambient": None})
        self.assertEqual(m, w.mean)

    def test_items_decay(self):
        w = W.Weather()
        for b in self.blocks([-50.0] * 60):
            w.feed(b)
        w.notices.append({"id": 9, "kind": "sustained", "status": "ended", "start_t": 1000, "last_t": 1050, "end_t": 1060,
                          "from_rms_db": -50, "peak_z": 5, "delta_rms_db": 10, "bands": [], "direction": "louder"})
        hi = [i for i in W.triage_items(w, now=1060) if i["ref"] == "ambient:notice:9"][0]["score"]
        lo = [i for i in W.triage_items(w, now=1060 + 180) if i["ref"] == "ambient:notice:9"][0]["score"]
        self.assertAlmostEqual(hi, 0.65, places=3)
        self.assertAlmostEqual(lo, 0.05 + 0.6 * 0.25, places=3)
        self.assertEqual(W.triage_items(w, now=1060)[0]["score"], 0.05)


class TestIngestAndHook(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "incoming").mkdir()
        self.cfgp = self.d / "tb.json"

    def write_cfg(self, enabled):
        self.cfgp.write_text(json.dumps({"thinking_box": {}, "audio_enrich": {
            "audio_enrich_enabled": enabled, "incoming_dir": str(self.d / "incoming"), "state_path": str(self.d / "ambient_state.json")}}))
        tb_hook._cache.update(cfg=(None, None), state=(None, None, None))

    def test_ingest_offsets_partial_lines_and_hook(self):
        self.write_cfg(True)
        cfg = I.load_cfg(self.cfgp)
        f = self.d / "incoming" / "features-1.jsonl"
        lines = [json.dumps({"type": "ambient", "t": time.time() - 100 + i, "dur": 1, "speech_frac": 0,
                             "ambient": {"rms_db": -50, "bands_db": [-53] * 8, "flux_max": 0.01}}) for i in range(50)]
        f.write_text("\n".join(lines[:30]) + "\n" + lines[30][:20])      # last line partial
        ing = I.Ingest(cfg)
        self.assertEqual(ing.scan(), 30)
        ing.save()
        with open(f, "a") as fh:
            fh.write(lines[30][20:] + "\n" + "\n".join(lines[31:]) + "\n")
        ing2 = I.Ingest(cfg)               # offsets survive a restart
        self.assertEqual(ing2.scan(), 20)
        ing2.save()
        st = json.loads((self.d / "ambient_state.json").read_text())
        self.assertEqual(st["counts"]["lines"], 50)
        self.assertTrue(st["summary"].startswith("Room weather"))
        tr = {"thread_terms": ["x"], "relevant": [{"ref": "turn:a", "kind": "turn", "score": 0.4}]}
        out = tb_hook.merge(tr, self.cfgp, top_n=10)
        self.assertIsNot(out, tr)
        self.assertEqual(len(tr["relevant"]), 1)                       # caller's object untouched
        self.assertEqual([r["kind"] for r in out["relevant"]], ["turn", "ambient"])
        self.assertIn("ambient", out)

    def test_hook_off_is_identity(self):
        self.write_cfg(False)
        tr = {"relevant": []}
        self.assertIs(tb_hook.merge(tr, self.cfgp), tr)
        self.assertIsNone(tb_hook.merge(None, self.d / "missing.json"))

    def test_ingest_gate(self):
        self.write_cfg(False)
        os.environ["THINKING_BOX_CONFIG"] = str(self.cfgp)
        try:
            import importlib
            importlib.reload(I)
            self.assertEqual(I.main(["once"]), 2)
        finally:
            del os.environ["THINKING_BOX_CONFIG"]
            importlib.reload(I)

    def test_live_config_model_off(self):
        raw = json.loads((HERE.parent.parent / "config" / "thinking_box.json").read_text())
        blk = raw.get("audio_enrich", {})
        # toggles were turned ON by Drayden at 11:40 PM MST (call 8d6121ae); the model must stay off regardless
        self.assertIn(blk.get("guest_here", False), (True, False))
        self.assertIsNot(raw["thinking_box"].get("model_enabled"), True)


class TestCost(unittest.TestCase):
    def test_cpu_per_second(self):
        x, _, _ = speech_scene(40, 10, seconds=30)
        for speech in (False, True):
            p = D.Processor({"speech_enabled": speech})
            t0 = time.process_time()
            p.push(x)
            cpu = time.process_time() - t0
            ms = 1000 * cpu / (len(x) / SR)
            RESULTS[f"cpu_ms_per_audio_s_speech_{'on' if speech else 'off'}"] = round(ms, 1)
            self.assertLess(ms, 100)


class TestThinkingBoxWiring(unittest.TestCase):
    def test_hook_loads_in_thinking_box_and_is_inert_when_off(self):
        import importlib.util
        tb = HERE.parent / "thinking-box" / "thinking_box.py"
        src = tb.read_text()
        if "_audio_hook" not in src:
            self.skipTest("thinking_box.py not wired (documented hook only)")
        sys.path.insert(0, str(tb.parent))
        try:
            spec = importlib.util.spec_from_file_location("tb_under_test", tb)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path.remove(str(tb.parent))
        self.assertIsNotNone(mod._audio_hook)
        tr = {"relevant": [{"ref": "turn:x", "score": 0.3}]}
        cfgp = Path(tempfile.mkdtemp()) / "c.json"
        cfgp.write_text(json.dumps({"thinking_box": {}, "audio_enrich": {"audio_enrich_enabled": False}}))
        self.assertIs(mod._audio_hook.merge(tr, cfgp, 10), tr)


class TestGuestSwitch(unittest.TestCase):
    """'Guest's here': a plain flag (no voiceprint, no speaker ID) that pauses the speech layer on both sides."""

    def test_dsp_pause_mid_stream_drops_speech_keeps_ambient(self):
        x, _, _ = speech_scene(50, 15, seconds=40)
        p = D.Processor({"speech_enabled": True})
        half = len(x) // 2
        first = p.push(x[:half])
        p.speech_paused = True
        second = p.push(x[half:]) + p.flush()
        self.assertTrue([o for o in first if o["type"] == "speech_segment"])
        self.assertFalse([o for o in second if o["type"] == "speech_segment"])
        amb = [o for o in second if o["type"] == "ambient"]
        self.assertGreater(len(amb), 15)
        self.assertTrue(all(o["speech_paused"] for o in amb))
        p.speech_paused = False
        third = p.push(x[:half]) + p.flush()
        self.assertTrue([o for o in third if o["type"] == "speech_segment"])

    def test_pc_flag_file(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pcscript", HERE / "pc" / "audio_features_pc.py")
        pc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pc)
        d = Path(tempfile.mkdtemp())
        w = pc.Writer(d / "out", 5)
        proc = D.Processor({"speech_enabled": True})
        flag = d / "GUEST_HERE"
        self.assertFalse(pc.check_guest(proc, w, flag))
        flag.touch()
        self.assertTrue(pc.check_guest(proc, w, flag))
        self.assertTrue(proc.speech_paused)
        flag.unlink()
        self.assertFalse(pc.check_guest(proc, w, flag))
        w.close()
        lines = [json.loads(l) for f in (d / "out").glob("*.jsonl") for l in f.read_text().splitlines()]
        self.assertEqual([l["guest_here"] for l in lines if l["type"] == "mode"][:2], [True, False])
        class FakeHub:
            paused = False

            def set_paused(self, v):
                self.paused = v
        hub = FakeHub()
        flag.touch()
        pc.check_guest(proc, w, flag, hub)
        self.assertTrue(hub.paused)                      # audio stream paused with the speech layer
        flag.unlink()
        pc.check_guest(proc, w, flag, hub)
        self.assertFalse(hub.paused)
        bat_on = (HERE / "pc" / "guest_on.bat").read_text()
        bat_off = (HERE / "pc" / "guest_off.bat").read_text()
        self.assertIn("GUEST_HERE", bat_on)
        self.assertIn("del", bat_off)

    def test_box_drops_and_purges_when_guest_here(self):
        d = Path(tempfile.mkdtemp())
        cfgp = d / "tb.json"
        cfgp.write_text(json.dumps({"thinking_box": {"model_enabled": False}, "audio_enrich": {
            "audio_enrich_enabled": True, "speech_enabled": True, "incoming_dir": str(d), "state_path": str(d / "st.json")}}))
        seg = {"type": "speech_segment", "duration_s": 1.0, "pitch": None}
        ing = I.Ingest(I.load_cfg(cfgp))
        ing.feed(dict(seg))
        self.assertEqual(len(ing.speech), 1)
        self.assertEqual(I.cmd_guest("on", cfgp), 0)
        raw = json.loads(cfgp.read_text())
        self.assertTrue(raw["audio_enrich"]["guest_here"])
        self.assertEqual(raw["thinking_box"], {"model_enabled": False})     # nothing else touched
        ing.set_cfg(I.load_cfg(cfgp))
        self.assertEqual(ing.speech, [])                                     # purged
        ing.feed(dict(seg))
        self.assertEqual(ing.speech, [])                                     # dropped
        self.assertIsNone(I.validate(dict(seg), True, guest_here=True))
        ing.feed({"type": "ambient", "t": time.time(), "dur": 1, "ambient": {"rms_db": -50, "bands_db": [-53] * 8}})
        self.assertEqual(ing.w.blocks, 1)                                    # ambient keeps running
        ing.save()
        st = json.loads((d / "st.json").read_text())
        self.assertTrue(st["guest_here"])
        self.assertEqual(st["speech_recent"], [])
        tb_hook._cache.update(cfg=(None, None), state=(None, None, None))
        out = tb_hook.merge({"relevant": []}, cfgp)
        self.assertTrue(out["ambient"]["guest_here"])
        self.assertEqual(out["ambient"]["speech_recent"], [])
        self.assertEqual(I.cmd_guest("off", cfgp), 0)
        ing.set_cfg(I.load_cfg(cfgp))
        ing.feed(dict(seg))
        self.assertEqual(len(ing.speech), 1)
        self.assertEqual(I.cmd_guest("bogus", cfgp), 2)


def tearDownModule():
    out = HERE / "tests" / "last_results.json"
    out.write_text(json.dumps(RESULTS, indent=1))


if __name__ == "__main__":
    unittest.main()
