"""Mechanical close-out buffer watcher. Off the voice turn path.

Does not import or call epicenter.py. Does not write HOT_START, the
canonical digest, or epicenter.md. Does not run archive_stage.py or
touch the PC. When mid_call_pc_snapshots is on, it only writes a due
flag and ingests files that already arrived in the drop folder.

Start with start_buffer.sh <call8>. Do not start this by importing it
from a reply hook.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import json
import os
import sys
import time
from pathlib import Path

JOB_DIR = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer")
if str(JOB_DIR) not in sys.path:
    sys.path.insert(0, str(JOB_DIR))

import icb_lib as icb  # noqa: E402


def discover_app_json(call_id: str) -> Path | None:
    roots = [
        Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls"),
        Path("/home/box/sand-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls"),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        hits = sorted(root.glob(f"*{call_id}*.json"))
        if hits:
            # prefer the longest-lived / official-looking call-*.json
            hits.sort(key=lambda p: (0 if p.name.startswith("call-") else 1, -p.stat().st_size, p.name))
            return hits[0]
    return None


def read_epicenter_if_this_call(call_id: str) -> tuple[str | None, str | None]:
    """Read-only. Returns (text, sha256) if the live file names this call, else (None, None)."""
    path = Path(f"{PROJECT_ROOT}/ai-memory/hot/epicenter.md")
    if not path.is_file():
        return None, None
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    header = text.splitlines()[0] if text else ""
    if call_id not in header:
        return None, None
    return text, icb.sha256_bytes(data)


def load_state(path: Path) -> dict:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def save_state(path: Path, state: dict) -> None:
    icb.atomic_write_json(path, state, tmp_dir=path.parent / "tmp")


def log(fp, msg: str) -> None:
    line = f"{icb.now_iso()} {msg}"
    fp.write(line + "\n")
    fp.flush()


def ingest_drop_folder(buf: icb.CallBuffer, drop: Path, seen: set[str], fp) -> set[str]:
    if not drop.is_dir():
        return seen
    for p in sorted(drop.iterdir()):
        if not p.is_file():
            continue
        key = f"{p.name}:{p.stat().st_size}:{p.stat().st_mtime_ns}"
        if key in seen:
            continue
        try:
            r = icb.ingest_pc_partial(buf, p, note="ingested from box drop folder; watcher did not touch the PC")
            log(fp, f"ingested pc drop {p.name} status={r.status} seq={r.seq}")
            seen.add(key)
        except Exception as e:
            log(fp, f"ingest failed for {p}: {e}")
    return seen


def maybe_due_pc_snapshot(buf: icb.CallBuffer, cfg: dict, state: dict, fp) -> dict:
    if not cfg.get("mid_call_pc_snapshots"):
        return state
    interval = int(cfg.get("pc_snapshot_interval_seconds") or 180)
    last = state.get("last_pc_due_at")
    now = time.time()
    if last is not None and (now - float(last)) < interval:
        return state
    due = {
        "due": True,
        "call_id": buf.call_id,
        "written_at": icb.now_iso(),
        "interval_seconds": interval,
        "machine_name": cfg.get("machine_name") or "<PC_HOSTNAME>",
        "instruction": (
            "Parent/agent only: ListMachines, select <PC_HOSTNAME>, run only "
            "archive_stage.py (safe mid-call, read-only on logs). Never restart "
            "capture, never touch IrisCall, install nothing, no autostart. "
            "CopyToBox the stage.zip, then run "
            f"python3 {JOB_DIR}/ingest_pc_partial.py {buf.call_id} <path-to-zip>. "
            "This watcher will not touch the PC."
        ),
    }
    icb.atomic_write_json(buf.d["pc_due"], due, tmp_dir=buf.d["tmp"])
    state["last_pc_due_at"] = now
    log(fp, f"pc snapshot due flag written ({interval}s interval); watcher did not touch the PC")
    return state


def tick(buf: icb.CallBuffer, cfg: dict, state: dict, fp) -> dict:
    call_id = buf.call_id
    app = None
    if state.get("app_json"):
        cand = Path(state["app_json"])
        if cand.is_file():
            app = cand
    if app is None:
        app = discover_app_json(call_id)
        if app:
            state["app_json"] = str(app)
    turns: list[dict] = []
    source_sha = ""
    source_file = ""
    if app is not None:
        turns, source_sha = icb.load_turns_from_app_json(app)
        source_file = str(app)
    seen_ids = list(state.get("seen_turn_ids") or [])
    seen = set(seen_ids)
    new = [t for t in turns if (t.get("id") or "") not in seen]
    # also include turns with empty id that are new by count
    if new:
        sources = {"relay_sha256": source_sha or None}
        epi_text, epi_sha = read_epicenter_if_this_call(call_id)
        if epi_sha:
            sources["epicenter_sha256"] = epi_sha
        payload = icb.turns_index_payload(new, source_file=source_file, source_sha256=source_sha)
        covers = {
            "from": (new[0].get("id") or new[0].get("at") or ""),
            "to": (new[-1].get("id") or new[-1].get("at") or ""),
        }
        r = buf.commit_next("turns_index", payload, covers=covers, sources=sources)
        log(fp, f"turns_index n={len(new)} status={r.status} seq={r.seq}")
        for t in new:
            if t.get("id"):
                seen_ids.append(t["id"])
        state["seen_turn_ids"] = seen_ids
        state["last_turn_count"] = len(turns)
        state["ticks_since_digest"] = int(state.get("ticks_since_digest") or 0) + 1
    else:
        state["ticks_since_digest"] = int(state.get("ticks_since_digest") or 0) + 1

    if cfg.get("working_digest_in_buffer") and turns:
        every = int(cfg.get("digest_work_every_ticks") or 6)
        if state["ticks_since_digest"] >= every or not state.get("wrote_digest"):
            sources = {"relay_sha256": source_sha or None}
            payload = icb.working_digest_from_turns(turns)
            r = buf.commit_next("digest_work", payload, sources=sources)
            log(fp, f"digest_work status={r.status} seq={r.seq} n={payload['n_turns_included']}")
            state["ticks_since_digest"] = 0
            state["wrote_digest"] = True

    drop = Path(cfg.get("pc_drop_dir") or (JOB_DIR / "pc-drop")) / call_id
    seen_drops = set(state.get("seen_drops") or [])
    seen_drops = ingest_drop_folder(buf, drop, seen_drops, fp)
    state["seen_drops"] = sorted(seen_drops)
    state = maybe_due_pc_snapshot(buf, cfg, state, fp)
    return state


def run(call_id: str, cfg: dict) -> int:
    call_id = icb.normalize_call_id(call_id)
    buf = icb.CallBuffer(call_id, cfg)
    head = buf.open_or_resume()
    run_dir = Path(cfg.get("run_dir") or (JOB_DIR / "run"))
    log_dir = Path(cfg.get("log_dir") or (JOB_DIR / "logs"))
    run_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    lf = icb.log_file(cfg, call_id)
    state_path = buf.d["base"] / "watcher_state.json"
    state = load_state(state_path)
    tick_s = float(cfg.get("watcher_tick_seconds") or 10)
    with lf.open("a", encoding="utf-8") as fp:
        log(fp, f"watcher start call={call_id} pid={os.getpid()} last_seq={head.get('last_seq')} state={head.get('state')}")
        log(fp, f"drafts_writer={cfg.get('drafts_writer')} pc_snapshots={cfg.get('mid_call_pc_snapshots')} interval={cfg.get('pc_snapshot_interval_seconds')}s")
        try:
            while True:
                stop_flag = buf.d["base"] / "STOP"
                if stop_flag.is_file():
                    log(fp, "stop flag present; exiting")
                    try:
                        stop_flag.unlink()
                    except OSError:
                        pass
                    break
                try:
                    state = tick(buf, cfg, state, fp)
                    save_state(state_path, state)
                except Exception as e:
                    log(fp, f"tick error: {type(e).__name__}: {e}")
                time.sleep(tick_s)
        finally:
            log(fp, f"watcher stop call={call_id} pid={os.getpid()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mechanical close-out buffer watcher (off the turn path).")
    ap.add_argument("--call", required=True, help="8-hex call id, or a uuid starting with it")
    ap.add_argument("--config", default=str(JOB_DIR / "config.json"))
    ap.add_argument("--once", action="store_true", help="run a single tick and exit (for tests)")
    args = ap.parse_args(argv)
    cfg = icb.load_config(Path(args.config))
    call_id = icb.normalize_call_id(args.call)
    if args.once:
        buf = icb.CallBuffer(call_id, cfg)
        buf.open_or_resume()
        state_path = buf.d["base"] / "watcher_state.json"
        state = load_state(state_path)
        log_dir = Path(cfg.get("log_dir") or (JOB_DIR / "logs"))
        log_dir.mkdir(parents=True, exist_ok=True)
        with icb.log_file(cfg, call_id).open("a", encoding="utf-8") as fp:
            state = tick(buf, cfg, state, fp)
            save_state(state_path, state)
        return 0
    return run(call_id, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
