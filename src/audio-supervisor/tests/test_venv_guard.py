"""venv_guard tests: real venv creation in a temp dir with an EMPTY requirements file (no network), fakes otherwise."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ["AUDIO_SUPERVISOR_STATE"] = tempfile.mkdtemp(prefix="vg-state-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import venv_guard as V  # noqa: E402


def _spec(tmp, modules):
    root = Path(tmp)
    req = root / "req.txt"
    req.write_text("# nothing to install\n")
    V.SPECS["t"] = {"venv": root / "venv-keep", "legacy": root / ".venv", "req": req, "wheels": root / "wheelhouse", "modules": modules}
    return V.SPECS["t"]


def test_missing_interpreter_is_bad_and_never_system_python():
    tmp = tempfile.mkdtemp()
    s = _spec(tmp, ["json"])
    ok, detail = V.check("t")
    assert not ok and "missing" in detail, detail
    assert str(V.py_path("t")).endswith("/venv-keep/bin/python")


def test_ensure_rebuilds_missing_venv_and_links_legacy_dot_path():
    tmp = tempfile.mkdtemp()
    s = _spec(tmp, ["json", "sqlite3"])
    res = V.ensure("t", log=lambda *a: None)
    assert res["ok"] and res["rebuilt"], res
    assert V.check("t")[0]
    assert os.path.islink(s["legacy"]) and Path(os.path.realpath(s["legacy"])) == Path(os.path.realpath(s["venv"]))
    assert not Path(str(s["venv"]) + ".building").exists()
    # second call: healthy, no rebuild
    res2 = V.ensure("t", log=lambda *a: None)
    assert res2["ok"] and not res2["rebuilt"], res2


def test_broken_venv_missing_module_is_rebuilt_not_ignored():
    tmp = tempfile.mkdtemp()
    s = _spec(tmp, ["json"])
    assert V.ensure("t", log=lambda *a: None)["ok"]
    s["modules"] = ["json", "this_module_does_not_exist_xyz"]
    ok, detail = V.check("t")
    assert not ok and "this_module_does_not_exist_xyz" in detail, detail
    res = V.ensure("t", log=lambda *a: None)            # empty requirements cannot supply it: must FAIL, not pretend
    assert not res["ok"], res


def test_wiped_venv_is_rebuilt_from_scratch():
    tmp = tempfile.mkdtemp()
    s = _spec(tmp, ["json"])
    assert V.ensure("t", log=lambda *a: None)["ok"]
    shutil.rmtree(s["venv"])                                  # a box refresh wipes it
    assert not V.check("t")[0]
    res = V.ensure("t", log=lambda *a: None)
    assert res["ok"] and res["rebuilt"], res


def test_real_specs_point_at_non_dot_folders():
    for k, sp in V.SPECS.items():
        if k == "t":
            continue
        assert sp["venv"].name == "venv-keep" and not sp["venv"].name.startswith("."), sp


if __name__ == "__main__":
    fails = 0
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            t = time.time()
            try:
                f()
                print(f"PASS {k} ({(time.time()-t)*1000:.0f} ms)")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {k}: {e}")
    print("failures:", fails)
    sys.exit(1 if fails else 0)
