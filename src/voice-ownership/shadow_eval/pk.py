import sys, json, re
sys.path.insert(0, __import__("pathlib").Path(__file__).parent.as_posix())
import review_lib as L
tid, rx = sys.argv[1], sys.argv[2]
rows = {json.loads(l)["turn_id"]: json.loads(l) for l in open(L.TURNS)}
r = rows[tid]; secs = L.split_packet(open(r["packet_file"]).read())
for k, v in secs.items():
    hits = [l[:150] for l in v.splitlines() if re.search(rx, l, re.I)]
    if hits and k != "message":
        print(f"[{k}] {len(hits)}: " + " || ".join(hits[:3]))
