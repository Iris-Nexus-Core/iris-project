"""F9 Verified-claim gate, Iris side: no "done / saved / built / passing" claim without evidence.

Follows the base rule (base_agent_beta.tools / loop: a step is `ok` only when the tool said ok and
its verify passed; stubs and failures are never recorded as success), applied to Iris's spoken and
written status claims. Built from today's false claims (Wins and Misses log, call 592b9474):
"The three quotes ... are all saved now" (11:22:39, two were saved) and "Eight of nine phases
behind us" (11:08:53, phase 8 had just been restarted, BUILD_PHASE was 7).

Every check is read-only: it lists folders, reads a file's text, or reads a test-output file.
Verdicts: "verified" (evidence agrees), "contradicted" (evidence disagrees: do not say it),
"unverified" (no evidence was named: say "I'll check", not "done").
"""
import fnmatch
import re
from datetime import datetime
from pathlib import Path

CLAIM_WORDS = re.compile(r"\b(saved|built|done|finished|complete[d]?|passing|passes|passed|pass|wired|deployed|"
                         r"behind us|in the folder|uploaded|running)\b", re.I)
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
       "all": None}


def is_claim(sentence: str) -> bool:
    return bool(CLAIM_WORDS.search(sentence or ""))


def _num(tok: str):
    tok = (tok or "").lower()
    return int(tok) if tok.isdigit() else NUM.get(tok)


# ---- evidence checks (each returns (verdict, detail)) --------------------------------------------
def check_files(folder, names=None, pattern="*", count=None, since: datetime | None = None):
    """Named files exist, or at least `count` files matching `pattern` (modified since `since`)."""
    d = Path(folder)
    if not d.is_dir():
        return "contradicted", f"folder {d} does not exist"
    files = [p for p in d.iterdir() if p.is_file() and fnmatch.fnmatch(p.name, pattern)]
    if since is not None:
        files = [p for p in files if datetime.fromtimestamp(p.stat().st_mtime).astimezone() >= since]
    if names:
        missing = [n for n in names if not any(n.lower() in p.name.lower() for p in files)]
        if missing:
            return "contradicted", f"{len(names) - len(missing)} of {len(names)} named files found; missing: {missing}"
        return "verified", f"all {len(names)} named files found in {d}"
    if count is not None:
        if len(files) < count:
            return "contradicted", f"claimed {count}, found {len(files)} matching {pattern!r} in {d}"
        return "verified", f"found {len(files)} matching {pattern!r} (claimed {count})"
    return ("verified", f"{len(files)} files") if files else ("contradicted", "no matching files")


def check_build_phase(init_file, claimed_phase: int):
    t = Path(init_file).read_text(encoding="utf-8") if Path(init_file).exists() else ""
    m = re.search(r"^BUILD_PHASE\s*=\s*(\d+)", t, re.M)
    if not m:
        return "contradicted", f"no BUILD_PHASE in {init_file}"
    have = int(m.group(1))
    if have >= claimed_phase:
        return "verified", f"BUILD_PHASE is {have} (claimed {claimed_phase})"
    return "contradicted", f"BUILD_PHASE is {have}, claimed {claimed_phase}"


def check_test_output(path, expect_tests: int | None = None):
    """Reads saved unittest output: needs 'OK' and, if given, at least `expect_tests` tests."""
    p = Path(path)
    if not p.exists():
        return "unverified", f"no test output at {p}"
    t = p.read_text(encoding="utf-8", errors="replace")
    ran = re.findall(r"^Ran (\d+) tests?", t, re.M)
    ok = re.search(r"^OK\b", t, re.M) and not re.search(r"^FAILED\b", t, re.M)
    if not ran:
        return "unverified", "no 'Ran N tests' line"
    n = int(ran[-1])
    if not ok:
        return "contradicted", f"ran {n}, result not OK"
    if expect_tests is not None and n < expect_tests:
        return "contradicted", f"ran {n}, claimed {expect_tests}"
    return "verified", f"ran {n}, OK"


def check_path(path):
    return ("verified", f"{path} exists") if Path(path).exists() else ("contradicted", f"{path} does not exist")


# ---- the gate ------------------------------------------------------------------------------------
def gate(sentence: str, evidence: list | None = None) -> dict:
    """Decide whether a status sentence may be said. `evidence` is a list of (check_fn, kwargs).
    A claim with no evidence is unverified; one failing check makes it contradicted."""
    if not is_claim(sentence):
        return {"sentence": sentence, "claim": False, "verdict": "not_a_claim", "may_say": True, "details": []}
    if not evidence:
        return {"sentence": sentence, "claim": True, "verdict": "unverified", "may_say": False,
                "details": ["no evidence named"], "say_instead": "I'll check that before I call it done."}
    details, verdicts = [], []
    for fn, kw in evidence:
        v, d = fn(**kw)
        verdicts.append(v)
        details.append(f"{fn.__name__}: {v}: {d}")
    verdict = ("contradicted" if "contradicted" in verdicts else "unverified" if "unverified" in verdicts
               else "verified")
    out = {"sentence": sentence, "claim": True, "verdict": verdict, "may_say": verdict == "verified",
           "details": details}
    if verdict != "verified":
        out["say_instead"] = "That isn't confirmed yet; here's what the files show: " + details[0].split(": ", 2)[-1]
    return out


def parse_count_claim(sentence: str):
    """'The three quotes ... are all saved' -> 3; 'Eight of nine phases' -> (8, 9)."""
    m = re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+of\s+(\d+|one|two|three|four|five|"
                  r"six|seven|eight|nine|ten)\b", sentence, re.I)
    if m:
        return _num(m.group(1)), _num(m.group(2))
    m = re.search(r"\b(?:the\s+)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+\w+", sentence, re.I)
    return (_num(m.group(1)), None) if m else (None, None)
