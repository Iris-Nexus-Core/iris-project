"""Staged pipe_helper.py channel tests: fake network (fallback, backoff, quota guard) + optional real ntfy keepalive run."""
import io, json, os, sys, threading, time, uuid
from pathlib import Path
STAGED = Path(__file__).resolve().parents[1] / "staged-pc"
sys.path[:0] = [str(STAGED), str(Path(__file__).resolve().parents[2] / "audio-enrich" / "pc")]
import pipe_helper as h
import pipe_control as pc
h.LOG = Path("/tmp/helpertest/helper_test.log"); h.HEARTBEAT = Path("/tmp/helpertest/hb.json")
TOK = "t" * 64
res = {}

# --- quota guard
calls = []
h._QUOTA.update(at=0.0)
st = {}
ok = h.publish_status_guarded(TOK, st, publish=lambda *a, **k: calls.append(1), quota=lambda: (0, 1795867694))
res["quota_low_skips_publish"] = (ok is False and calls == [] and "publish_skipped" in st)
class E429(Exception):
    code = 429
def p429(*a, **k): calls.append(1); raise E429()
st = {}
ok = h.publish_status_guarded(TOK, st, publish=p429, quota=lambda: (100, None), sleep=lambda s: None)
res["429_no_retry"] = (ok is False and len(calls) == 1)
calls.clear(); n = {"i": 0}
def pflaky(*a, **k):
    n["i"] += 1
    if n["i"] == 1: raise TimeoutError()
ok = h.publish_status_guarded(TOK, {}, publish=pflaky, quota=lambda: (100, None), sleep=lambda s: None)
res["transient_error_retried"] = (ok is True and n["i"] == 2)

# --- fake network: stream fails 3x -> poll fallback delivers the command; then stream resumes
got = []
h.handle_cmd = lambda token, obj, start_fn=None: got.append(obj["cmd"])
h.POLL_EVERY_S = 0.05; h.POLL_WINDOW_S = 0.3; h.LISTEN_BACKOFF_S = (0.01,)
import cortex_duties
class D:
    watch = {"call_open": False}
    def loop(self, stop_file=None): pass
cortex_duties.Duties = D
msg = pc.seal(TOK, {"type": "cmd", "cmd": "status", "nonce": "n1", "t": time.time()})
seq = {"stream": 0, "poll": 0, "urls": []}
STOP = Path("/tmp/helpertest/STOP"); STOP.unlink(missing_ok=True)
class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): pass
def fake_urlopen(req, timeout=None):
    url = req.full_url if hasattr(req, "full_url") else req
    seq["urls"].append((url.split("/json")[1], timeout))
    if "poll=1" in url:
        seq["poll"] += 1
        return Resp((json.dumps({"event": "message", "time": int(time.time()), "message": msg}) + "\n").encode())
    seq["stream"] += 1
    if seq["stream"] == 1:
        raise TimeoutError("timed out")          # silent stream -> straight to polls
    STOP.write_text("x")
    return Resp(b'{"event":"keepalive"}\n')
h.urllib.request.urlopen = fake_urlopen
t = threading.Thread(target=h.listen_loop, args=(TOK,), kwargs={"stop": STOP}); t.start(); t.join(10)
res["fallback_poll_delivered_once"] = (got == ["status"])     # nonce dedupe across several polls
res["stream_timeout_used"] = any(to == h.LISTEN_TIMEOUT_S for u, to in seq["urls"] if "poll" not in u)
res["stream_retried_after_poll"] = seq["stream"] >= 2
res["silent_stream_switches_to_poll_at_once"] = seq["urls"][1][0].find("poll=1") >= 0
hb = json.loads(h.HEARTBEAT.read_text()); res["heartbeat_written"] = "mode" in hb and "errors_total" in hb
log = h.LOG.read_text()
res["errors_summarized_not_spammed"] = log.count("listen loop error") <= 3
print(json.dumps(res, indent=1)); print("HELPER CHANNEL FAKE TESTS:", "PASS" if all(res.values()) else "FAIL")
