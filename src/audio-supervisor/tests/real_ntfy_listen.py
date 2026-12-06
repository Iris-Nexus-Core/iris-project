"""Real ntfy.sh listen test on a throwaway topic (random name, test token; not the live channel). argv: old|new seconds topic"""
import json, sys, threading, time
from pathlib import Path
which, secs, topic = sys.argv[1], float(sys.argv[2]), sys.argv[3]
base = Path("/workspace/iris/jobs/audio-supervisor/staged-pc") if which == "new" else Path("/workspace/iris/jobs/audio-enrich/pc")
sys.path[:0] = [str(base), "/workspace/iris/jobs/audio-enrich/pc"]
import pipe_helper as h, pipe_control as pc, cortex_duties
pc.topic = lambda token: topic
h.LOG = Path(f"/tmp/helpertest/real_{which}.log"); h.LOG.unlink(missing_ok=True)
if hasattr(h, "HEARTBEAT"): h.HEARTBEAT = Path(f"/tmp/helpertest/real_{which}_hb.json")
class D:
    watch = {"call_open": False}
    def loop(self, stop_file=None): pass
cortex_duties.Duties = D
got = []
h.handle_cmd = lambda token, obj, start_fn=None: got.append((round(time.time(), 1), obj["cmd"]))
stop = Path(f"/tmp/helpertest/STOP_{which}"); stop.unlink(missing_ok=True)
t = threading.Thread(target=h.listen_loop, args=("k" * 64,), kwargs={"stop": stop}, daemon=True); t.start()
time.sleep(secs); stop.write_text("x")
log = h.LOG.read_text() if h.LOG.exists() else ""
print(json.dumps({"which": which, "seconds": secs, "listen_errors": log.count("listen loop error"),
                  "received": got, "log_tail": log.strip().splitlines()[-3:]}))
