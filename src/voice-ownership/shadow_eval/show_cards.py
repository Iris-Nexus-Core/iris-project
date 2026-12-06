import sys, json
sys.path.insert(0, __import__("pathlib").Path(__file__).parent.as_posix())
import review_lib as L
which, start, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
sel = json.load(open(L.EVAL / "review_sample_2026-12-01.json"))
ids = sel[which][start:start + n]
rows = {json.loads(l)["turn_id"]: json.loads(l) for l in open(L.TURNS)}
t0 = min(rows[i]["unix"] for i in ids); t1 = max(rows[i]["unix"] for i in ids)
tl = L.build_timeline(t0 - 3600, t1 + 600)
idx = L.Index(tl + L.load_hot_cache())
for i in ids:
    r = rows[i]
    a = L.analyze(r, open(r["packet_file"]).read(), tl, idx)
    print(L.card(r, a, tl, open(r["packet_file"]).read())); print()
