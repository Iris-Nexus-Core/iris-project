#!/usr/bin/env python3
"""Build sandbox copies of HOT_START grown to target sizes with realistic filler, plus complexity variants.
Never writes outside /workspace/iris/jobs/load-probe/sandbox. The live file is opened read-only."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import hashlib, random, re, sys
from pathlib import Path
LIVE = Path(f"{PROJECT_ROOT}/ai-memory/hot/HOT_START.txt")
SB = Path(f"{PROJECT_ROOT}/jobs/load-probe/sandbox")
SB.mkdir(parents=True, exist_ok=True)
base = LIVE.read_bytes()
assert hashlib.sha256(base).hexdigest().startswith("1933f48b"), "live HOT_START changed; abort"
text = base.decode("utf-8")
lines = text.splitlines()
# realistic entry pool: existing bullet entries of the live file
pool = [l for l in lines if l.startswith("- ") and len(l) > 60]
rng = random.Random(20261117)
SENT = "# END_OF_HOT_START sentinel size={size} variant={v}"
GROW_AT = text.index("## CONTEXT MAP")

def entry(i):
    src = rng.choice(pool)
    name, _, rest = src[2:].partition(":")
    return f"- probe_{i:04d}_{name.strip()[:24]}:{rest}"

def finish(body, size, v):
    s = SENT.format(size=size, v=v)
    return body + s + "\n"

def grow(size, v="flat"):
    head, tail = text[:GROW_AT], text[GROW_AT:]
    add = "## PROBE FILL (sandbox only; synthetic entries resampled from live HOT_START bullets)\n"
    i = 0
    while True:
        cand = head + add + "\n" + tail
        fixed = len((finish(cand, size, v)).encode())
        if fixed >= size:
            break
        add += entry(i) + "\n"; i += 1
    # trim add to land on exact target size
    cand = head + add + "\n" + tail
    out = finish(cand, size, v)
    over = len(out.encode()) - size
    if over > 0:
        add_lines = add.splitlines(keepends=True)
        last = add_lines[-1]
        cut = last[:-1].encode()[:max(0, len(last.encode()) - 1 - over)].decode("utf-8", "ignore") + "\n"
        add = "".join(add_lines[:-1]) + cut
        out = finish(head + add + "\n" + tail, size, v)
    return out

SIZES = [15382, 16000, 16384, 16400, 17000, 20000, 24000, 32000, 48000, 64000, 96000, 128000, 256000]
manifest = []
for s in SIZES:
    if s == 15382:
        out = text  # exact live copy (no sentinel) -> last line is the real tail
        p = SB / "size_015382_livecopy.txt"
    else:
        out = grow(s)
        p = SB / f"size_{s:06d}.txt"
    p.write_text(out, encoding="utf-8")
    manifest.append((p.name, len(out.encode()), out.count("\n")))

# complexity variants at fixed sizes: same byte count, different structure
def variant(size, kind):
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", text)
    w = lambda n: " ".join(rng.choice(words) for _ in range(n))
    hdr = f"# HOT_START complexity variant={kind} (sandbox)\n"
    body = []
    k = 0
    def cur():
        return len((hdr + "".join(body) + SENT.format(size=size, v=kind) + "\n").encode())
    while cur() < size:
        k += 1
        if kind == "flat":
            body.append(f"- item_{k}: {w(14)}\n")
        elif kind == "nested":
            d = k % 6
            body.append(("#" * (2 + d % 3) + f" sec {k}\n") if d == 0 else ("  " * d + f"- n{k}: {w(9)}\n"))
        elif kind == "xref":
            refs = " ".join(f"(see §{rng.randint(1,99)}.{rng.randint(1,9)}, AM:hot/where_we_are.md:{rng.randint(1,400)}, call-2026-11-1{rng.randint(0,7)}-0{rng.randint(1,9)}.txt@{rng.randint(1,12)}:{rng.randint(10,59)})" for _ in range(2))
            body.append(f"- x{k}: {w(4)} {refs}\n")
        elif kind == "short":
            body.append(f"- s{k}: {w(3)}\n")
        elif kind == "long":
            body.append(f"- L{k}: {w(380)}\n")
        elif kind == "oneline":
            body.append(w(50) + " ")
    out = hdr + "".join(body)
    if kind == "oneline":
        out += "\n"
    out += SENT.format(size=size, v=kind) + "\n"
    b = out.encode()
    if len(b) > size:  # trim from the body end, keep sentinel
        sent = (SENT.format(size=size, v=kind) + "\n").encode()
        keep = b[: len(b) - len(sent)][: size - len(sent)]
        keep = keep.decode("utf-8", "ignore").rstrip(" ")
        keep = keep + ("\n" if not keep.endswith("\n") else "")
        out = keep + sent.decode()
        while len(out.encode()) < size:
            out = out[: -len(sent)] .rstrip("\n") + "x\n" + sent.decode()
    return out

for size in (16384, 65536):
    for kind in ("flat", "nested", "xref", "short", "long", "oneline"):
        out = variant(size, kind)
        p = SB / f"cx_{size:06d}_{kind}.txt"
        p.write_text(out, encoding="utf-8")
        manifest.append((p.name, len(out.encode()), out.count("\n")))
for m in manifest:
    print(*m, sep="\t")

# exact-size fix-up for complexity variants (drop chars just before the final newline of the body)
for p in sorted(SB.glob("cx_*.txt")):
    size = int(p.name.split("_")[1])
    t = p.read_text(encoding="utf-8")
    body, sent = t.rsplit("# END_OF_HOT_START", 1)
    sent = "# END_OF_HOT_START" + sent
    while len((body + sent).encode()) > size:
        body = body[:-2] + "\n" if body.endswith("\n") else body[:-1]
    p.write_text(body + sent, encoding="utf-8")
    print("fixed", p.name, len((body + sent).encode()))
