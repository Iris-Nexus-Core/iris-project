"""Consume path: config/mic_text_source.json switch. Temp config/ack/shm via env; never the live files."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="micsrc-test-"))
os.environ["IRIS_MIC_SOURCE_CONFIG"] = str(TMP / "mic_text_source.json")
os.environ["IRIS_MIC_SOURCE_ACK"] = str(TMP / "ack.json")
os.environ["SHADOW_SHM"] = str(TMP / "shm")
(TMP / "shm").mkdir()
VO = Path("/workspace/iris/jobs/voice-ownership")
sys.path[:0] = [str(VO), str(VO.parent)]
from shadow_pipeline import shadow_watcher as W  # noqa: E402
from context_packager import mic_source as MS, echo_guard as EG  # noqa: E402

CFG = TMP / "mic_text_source.json"


def setsrc(s):
    CFG.write_text(json.dumps({"source": s}))


class T(unittest.TestCase):
    def setUp(self):
        for p in (CFG, TMP / "ack.json"):
            if p.exists():
                p.unlink()
        MS._last_ack.update(src=None, t=0.0)

    def test_default_and_off_is_box(self):
        self.assertEqual(W.WORDS, TMP / "shm" / "words.jsonl")        # no config file
        setsrc("box_asr")
        self.assertEqual(W.WORDS, TMP / "shm" / "words.jsonl")
        self.assertEqual(W.mic_words(watcher=True), TMP / "shm" / "words.jsonl")
        CFG.write_text("{not json")
        self.assertEqual(W.WORDS, TMP / "shm" / "words.jsonl")

    def test_on_needs_watcher_ack(self):
        setsrc("pc_text")
        self.assertEqual(W.WORDS, TMP / "shm" / "words.jsonl")        # old/absent watcher: stay on box
        self.assertEqual(W.mic_words(watcher=True), TMP / "shm" / "words_pc.jsonl")   # new watcher acks
        self.assertEqual(W.WORDS, TMP / "shm" / "words_pc.jsonl")
        (TMP / "ack.json").write_text(json.dumps({"source": "pc_text", "pid": 999999, "t": time.time()}))
        self.assertEqual(W.WORDS, TMP / "shm" / "words.jsonl")        # dead watcher pid -> box

    def test_never_both(self):
        # box log has his words; PC log has the same words. Only the selected file is read.
        now = time.time()
        rec = lambda t, txt: json.dumps({"kind": "final", "box_unix_s": t, "text": txt, "words": [{"word": "x", "start": t - .5, "end": t - .2, "lag_s": .2}]})
        (TMP / "shm" / "words.jsonl").write_text(rec(now - 6, "box words one two three") + "\n" + json.dumps({"kind": "final", "box_unix_s": now - 5, "text": "", "words": []}) + "\n")
        (TMP / "shm" / "words_pc.jsonl").write_text(rec(now - 6, "pc words one two three") + "\n" + json.dumps({"kind": "final", "box_unix_s": now - 5, "text": "", "words": [], "heartbeat": True}) + "\n")
        for src, want in (("box_asr", "box words one two three"), ("pc_text", "pc words one two three")):
            setsrc(src)
            f = W.read_finals(W.mic_words(watcher=True))
            turns = W.segment_turns(EG.filter_finals(f, []), [], now - 60, now, gap=2.0)
            self.assertEqual([t["text"] for t in turns], [want])
            self.assertEqual(W.WORDS.name, MS.FILES[src])


if __name__ == "__main__":
    unittest.main(verbosity=1)
