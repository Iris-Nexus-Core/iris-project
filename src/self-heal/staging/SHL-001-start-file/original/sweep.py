#!/usr/bin/env python3
"""Roadmap sweep: a read-only, low-frequency overseer check of Drayden's intention roadmap.

It reads project files, runs the existing test suites (bytecode off, live API smoke test
never enabled, API key removed from the child environment), and calls the freshness gate
in its read-only mode. It writes only its own outputs: reports/sweep_<date>.md,
reports/sweep_<date>.json and one appended line in reports/sweep_log.jsonl.

Exit 0 when every check is PASS or WARN; exit 1 when any check is FAIL.
Standard library only. No network.
"""
import argparse, datetime as dt, glob, hashlib, json, os, re, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
RANK = {PASS: 0, WARN: 1, FAIL: 2}
SCRUB_ENV = ("BASE_AGENT_BETA_LIVE_SMOKE", "XAI_API_KEY")
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def result(cid, group, title, status, reason, cite=None, data=None):
    return {"id": cid, "group": group, "title": title, "status": status, "reason": reason,
            "cite": cite or [], "data": data or {}}


def worst(statuses):
    return max(statuses, key=lambda s: RANK[s]) if statuses else PASS


def read_text(p):
    with open(p, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


class Sweep:
    def __init__(self, cfg, root, today, run_suites=True, gate_python=None):
        self.cfg, self.root, self.today = cfg, Path(root), today
        self.run_suites = run_suites
        self.python = gate_python or sys.executable
        self.results = []

    def p(self, rel):
        rel = str(rel)
        return Path(rel) if os.path.isabs(rel) else self.root / rel

    def add(self, *a, **k):
        self.results.append(result(*a, **k))

    # 1. base-agent-beta structure ---------------------------------------
    def check_base_agent(self):
        b = self.cfg["base_agent_beta"]
        base = self.p(b["path"])
        g = "1 base-agent-beta"
        if not base.is_dir():
            self.add("B0", g, "base-agent-beta folder present", FAIL, "The folder does not exist.", [str(base)])
            return
        readme, future = base / b["readme"], base / b["future"]
        rtext = read_text(readme) if readme.is_file() else ""
        # B1 README per phase
        if not readme.is_file():
            self.add("B1", g, "README documents every phase", FAIL, "README.md is missing.", [str(readme)])
        else:
            missing, found = [], {}
            for n in b["phases"]:
                m = re.search(b["readme_phase_regex"].replace("{n}", str(n)), rtext)
                if m:
                    found[n] = rtext.count("\n", 0, m.start()) + 1
                else:
                    missing.append(n)
            if missing:
                self.add("B1", g, "README documents every phase", FAIL,
                         f"README.md has no heading or table row naming phase(s) {missing}.", [str(readme)])
            else:
                self.add("B1", g, "README documents every phase", PASS,
                         f"README.md names all {len(b['phases'])} phases in a heading or table row.",
                         [f"{readme}:{found[n]} (phase {n})" for n in b["phases"]])
        # B2 FUTURE.md
        if future.is_file() and future.stat().st_size > 0:
            self.add("B2", g, "FUTURE.md exists", PASS, f"FUTURE.md exists ({future.stat().st_size} B).", [str(future)])
        else:
            self.add("B2", g, "FUTURE.md exists", FAIL, "FUTURE.md is missing or empty.", [str(future)])
        # B3 version consistency
        init = base / b["init_file"]
        if not init.is_file():
            self.add("B3", g, "BUILD_PHASE and __version__ agree", FAIL, "The package __init__.py is missing.", [str(init)])
        else:
            t = read_text(init)
            mv = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', t, re.M)
            mb = re.search(r'^BUILD_PHASE\s*=\s*(\d+)', t, re.M)
            exp = b.get("expected_build_phase")
            if not mv or not mb:
                self.add("B3", g, "BUILD_PHASE and __version__ agree", FAIL,
                         "__version__ or BUILD_PHASE could not be read.", [str(init)])
            else:
                ver, bp = mv.group(1), int(mb.group(1))
                probs = []
                if not re.match(rf"^0\.{bp}\.\d+", ver):
                    probs.append(f"__version__ {ver} does not start with 0.{bp}.")
                mp = re.search(r"phase(\d+)", ver)
                if mp and int(mp.group(1)) != bp:
                    probs.append(f"__version__ suffix says phase {mp.group(1)} but BUILD_PHASE is {bp}.")
                if exp is not None and bp != exp:
                    probs.append(f"BUILD_PHASE is {bp}; the roadmap expects {exp}.")
                if probs:
                    self.add("B3", g, "BUILD_PHASE and __version__ agree", FAIL, " ".join(probs), [str(init)],
                             {"version": ver, "build_phase": bp})
                elif rtext and ver not in rtext:
                    self.add("B3", g, "BUILD_PHASE and __version__ agree", WARN,
                             f"Code says {ver} (BUILD_PHASE {bp}), but README.md does not mention {ver}.",
                             [str(init), str(readme)], {"version": ver, "build_phase": bp})
                else:
                    self.add("B3", g, "BUILD_PHASE and __version__ agree", PASS,
                             f"__version__ {ver} and BUILD_PHASE {bp} agree, and README.md states the same version.",
                             [str(init)], {"version": ver, "build_phase": bp})
        # B4 a test file per phase
        missing, files = [], {}
        for n in b["phases"]:
            hits = []
            for pat in b["phase_test_globs"]:
                hits += sorted(glob.glob(str(base / pat.replace("{n}", str(n)))))
            if hits:
                files[n] = [os.path.relpath(h, base) for h in hits]
            else:
                missing.append(n)
        if missing:
            self.add("B4", g, "A test file exists for every phase", FAIL,
                     f"No test file found for phase(s) {missing}.", [str(base / "tests")], {"files": files})
        else:
            self.add("B4", g, "A test file exists for every phase", PASS,
                     f"Each of the {len(b['phases'])} phases has its own test file.",
                     [str(base / f[0]) for f in files.values()], {"files": files})

    # 1b. test suites ------------------------------------------------------
    @staticmethod
    def parse_unittest(out):
        ran = re.findall(r"^Ran (\d+) tests? in ([\d.]+)s", out, re.M)
        tail = re.findall(r"^(OK|FAILED)(?: \(([^)]*)\))?\s*$", out, re.M)
        c = {"ran": int(ran[-1][0]) if ran else 0, "failures": 0, "errors": 0, "skipped": 0,
             "expected_failures": 0, "unexpected_successes": 0, "outcome": tail[-1][0] if tail else None}
        if tail and tail[-1][1]:
            for part in tail[-1][1].split(","):
                k, _, v = part.strip().partition("=")
                k = k.strip().replace(" ", "_")
                if k in c and v.strip().isdigit():
                    c[k] = int(v)
        c["passed"] = max(0, c["ran"] - c["failures"] - c["errors"] - c["skipped"] - c["expected_failures"])
        return c

    def run_suite(self, s):
        g = "1 test suites"
        title = f"{s['name']} suite passes"
        path = self.p(s["path"])
        tests = path / s.get("tests_dir", "tests")
        if not tests.is_dir():
            self.add(s["id"], g, title, s.get("missing_status", WARN), "The suite folder is not present, so it was not run.",
                     [str(path)])
            return
        if not self.run_suites:
            self.add(s["id"], g, title, WARN, "Suites were skipped for this run (--no-suites).", [str(tests)])
            return
        env = {k: v for k, v in os.environ.items() if k not in SCRUB_ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        cmd = [self.python, "-B", "-m", "unittest", "discover", "-s", s.get("tests_dir", "tests"), "-p", "test_*.py"]
        if s.get("top_level"):
            cmd += ["-t", s["top_level"]]
        t0 = time.monotonic()
        try:
            cp = subprocess.run(cmd, cwd=str(path), env=env, capture_output=True, text=True,
                                timeout=self.cfg.get("suite_timeout_s", 300), stdin=subprocess.DEVNULL)
            out, rc = (cp.stdout or "") + "\n" + (cp.stderr or ""), cp.returncode
        except subprocess.TimeoutExpired:
            self.add(s["id"], g, title, FAIL, f"The suite did not finish within {self.cfg.get('suite_timeout_s', 300)} s.",
                     [str(tests)])
            return
        secs = round(time.monotonic() - t0, 2)
        c = self.parse_unittest(out)
        c["seconds"], c["returncode"] = secs, rc
        c["command"] = f"cd {path} && PYTHONDONTWRITEBYTECODE=1 " + " ".join(["python3"] + cmd[1:])
        summary = (f"{c['ran']} run, {c['passed']} passed, {c['failures']} failed, {c['errors']} errors, "
                   f"{c['skipped']} skipped, in {secs} s")
        cite = [str(tests)]
        if rc != 0 or c["outcome"] != "OK":
            first = [l for l in out.splitlines() if l.startswith(("FAIL:", "ERROR:", "ImportError"))][:5]
            c["first_problems"] = first
            self.add(s["id"], g, title, FAIL, f"The suite did not pass: {summary}.", cite, c)
        elif c["ran"] < s.get("min_tests", 0):
            self.add(s["id"], g, title, FAIL,
                     f"Only {c['ran']} tests ran; the recorded floor is {s['min_tests']}. A test may have been removed. ({summary})",
                     cite, c)
        elif c["skipped"] > s.get("max_skipped", 0):
            self.add(s["id"], g, title, WARN,
                     f"The suite passed, but {c['skipped']} tests were skipped; at most {s.get('max_skipped', 0)} is expected. ({summary})",
                     cite, c)
        else:
            self.add(s["id"], g, title, PASS, f"The suite passed: {summary}.", cite, c)

    # 2. patent-relevant candidates ----------------------------------------
    def _probe(self, entry):
        f = self.p(entry["path"])
        if not f.is_file():
            return False, f"{entry['path']} is missing"
        if entry.get("regex"):
            try:
                if not re.search(entry["regex"], read_text(f)):
                    return False, f"{entry['path']} exists but does not contain the expected text"
            except re.error as e:
                return False, f"bad regex for {entry['path']}: {e}"
        return True, entry["path"]

    def check_patent_candidates(self):
        g = "2 patent-relevant candidates"
        tf = self.p(self.cfg["patent_candidates_file"]) if os.path.isabs(self.cfg["patent_candidates_file"]) \
            else HERE / self.cfg["patent_candidates_file"]
        if not tf.is_file():
            self.add("P0", g, "Candidate tracker present", FAIL, "patent_candidates.json is missing.", [str(tf)])
            return
        data = json.loads(read_text(tf))
        self.add("P0", g, "Candidate tracker present", PASS,
                 f"The tracker lists {len(data.get('candidates', []))} candidates. {data.get('_prior_list', '')}".strip(),
                 [str(tf)])
        for c in data.get("candidates", []):
            parts, status, cite = [], PASS, []
            for kind, sev in (("implementation", FAIL), ("tests", FAIL), ("docs", WARN), ("dated_records", WARN)):
                entries = c.get(kind, [])
                bad = []
                for e in entries:
                    ok, msg = self._probe(e)
                    (cite.append(str(self.p(e["path"]))) if ok else bad.append(msg))
                if not entries:
                    bad.append(f"no {kind} listed")
                if bad:
                    status = worst([status, sev])
                    parts.append(f"{kind}: " + "; ".join(bad))
            reason = ("Implementation, tests, a description and a dated record were all found."
                      if not parts else "Problems: " + " | ".join(parts) + ".")
            self.add(c["id"], g, c["name"], status, reason, sorted(set(cite)))

    # 3. audit findings logged ---------------------------------------------
    def check_audits(self):
        g = "3 post-build audit"
        a = self.cfg["audits"]
        first = self.p(a["first"])
        if first.is_file() and first.stat().st_size > 0:
            t = read_text(first)
            if re.search(a.get("findings_regex", "."), t):
                self.add("A1", g, "First Base-vs-Iris audit logged", PASS,
                         f"The audit file exists ({first.stat().st_size} B) and has a findings or gaps section.", [str(first)])
            else:
                self.add("A1", g, "First Base-vs-Iris audit logged", WARN,
                         "The audit file exists but has no findings or gaps heading yet; it may still be in progress.",
                         [str(first)])
        else:
            self.add("A1", g, "First Base-vs-Iris audit logged", a.get("missing_status", WARN),
                     "The first audit file is not there yet. The audit may still be running.", [str(first)])
        hits = sorted(glob.glob(str(self.p(a["glob"]))))
        self.add("A2", g, "Audit files found by pattern", PASS if hits else WARN,
                 f"{len(hits)} audit file(s) match {a['glob']}." if hits else f"No file matches {a['glob']}.",
                 hits or [str(self.p(a["glob"]))], {"files": [os.path.basename(h) for h in hits]})

    # 4. drift --------------------------------------------------------------
    def check_drift(self):
        g = "4 drift"
        d = self.cfg["drift"]
        hs = self.p(d["hot_start"])
        cap, pct = d.get("hot_start_cap", 16384), d.get("hot_start_warn_pct", 95)
        if not hs.is_file():
            self.add("D1", g, "HOT_START size within cap", FAIL, "HOT_START is missing.", [str(hs)])
        else:
            size = hs.stat().st_size
            share = round(100.0 * size / cap, 1)
            st = FAIL if size > cap else WARN if share >= pct else PASS
            word = {PASS: "within", WARN: "close to", FAIL: "over"}[st]
            self.add("D1", g, "HOT_START size within cap", st,
                     f"HOT_START is {size:,} of {cap:,} B ({share}%), {word} the cap; warning starts at {pct}%.",
                     [str(hs)], {"bytes": size, "cap": cap, "pct": share})
        self.check_gate(d, g)
        self.check_where(d, g)

    def check_gate(self, d, g):
        gate = self.p(d["freshness_gate"])
        if not gate.is_file():
            self.add("D2", g, "Digest freshness (freshness gate)", WARN,
                     "The freshness gate script is not present, so digest freshness was not checked.", [str(gate)])
            return
        env = {k: v for k, v in os.environ.items() if k not in SCRUB_ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            cp = subprocess.run([self.python, "-B", str(gate)], cwd=str(gate.parent), env=env, capture_output=True,
                                text=True, timeout=60, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            self.add("D2", g, "Digest freshness (freshness gate)", WARN, "The freshness gate timed out after 60 s.", [str(gate)])
            return
        out = (cp.stdout or "") + (cp.stderr or "")
        verdict = next((l.strip() for l in out.splitlines() if l.startswith("FRESHNESS GATE")), "no verdict line")
        warns = re.findall(r"WARN \[(\w+)\]\s*(.*)", out)
        kept = [f"{w[0]}: {w[1]}" for w in warns if w[0] not in d.get("freshness_gate_ignore_warnings", [])]
        ignored = [w[0] for w in warns if w[0] in d.get("freshness_gate_ignore_warnings", [])]
        data = {"exit": cp.returncode, "verdict": verdict, "warnings": kept, "ignored_warnings": ignored}
        if cp.returncode == 0:
            st = WARN if kept else PASS
            msg = f"Gate exit 0, '{verdict}'."
            if kept:
                msg += " Warnings: " + "; ".join(kept)
            if ignored:
                msg += f" Ignored by config: {', '.join(ignored)} (box-to-PC match needs a value from the PC)."
        else:
            st = d.get("freshness_gate_status_by_exit", {}).get(str(cp.returncode), WARN)
            problems = [l.strip() for l in out.splitlines() if re.match(r"\s*(STALE|FAIL|MISSING|ERROR)", l.strip())][:5]
            msg = f"Gate exit {cp.returncode}, '{verdict}'. " + " ".join(problems)
        self.add("D2", g, "Digest freshness (freshness gate)", st, msg.strip(), [str(gate)], data)

    def _dates_in(self, line):
        out = [dt.date(int(y), int(m), int(dd)) for y, m, dd in re.findall(r"\b(20\d\d)-(\d\d)-(\d\d)\b", line)
               if 1 <= int(m) <= 12 and 1 <= int(dd) <= 31]
        for mon, dd, yr in re.findall(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})(?:,? (20\d\d))?\b", line):
            y = int(yr) if yr else self.today.year
            try:
                d0 = dt.date(y, MONTHS[mon.lower()], int(dd))
            except ValueError:
                continue
            if not yr and d0 > self.today:
                d0 = d0.replace(year=y - 1)
            out.append(d0)
        return out

    def check_where(self, d, g):
        ww = self.p(d["where_we_are"])
        limit = d.get("stale_days", 14)
        title = f"Standing items not stale beyond {limit} days"
        if not ww.is_file():
            self.add("D3", g, title, WARN, "where_we_are.md is missing, so standing items could not be checked.", [str(ww)])
            return
        lines = read_text(ww).splitlines()
        head_dates = self._dates_in(lines[0]) if lines else []
        updated = max(head_dates) if head_dates else dt.date.fromtimestamp(ww.stat().st_mtime)
        age = (self.today - updated).days
        stale = []
        for i, l in enumerate(lines[1:], 2):
            if not l.lstrip().startswith("-"):
                continue
            ds = self._dates_in(l)
            if ds and (self.today - max(ds)).days > limit:
                stale.append({"line": i, "newest_date": max(ds).isoformat(), "age_days": (self.today - max(ds)).days})
        problems = []
        if age > limit:
            problems.append(f"where_we_are.md was last dated {updated.isoformat()}, {age} days ago.")
        if stale:
            problems.append(f"{len(stale)} item(s) carry no date newer than {limit} days: lines "
                            + ", ".join(str(s["line"]) for s in stale) + ".")
        cite = [str(ww)] + [f"{ww}:{s['line']}" for s in stale]
        if problems:
            self.add("D3", g, title, WARN, " ".join(problems) + " (Best effort: only dates written in the text are read.)",
                     cite, {"updated": updated.isoformat(), "stale_items": stale})
        else:
            self.add("D3", g, title, PASS,
                     f"where_we_are.md is dated {updated.isoformat()} ({age} days old) and no dated item is older than {limit} days.",
                     cite, {"updated": updated.isoformat(), "stale_items": []})

    def run(self):
        self.check_base_agent()
        for s in self.cfg.get("suites", []):
            self.run_suite(s)
        self.check_patent_candidates()
        self.check_audits()
        self.check_drift()
        return self.results


# reporting ----------------------------------------------------------------
def last_log_entry(log_path, exclude_sha=None):
    if not log_path.is_file():
        return None
    entries = []
    for l in read_text(log_path).splitlines():
        try:
            entries.append(json.loads(l))
        except ValueError:
            continue
    return entries[-1] if entries else None


def diff_runs(prev, results):
    if not prev:
        return {"first_run": True, "new_fail": [], "new_warn": [], "resolved": [], "added": [], "removed": []}
    old = prev.get("statuses", {})
    new = {r["id"]: r["status"] for r in results}
    ch = {"first_run": False, "previous_run": prev.get("run_at"), "new_fail": [], "new_warn": [], "resolved": [],
          "added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new))}
    for k, s in new.items():
        o = old.get(k)
        if s == FAIL and o != FAIL:
            ch["new_fail"].append(f"{k} ({o or 'new'} -> FAIL)")
        elif s == WARN and o != WARN:
            ch["new_warn"].append(f"{k} ({o or 'new'} -> WARN)")
        elif o in (WARN, FAIL) and RANK[s] < RANK[o]:
            ch["resolved"].append(f"{k} ({o} -> {s})")
    return ch


def render_md(rep):
    L = [f"# Roadmap sweep, {rep['date']}", "",
         "Read-only overseer view of Drayden's intention roadmap: documentation, tests and coverage, "
         "checked so drift is flagged before it becomes a gap. This report changes nothing in the project.", "",
         f"- **Run at:** {rep['run_at_local']}",
         f"- **Overall:** {rep['overall']} (PASS {rep['counts'][PASS]}, WARN {rep['counts'][WARN]}, FAIL {rep['counts'][FAIL]})",
         f"- **Runtime:** {rep['runtime_s']} s", f"- **Exit code:** {rep['exit_code']}", "",
         "## Changes since the previous run", ""]
    ch = rep["changes"]
    if ch["first_run"]:
        L.append("This is the first run, so there is nothing to compare against.")
    else:
        L.append(f"Previous run: {ch.get('previous_run')}.")
        for key, label in (("new_fail", "New FAILs"), ("new_warn", "New WARNs"), ("resolved", "Resolved"),
                           ("added", "Checks added"), ("removed", "Checks removed")):
            L.append(f"- {label}: " + (", ".join(ch[key]) if ch[key] else "none"))
    L += ["", "## Summary", "", "| ID | Area | Check | Status |", "|---|---|---|---|"]
    for r in rep["results"]:
        L.append(f"| {r['id']} | {r['group']} | {r['title']} | {r['status']} |")
    L += ["", "## Details", ""]
    for r in rep["results"]:
        L.append(f"### {r['id']} {r['title']}: {r['status']}")
        L.append("")
        L.append(r["reason"])
        if r["cite"]:
            L.append("")
            L.append("Files: " + "; ".join(f"`{c}`" for c in r["cite"][:12]) + (" ..." if len(r["cite"]) > 12 else ""))
        if r["data"].get("command"):
            L.append("")
            L.append(f"Command: `{r['data']['command']}`")
        if r["data"].get("first_problems"):
            L.append("")
            L.append("First problems: " + "; ".join(r["data"]["first_problems"]))
        L.append("")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only roadmap sweep. Writes only its own reports.")
    ap.add_argument("--config", default=str(HERE / "checks.json"))
    ap.add_argument("--root", help="override project_root from the config")
    ap.add_argument("--out", default=str(HERE / "reports"), help="report folder (the sweep's own)")
    ap.add_argument("--date", help="report date YYYY-MM-DD (default: today, local time)")
    ap.add_argument("--no-suites", action="store_true", help="skip running test suites (they become WARN)")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    cfg = json.loads(read_text(a.config))
    root = a.root or cfg["project_root"]
    today = dt.date.fromisoformat(a.date) if a.date else dt.date.today()
    results = Sweep(cfg, root, today, run_suites=not a.no_suites).run()
    counts = {s: sum(1 for r in results if r["status"] == s) for s in (PASS, WARN, FAIL)}
    overall = worst([r["status"] for r in results])
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log = out / "sweep_log.jsonl"
    now = dt.datetime.now().astimezone()
    rep = {"date": today.isoformat(), "run_at": now.isoformat(timespec="seconds"),
           "run_at_local": now.strftime("%Y-%m-%d %I:%M:%S %p ") + (now.tzname() or ""),
           "project_root": str(root), "overall": overall, "counts": counts,
           "exit_code": 1 if counts[FAIL] else 0, "changes": diff_runs(last_log_entry(log), results),
           "results": results}
    rep["runtime_s"] = round(time.monotonic() - t0, 1)
    md_path, js_path = out / f"sweep_{today.isoformat()}.md", out / f"sweep_{today.isoformat()}.json"
    md = render_md(rep)
    md_path.write_text(md, encoding="utf-8")
    js_path.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    line = {"date": today.isoformat(), "run_at": rep["run_at"], "overall": overall, "counts": counts,
            "exit_code": rep["exit_code"], "runtime_s": rep["runtime_s"],
            "report": md_path.name, "report_sha256": hashlib.sha256(md.encode("utf-8")).hexdigest(),
            "statuses": {r["id"]: r["status"] for r in results}}
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    print(f"ROADMAP SWEEP: {overall} (PASS {counts[PASS]}, WARN {counts[WARN]}, FAIL {counts[FAIL]}) in {rep['runtime_s']} s")
    for r in results:
        if r["status"] != PASS:
            print(f"  {r['status']} [{r['id']}] {r['title']}: {r['reason']}")
    print(f"Report: {md_path}")
    return rep["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
