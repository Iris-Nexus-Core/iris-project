#!/usr/bin/env python3
"""venv_guard: keep the audio jobs' interpreters alive across box refreshes. Stdlib only.

Why: a box refresh wipes dot-named folders under /workspace, including the old audio-enrich/.venv and
word-asr-stream-box/.venv. The pulls then died on import and the supervisor looped "hung: no status file"
(2026-11-28 00:26 -> 09:44 MST). Interpreters now live in non-dot folders named venv-keep, are verified by
importing the modules each job needs, and are rebuilt from a pinned requirements file when broken.
NEVER falls back to the system python: a job whose interpreter is broken is not started.

  python3 venv_guard.py check  enrich|asr|all     exit 0 if every named interpreter imports its modules
  python3 venv_guard.py ensure enrich|asr|all     check, else rebuild from pinned requirements (offline wheelhouse first)
  python3 venv_guard.py status                    JSON of last results
"""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

JOBS = Path(__file__).resolve().parents[1]
ENRICH = JOBS / "audio-enrich"
ASR_DIR = ENRICH / "word-asr-stream-box"
STATE = Path(os.environ.get("AUDIO_SUPERVISOR_STATE", Path(__file__).resolve().parent / "state"))
BUILDER = "/usr/bin/python3"           # builds the venv only; jobs never run on it

SPECS = {
    "enrich": {"venv": ENRICH / "venv-keep", "legacy": ENRICH / ".venv", "req": ENRICH / "requirements-venv.txt",
               "wheels": ENRICH / "wheelhouse-keep", "modules": ["websockets", "numpy", "av"]},
    "asr": {"venv": ASR_DIR / "venv-keep", "legacy": ASR_DIR / ".venv", "req": ASR_DIR / "requirements.txt",
            "wheels": ASR_DIR / "wheelhouse-keep", "modules": ["sherpa_onnx", "numpy", "av", "psutil"]},
}


def py_path(key):
    return SPECS[key]["venv"] / "bin" / "python"


def check(key, timeout=60):
    """(ok, detail). Imports every required module in the venv's own interpreter."""
    s = SPECS[key]
    py = py_path(key)
    if not py.is_file():
        return False, f"{py} missing"
    code = "import importlib,sys\nbad=[]\nfor m in %r:\n    try: importlib.import_module(m)\n    except Exception as e: bad.append(m+':'+type(e).__name__)\nprint(','.join(bad)); sys.exit(1 if bad else 0)" % (s["modules"],)
    try:
        r = subprocess.run([str(py), "-B", "-c", code], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"{type(e).__name__}"
    if r.returncode != 0:
        return False, "import failed: " + (r.stdout.strip() or r.stderr.strip()[-120:] or f"rc {r.returncode}")
    return True, "ok"


def _link_legacy(key):
    """If the old dot-named path is gone, point it at venv-keep so old docs/commands still work. Never replaces a real dir."""
    s = SPECS[key]
    try:
        if not os.path.lexists(s["legacy"]):
            os.symlink(s["venv"], s["legacy"])
    except OSError:
        pass


def rebuild(key, log=print):
    s = SPECS[key]
    STATE.mkdir(parents=True, exist_ok=True)
    lock = open(STATE / f"venv_{key}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)            # one builder at a time; a second caller waits, then re-checks
        ok, detail = check(key)
        if ok:
            return {"ok": True, "rebuilt": False, "detail": "ok (another builder finished)"}
        if not s["req"].is_file():
            return {"ok": False, "rebuilt": False, "detail": f"requirements file missing: {s['req']}"}
        tmp = s["venv"].with_name(s["venv"].name + ".building")
        shutil.rmtree(tmp, ignore_errors=True)
        log(f"venv_guard[{key}]: building {tmp.name} from {s['req'].name}")
        r = subprocess.run([BUILDER, "-m", "venv", str(tmp)], capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            return {"ok": False, "rebuilt": False, "detail": "venv create failed: " + r.stderr.strip()[-200:]}
        pip = [str(tmp / "bin" / "python"), "-m", "pip", "install", "--no-input", "--disable-pip-version-check", "-r", str(s["req"])]
        tries = []
        if s["wheels"].is_dir() and any(s["wheels"].iterdir()):
            tries.append(pip + ["--no-index", "--find-links", str(s["wheels"])])    # offline first
        tries.append(pip)
        err = ""
        for cmd in tries:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1500)
            if r.returncode == 0:
                err = ""
                break
            err = (r.stderr or r.stdout).strip()[-300:]
        if err:
            shutil.rmtree(tmp, ignore_errors=True)
            return {"ok": False, "rebuilt": False, "detail": "pip install failed: " + err}
        old = s["venv"].with_name(s["venv"].name + f".broken-{int(time.time())}")
        if s["venv"].exists() or os.path.islink(s["venv"]):
            os.replace(s["venv"], old)
        os.replace(tmp, s["venv"])
        # venv created at the .building path has that path in its scripts; python itself is path-independent, but
        # fix pyvenv.cfg command line is cosmetic. Re-verify from the final location.
        ok, detail = check(key)
        if ok:
            shutil.rmtree(old, ignore_errors=True)
            _link_legacy(key)
        return {"ok": ok, "rebuilt": True, "detail": detail}
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            lock.close()


def ensure(key, log=print):
    ok, detail = check(key)
    if ok:
        _link_legacy(key)
        res = {"ok": True, "rebuilt": False, "detail": "ok"}
    else:
        log(f"venv_guard[{key}]: {detail}; rebuilding")
        res = rebuild(key, log)
    res.update(key=key, at=time.time(), python=str(py_path(key)))
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / f"venv_{key}.json").write_text(json.dumps(res, indent=2))
    except OSError:
        pass
    return res


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    keys = list(SPECS) if len(argv) < 3 or argv[2] == "all" else [argv[2]]
    if cmd == "status":
        print(json.dumps({k: json.loads((STATE / f"venv_{k}.json").read_text()) if (STATE / f"venv_{k}.json").is_file() else None for k in SPECS}, indent=2))
        return 0
    rc = 0
    for k in keys:
        if cmd == "check":
            ok, detail = check(k)
            print(f"{k}: {'ok' if ok else 'BAD'} - {detail} ({py_path(k)})")
        else:
            res = ensure(k)
            ok = res["ok"]
            print(f"{k}: {'ok' if ok else 'FAILED'} rebuilt={res['rebuilt']} - {res['detail']}")
        rc |= 0 if ok else 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
