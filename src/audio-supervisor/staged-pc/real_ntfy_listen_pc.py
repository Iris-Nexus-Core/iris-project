"""PC-side listen test on a throwaway ntfy topic with a test key (NOT the live channel; the live helper is untouched).
argv: old|new seconds topic. Writes results to <stage>\\real_<which>.json."""
import json, sys, threading, time
from pathlib import Path
STAGE = Path(__file__).resolve().parent
AF = STAGE.parent
which, secs, topic = sys.argv[1], float(sys.argv[2]), sys.argv[3]
sys.path[:] = [x for x in sys.path if Path(x or ".").resolve() != STAGE]
sys.path[:0] = [str(STAGE)] if which == "new" else []
sys.path.append(str(AF))
import pipe_helper as h, pipe_control as pc, cortex_duties
assert (Path(h.__file__).parent == STAGE) == (which == "new"), h.__file__
pc.topic = lambda token: topic
h.LOG = STAGE / f"real_{which}.log"
if hasattr(h, "HEARTBEAT"): h.HEARTBEAT = STAGE / f"real_{which}_hb.json"
class D:
    watch = {"call_open": False}
    def loop(self, stop_file=None): pass
cortex_duties.Duties = D
got = []
h.handle_cmd = lambda token, obj, start_fn=None: got.append((round(time.time(), 1), obj["cmd"]))
stop = STAGE / f"STOP_{which}"
stop.unlink() if stop.exists() else None
t = threading.Thread(target=h.listen_loop, args=("k" * 64,), kwargs={"stop": stop}, daemon=True); t.start()
time.sleep(secs); stop.write_text("x")
log = h.LOG.read_text() if h.LOG.exists() else ""
(STAGE / f"real_{which}.json").write_text(json.dumps({"which": which, "seconds": secs, "module": h.__file__,
    "listen_errors": log.count("listen loop error"), "received": got, "log": log.strip().splitlines()[-6:]}, indent=1))
