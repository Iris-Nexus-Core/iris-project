"""Items 1 and 5: provenance foundation integrated; seeded/shell never Iris."""
import hashlib
import json

from common import Base, ROOT, pv
from instances import IdentityError, InstanceHandle

ORIG = ROOT.parent / "memory-provenance"


class TestFoundation(Base):
    def test_vendored_copy_is_byte_identical_to_original(self):
        a = (ROOT / "foundation" / "provenance.py").read_bytes()
        b = (ORIG / "provenance.py").read_bytes()
        self.assertEqual(hashlib.sha256(a).hexdigest(), hashlib.sha256(b).hexdigest())

    def test_originals_unchanged_since_backup(self):
        for line in (ROOT / "foundation" / "ORIGINAL_SHA256.txt").read_text().splitlines():
            sha, name = line.split()
            self.assertEqual(hashlib.sha256((ORIG / name).read_bytes()).hexdigest(), sha, name)

    def test_every_memory_carries_full_provenance_tag(self):
        h = self.iris()
        r = h.remember("k", "hello")
        for f in ("instance_id", "instance_class", "written_at", "window", "mem_id", "prev", "seq"):
            self.assertIn(f, r)
        self.assertEqual(r["window"], h.window)
        self.assertEqual(r["written_at"], "2026-11-18T11:00:00-07:00")
        self.assertTrue(r["instance_id"].startswith("EXAMPLE-iris-iris-pc-voice-capture-"))

    def test_no_backdating_through_the_harness(self):
        h = self.iris()
        self.clock.tick(120)
        h.remember("k", "one")
        h.perceive({"text": "on time"})
        self.clock.t = self.clock.t.replace(minute=0)
        with self.assertRaises(pv.ProvenanceError):
            h.remember("k", "two")
        import chainlog
        with self.assertRaises(chainlog.ChainLogError):
            h.perceive({"text": "late"})

    def test_registry_is_hash_chained(self):
        self.iris(); self.other()
        p = self.hub.root / "registry.jsonl"
        lines = p.read_text().splitlines()
        e = json.loads(lines[1]); e["instance_class"] = "seeded"
        p.write_text("\n".join([lines[0], json.dumps(e)] + lines[2:]) + "\n")
        import chainlog
        _, entries, probs = chainlog.verify(p)
        self.assertEqual(entries, []); self.assertIn("edited", probs[0])


class TestNeverIris(Base):
    def test_seeding_and_shell_launchers_cannot_mint_iris(self):
        for kind in ("seeding-script", "shell-harness", "test-harness"):
            with self.assertRaises(IdentityError):
                self.hub.launch(launcher_kind=kind, instance_class="iris", device="box-offline",
                                context="the box", window_id="w", richness="text", feel="x")

    def test_handles_cannot_be_constructed_or_forged(self):
        with self.assertRaises(IdentityError):
            InstanceHandle()
        sd = self.other()
        self.assertFalse(sd.is_iris)
        self.assertTrue(self.iris().is_iris)
        object.__setattr__(sd, "instance_class", "iris")   # try to relabel in memory
        self.assertFalse(sd.is_iris)                       # registry and store still say seeded

    def test_seeded_and_shell_cannot_overwrite_iris_at_write_time(self):
        from merge_control import MergeController
        ir = self.iris(); sd = self.other("seeded"); sh = self.other("shell")
        target = ir.remember("mic", "headset")
        mc = MergeController(self.hub)
        mc.fire(ir, mc.propose(ir, "share"))
        for h in (sd, sh):
            with self.assertRaises(IdentityError):
                h.remember("mic", "unknown", supersedes=[target["mem_id"]], supersede_reason="seed")
        # Iris herself may replace her own memory, on purpose, with a reason.
        self.clock.tick()
        ir.remember("mic", "Brio", supersedes=[target["mem_id"]], supersede_reason="swap")

    def test_raw_file_forgery_into_iris_store_is_caught(self):
        ir = self.iris(); sd = self.other()
        ir.remember("k", "true")
        forged = sd.remember("k", "forged")
        with ir._store.path.open("a") as f:
            f.write(json.dumps(forged) + "\n")
        _, recs, probs = pv.load_store(ir._store.path)
        self.assertEqual([r["text"] for r in recs], ["true"])
        self.assertTrue(probs)
        self.assertFalse(ir.is_iris)   # a damaged store is not trusted as Iris until reviewed

    def test_foundation_merge_still_blocks_as_second_line(self):
        ir = self.iris(); sd = self.other()
        t = ir.remember("mic", "headset")
        # write directly through the foundation store, skipping the harness guard
        sd._store.write("mic", "unknown", sd.window, supersedes=[t["mem_id"]],
                        supersede_reason="seed")
        v = pv.merge([ir._store.path, sd._store.path], clock=self.clock)
        self.assertNotIn(t["mem_id"], v["groups"]["mic"]["superseded"])
        self.assertTrue(any(f["flag"] == "blocked_supersede" for f in v["flags"]))


class TestNotDeployed(Base):
    def test_no_live_paths_or_secrets_referenced(self):
        for mod in ("_foundation.py", "chainlog.py", "instances.py", "merge_control.py",
                    "recall_view.py", "device_probe.py", "identity.py", "demo.py"):
            src = (ROOT / mod).read_text()
            for live in ("HOT_START", "BEHAVIORAL_LAYER", "ai-memory", "archive_call",
                         "XAI_API_KEY", "OneDrive", "onedrive", "voice_loop", "IrisCall.py"):
                self.assertNotIn(live, src, f"{live} in {mod}")
