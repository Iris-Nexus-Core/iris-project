"""Retrospective seeds overlay survives a warm-thread rebuild (Dec 5, 2026).
Runs warm_thread.build() against a temp warm dir with synthetic rows; never touches the live warm thread or the chain.
Run: python3 tests/test_retro_overlay.py
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
import warm_thread as WT  # noqa: E402


def _rows():
    def row(key, t, role, text, surf="chat"):
        return {"key": key, "time": t, "time_src": t, "surface": surf, "role": role, "speaker_raw": role,
                "kind": "message", "text": text, "_scored_as": "Drayden" if role == "drayden" else "Iris",
                "source": {"file": "synthetic", "line": 1, "address": key, "stretch": "s-test"}}
    return [row("chat:a", "2026-12-05T13:00:00-07:00", "drayden", "Remember this, it matters to me."),
            row("chat:b", "2026-12-05T13:00:05-07:00", "iris", "I will hold it, word for word."),
            row("chat:c", "2026-12-05T13:00:09-07:00", "drayden", "ok")]


def run() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="retro-test-"))
    orig = {k: getattr(C, k) for k in ("WARM", "WARM_META", "WARM_VIEW", "RETRO_WEIGHTS")}
    orig_rows = (WT.call_rows, WT.chat_rows)
    try:
        C.WARM, C.WARM_META, C.WARM_VIEW = tmp / "w.jsonl", tmp / "m.json", tmp / "v.md"
        C.RETRO_WEIGHTS = tmp / "retro.json"
        WT.call_rows, WT.chat_rows = (lambda days=7: []), _rows
        WT.build({"cycle": 1, "sha": "x"}, {})                      # first build: no overlay yet
        first = [json.loads(l) for l in C.WARM.read_text().splitlines()]
        assert all("retro" not in r["weight"] for r in first)
        sha = {r["key"]: r["text_sha"] for r in first}
        C.write_json(C.RETRO_WEIGHTS, {"by": "test", "seeded_at": "now", "entries": {
            "chat:a": {"text_sha": sha["chat:a"], "score": 0.9, "reasons": ["emotional"]},
            "chat:b": {"text_sha": sha["chat:b"], "score": 0.7, "reasons": ["reply"]},
            "chat:c": {"text_sha": "deadbeefdeadbeef", "score": 0.5, "reasons": ["stale"]},   # sha mismatch -> not applied
            "chat:zz": {"text_sha": "0", "score": 1.0, "reasons": ["gone"]}}})
        meta = WT.build({"cycle": 2, "sha": "y"}, {})               # rebuild (what a chain commit does)
        second = [json.loads(l) for l in C.WARM.read_text().splitlines()]
        by = {r["key"]: r for r in second}
        assert by["chat:a"]["weight"]["retro"]["score"] == 0.9
        assert by["chat:b"]["weight"]["retro"]["score"] == 0.7
        assert "retro" not in by["chat:c"]["weight"], "sha mismatch must not apply"
        assert meta["counts"]["retro"] == {"overlay_entries": 4, "applied": 2, "sha_mismatch": 1,
                                           "overlay_keys_absent": 1, "lines_without_retro": 1}, meta["counts"]["retro"]

        def strip(r):
            d = {k: v for k, v in r.items() if k != "weight"}
            d["landing"] = {k: r["weight"][k] for k in ("level", "kinds", "weight", "label", "rules")}
            return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()
        assert [strip(r) for r in first] == [strip(r) for r in second], "content/landing changed"
        WT.build({"cycle": 3, "sha": "z"}, {})                      # and again: seeds still there
        third = {json.loads(l)["key"]: json.loads(l) for l in C.WARM.read_text().splitlines()}
        assert third["chat:a"]["weight"]["retro"]["score"] == 0.9
        assert "{retro:0.9}" in C.WARM_VIEW.read_text()
        print("test_retro_overlay: OK (3 builds; seeds survive; landing + content byte-identical; mismatch skipped)")
    finally:
        for k, v in orig.items():
            setattr(C, k, v)
        WT.call_rows, WT.chat_rows = orig_rows


if __name__ == "__main__":
    run()
