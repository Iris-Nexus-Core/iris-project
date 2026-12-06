"""Incremental close-out buffer (ICB1).

Implements the approved design in
/workspace/iris/research/Incremental_Closeout_Buffering_Design_2026-11-19.md.

This library writes only under a buffer root (default:
ai-memory/closeout-buffer/). It never writes HOT_START, the canonical
near_field_digest, epicenter files, profile/settings, raw transcripts,
or SUMMARIES. Official close-out steps stay in the existing hangup order.

Seq rules follow the audio-pipe pattern (files, not audio): accept
last_seq+1, drop duplicates, stage gaps, promote when holes fill or
are declared unrecoverable.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

MAGIC = "ICB1"
TZ = ZoneInfo("America/Phoenix")
CALL8_RE = re.compile(r"^[0-9a-f]{8}$")
KINDS = (
    "turns_index",
    "pc_partial_ref",
    "summary_draft",
    "wins_draft",
    "shape_draft",
    "recap_draft",
    "digest_work",
    "note",
)
STATES = ("open", "closing", "sealed")
JOB_DIR = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer")
DEFAULT_CONFIG_PATH = JOB_DIR / "config.json"
DEFAULT_BUFFER_ROOT = Path(f"{PROJECT_ROOT}/ai-memory/closeout-buffer")

# Locked production paths this library must never write.
_FORBIDDEN_WRITE_PREFIXES = (
    Path(f"{PROJECT_ROOT}/ai-memory/hot/HOT_START.txt"),
    Path(f"{PROJECT_ROOT}/ai-memory/hot/near_field_digest.txt"),
    Path(f"{PROJECT_ROOT}/ai-memory/hot/epicenter.md"),
    Path(f"{PROJECT_ROOT}/core/epicenter.py"),
    Path(f"{PROJECT_ROOT}/experiments/epicenter-snapshot-injection"),
    Path(f"{PROJECT_ROOT}/ai-memory/transcripts/raw"),
    Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/profile.json"),
)


class ICBError(Exception):
    pass


def now_dt() -> datetime:
    return datetime.now(TZ)


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_payload_bytes(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def payload_sha256(payload: Any) -> str:
    return sha256_bytes(canonical_payload_bytes(payload))


def normalize_call_id(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s.startswith("call-"):
        s = s[5:]
    # full uuid "20c4ad4d-d695-..." or bare 8-hex
    head = s.split("-", 1)[0]
    if not CALL8_RE.match(head):
        raise ICBError(f"call id must be 8 hex characters (got {raw!r})")
    return head


def load_config(path: Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.is_file():
        return default_config()
    data = json.loads(p.read_text(encoding="utf-8"))
    cfg = default_config()
    cfg.update(data)
    return cfg


def default_config() -> dict:
    return {
        "drafts_writer": "mechanical_watcher",
        "mid_call_pc_snapshots": True,
        "working_digest_in_buffer": True,
        "canonical_digest_at_close_only": True,
        "pc_snapshot_interval_seconds": 180,
        "watcher_tick_seconds": 10,
        "digest_work_every_ticks": 6,
        "buffer_root": str(DEFAULT_BUFFER_ROOT),
        "log_dir": str(JOB_DIR / "logs"),
        "run_dir": str(JOB_DIR / "run"),
        "pc_drop_dir": str(JOB_DIR / "pc-drop"),
        "machine_name": "<PC_HOSTNAME>",
        "last_call_closed_path": f"{PROJECT_ROOT}/ai-memory/hot/last_call_closed.json",
        "enforce_last_call_closed": True,
        "snapshot_due_helper_enabled": False,
    }


def _assert_safe_write(path: Path) -> None:
    resolved = path.resolve()
    for banned in _FORBIDDEN_WRITE_PREFIXES:
        try:
            b = banned.resolve()
        except OSError:
            b = banned
        if resolved == b or b in resolved.parents or resolved.is_relative_to(b):
            raise ICBError(f"refusing to write forbidden path: {path}")
    # never write raw transcripts or hot orientation files by name
    parts = {p.lower() for p in resolved.parts}
    if "HOT_START.txt" in resolved.name or resolved.name == "near_field_digest.txt":
        raise ICBError(f"refusing to write forbidden file: {path}")
    if resolved.name == "epicenter.md" and "closeout-buffer" not in str(resolved):
        raise ICBError(f"refusing to write epicenter.md: {path}")
    if "/transcripts/raw/" in str(resolved) or str(resolved).endswith("/transcripts/raw"):
        raise ICBError(f"refusing to write raw transcripts: {path}")
    _ = parts


def fsync_dir(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes, *, tmp_dir: Path | None = None) -> None:
    """Write data via tmp + fsync + os.replace. May overwrite path (head.json)."""
    _assert_safe_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    td = tmp_dir if tmp_dir is not None else path.parent
    td.mkdir(parents=True, exist_ok=True)
    _assert_safe_write(td / "x")
    fd, raw = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(td))
    tmp = Path(raw)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fsync_dir(path.parent)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, obj: Any, *, tmp_dir: Path | None = None) -> None:
    data = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
    atomic_write_bytes(path, data, tmp_dir=tmp_dir)


def append_manifest_line(path: Path, obj: dict) -> None:
    _assert_safe_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            # reopen by fd already; write through the fd we hold
            os.write(f.fileno(), line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        os.close(fd)
        raise
    fsync_dir(path.parent)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def call_dirs(root: Path, call_id: str) -> dict[str, Path]:
    call_id = normalize_call_id(call_id)
    base = root / call_id
    return {
        "root": root,
        "base": base,
        "chunks": base / "chunks",
        "staging": base / "staging",
        "tmp": base / "tmp",
        "pc_snapshots": base / "pc-snapshots",
        "head": base / "head.json",
        "head_prev": base / "head.json.prev",
        "manifest": base / "manifest.jsonl",
        "lock": base / "buffer.lock",
        "verify": base / "verify_report.json",
        "pc_due": base / "pc_snapshot_due.json",
        "sealed_copy": root / "sealed" / call_id,
    }


def ensure_dirs(d: dict[str, Path]) -> None:
    for key in ("base", "chunks", "staging", "tmp", "pc_snapshots"):
        d[key].mkdir(parents=True, exist_ok=True)


def empty_head(call_id: str) -> dict:
    return {
        "magic": MAGIC,
        "call_id": normalize_call_id(call_id),
        "state": "open",
        "last_seq": -1,
        "gaps": [],
        "unrecoverable": [],
        "chain_breaks": [],
        "sources": {},
        "accepted": {},  # seq str -> payload_sha256
        "updated": now_iso(),
    }


def load_manifest(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # torn last line: ignore; authority is complete lines only
            continue
    return rows


def closed_call_ids(path: Path | None) -> set[str]:
    if path is None or not Path(path).is_file():
        return set()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    found: set[str] = set()

    def take(v: Any) -> None:
        if isinstance(v, str):
            try:
                found.add(normalize_call_id(v))
            except ICBError:
                # maybe a sentence that contains "call abcdef01"
                for m in re.finditer(r"\b([0-9a-f]{8})\b", v.lower()):
                    found.add(m.group(1))

    if isinstance(data, dict):
        for key in ("call_id", "call", "id", "last_call"):
            if key in data:
                take(data[key])
        # common shape may nest
        for v in data.values():
            if isinstance(v, str) and re.search(r"[0-9a-f]{8}", v.lower()):
                take(v)
    elif isinstance(data, str):
        take(data)
    return found


def _read_head_file(path: Path) -> dict | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        data = read_json(path)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("magic") != MAGIC:
        return None
    return data


def rebuild_head_from_manifest(d: dict[str, Path], call_id: str) -> dict:
    call_id = normalize_call_id(call_id)
    head = empty_head(call_id)
    rows = load_manifest(d["manifest"])
    accepted: dict[int, str] = {}
    unrecoverable = []
    chain_breaks = []
    sources = {}
    state = "open"
    for row in rows:
        if row.get("event") == "unrecoverable":
            for s in row.get("seqs", []):
                unrecoverable.append({"seq": int(s), "declared_at": row.get("declared_at")})
            continue
        if row.get("event") == "state":
            if row.get("state") in STATES:
                state = row["state"]
            continue
        seq = row.get("seq")
        sha = row.get("payload_sha256")
        if isinstance(seq, int) and sha:
            accepted[seq] = sha
        if row.get("chain_break"):
            chain_breaks.append({"seq": seq, "at": row.get("accepted_at")})
        if isinstance(row.get("sources"), dict):
            sources.update({k: v for k, v in row["sources"].items() if v})
    last = max(accepted) if accepted else -1
    head["last_seq"] = last
    head["accepted"] = {str(k): v for k, v in sorted(accepted.items())}
    head["unrecoverable"] = unrecoverable
    head["chain_breaks"] = chain_breaks
    head["sources"] = sources
    head["state"] = state
    # gaps: missing in 0..last not unrecoverable
    unr = {int(x["seq"]) for x in unrecoverable}
    gaps = []
    for s in range(0, last + 1):
        if s not in accepted and s not in unr:
            gaps.append({"seq": s, "noticed": now_iso()})
    head["gaps"] = gaps
    head["updated"] = now_iso()
    # if a sealed copy exists, state is sealed
    if d["sealed_copy"].is_dir() and (d["sealed_copy"] / "head.json").is_file():
        try:
            sh = read_json(d["sealed_copy"] / "head.json")
            if sh.get("state") == "sealed":
                head["state"] = "sealed"
        except (OSError, json.JSONDecodeError):
            pass
    return head


def recover_buffer(d: dict[str, Path], call_id: str) -> dict:
    """Discard tmp leftovers, rebuild a torn/missing head from the manifest."""
    call_id = normalize_call_id(call_id)
    ensure_dirs(d)
    # tmp/ is never authoritative
    if d["tmp"].is_dir():
        for p in d["tmp"].iterdir():
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
    head = _read_head_file(d["head"])
    if head is None:
        prev = _read_head_file(d["head_prev"])
        rebuilt = rebuild_head_from_manifest(d, call_id)
        if prev is not None and prev.get("call_id") == call_id:
            # prefer manifest as authority; prev only fills empty manifest case
            if not load_manifest(d["manifest"]):
                head = prev
            else:
                head = rebuilt
        else:
            head = rebuilt
        save_head(d, head)
    else:
        # reconcile last_seq with manifest (manifest is authority)
        rebuilt = rebuild_head_from_manifest(d, call_id)
        if rebuilt.get("accepted") and rebuilt["accepted"] != head.get("accepted", {}):
            head = rebuilt
            save_head(d, head)
    # re-examine staging: leave files; gaps already listed
    return head


def save_head(d: dict[str, Path], head: dict) -> None:
    head = dict(head)
    head["magic"] = MAGIC
    head["updated"] = now_iso()
    if d["head"].is_file():
        # keep one prev
        data = d["head"].read_bytes()
        atomic_write_bytes(d["head_prev"], data, tmp_dir=d["tmp"])
    atomic_write_json(d["head"], head, tmp_dir=d["tmp"])


def make_chunk(
    *,
    call_id: str,
    seq: int,
    kind: str,
    payload: Any,
    producer: str = "box-watcher",
    covers: dict | None = None,
    sources: dict | None = None,
    prev_accepted_sha256: str | None = None,
    produced_at: str | None = None,
    extra: dict | None = None,
) -> dict:
    if kind not in KINDS:
        raise ICBError(f"unknown chunk kind: {kind}")
    call_id = normalize_call_id(call_id)
    if seq < 0 or not isinstance(seq, int):
        raise ICBError("seq must be an unsigned integer")
    chunk = {
        "magic": MAGIC,
        "call_id": call_id,
        "seq": seq,
        "kind": kind,
        "produced_at": produced_at or now_iso(),
        "producer": producer,
        "covers": covers or {},
        "sources": sources or {},
        "payload_sha256": payload_sha256(payload),
        "prev_accepted_sha256": prev_accepted_sha256,
        "payload": payload,
    }
    if extra:
        chunk.update(extra)
    return chunk


def chunk_standalone_ok(chunk: dict) -> bool:
    if chunk.get("magic") != MAGIC:
        return False
    if not isinstance(chunk.get("seq"), int):
        return False
    if not chunk.get("call_id") or chunk.get("kind") not in KINDS:
        return False
    if "payload" not in chunk:
        return False
    if chunk.get("payload_sha256") != payload_sha256(chunk["payload"]):
        return False
    # payload must not be a mere patch instruction
    if isinstance(chunk["payload"], dict) and chunk["payload"].get("diff_against_seq") is not None:
        return False
    return True


@dataclass
class OfferResult:
    status: str
    reason: str = ""
    seq: int | None = None
    path: str | None = None
    extra: dict = field(default_factory=dict)

    def ok_accepted(self) -> bool:
        return self.status == "accepted"


class CallBuffer:
    def __init__(self, call_id: str, config: dict | None = None):
        self.config = config or default_config()
        self.call_id = normalize_call_id(call_id)
        self.root = Path(self.config.get("buffer_root") or DEFAULT_BUFFER_ROOT)
        self.d = call_dirs(self.root, self.call_id)
        self._closed_cache: set[str] | None = None

    def path(self, key: str) -> Path:
        return self.d[key]

    def _closed_ids(self) -> set[str]:
        if not self.config.get("enforce_last_call_closed", True):
            return set()
        p = self.config.get("last_call_closed_path")
        return closed_call_ids(Path(p) if p else None)

    def is_sealed_on_disk(self) -> bool:
        if self.d["sealed_copy"].is_dir():
            hp = self.d["sealed_copy"] / "head.json"
            if hp.is_file():
                h = _read_head_file(hp)
                if h and h.get("state") == "sealed":
                    return True
        h = _read_head_file(self.d["head"])
        return bool(h and h.get("state") == "sealed")

    def open_or_resume(self) -> dict:
        if self.is_sealed_on_disk():
            raise ICBError(f"call {self.call_id} is already sealed; will not reopen")
        if self.call_id in self._closed_ids():
            raise ICBError(
                f"call {self.call_id} is in last_call_closed.json; refusing to append"
            )
        ensure_dirs(self.d)
        head = recover_buffer(self.d, self.call_id)
        if head.get("call_id") not in (None, self.call_id):
            raise ICBError(f"head call_id {head.get('call_id')} does not match {self.call_id}")
        if head.get("state") == "sealed":
            raise ICBError(f"call {self.call_id} is already sealed; will not reopen")
        if head.get("state") not in ("open", "closing"):
            head["state"] = "open"
            save_head(self.d, head)
        return head

    def load_head(self) -> dict:
        return recover_buffer(self.d, self.call_id)

    def _refuse_stale(self, chunk: dict) -> OfferResult | None:
        cid = chunk.get("call_id")
        try:
            cid_n = normalize_call_id(cid) if cid else ""
        except ICBError:
            cid_n = ""
        if cid_n != self.call_id:
            return OfferResult("refused", "stale: call_id does not match open directory", chunk.get("seq"))
        if self.is_sealed_on_disk():
            return OfferResult("refused", "stale: buffer is sealed", chunk.get("seq"))
        if self.call_id in self._closed_ids():
            return OfferResult("refused", "stale: call is already in last_call_closed.json", chunk.get("seq"))
        head = _read_head_file(self.d["head"]) or self.load_head()
        if head.get("state") in ("sealed",):
            return OfferResult("refused", "stale: state is sealed", chunk.get("seq"))
        return None

    def offer(self, chunk: dict) -> OfferResult:
        """Receive one chunk. Accept, drop, stage, or refuse. Never leaves a partial file in chunks/."""
        ensure_dirs(self.d)
        stale = self._refuse_stale(chunk)
        if stale:
            return stale
        if not chunk_standalone_ok(chunk):
            return OfferResult("refused", "chunk is not a valid standalone ICB1 record", chunk.get("seq"))
        seq = int(chunk["seq"])
        psha = chunk["payload_sha256"]
        head = self.load_head()
        accepted: dict[int, str] = {int(k): v for k, v in (head.get("accepted") or {}).items()}
        last = int(head.get("last_seq", -1))
        unr = {int(x["seq"]) for x in head.get("unrecoverable") or []}

        # content-identical payload under a later (or any other) seq: drop, do not fill a gap
        for existing_seq, existing_sha in accepted.items():
            if existing_sha == psha and existing_seq != seq:
                return OfferResult(
                    "content_duplicate",
                    "same payload hash already accepted under a different seq; not used as gap fill",
                    seq,
                    extra={"existing_seq": existing_seq},
                )

        if seq <= last and seq in accepted:
            if accepted[seq] == psha:
                return OfferResult("duplicate", "same seq and same hash; dropped", seq)
            # conflict: park new bytes, do not replace
            path = self._park(chunk, "conflict")
            return OfferResult(
                "conflict",
                "same seq with a different hash; parked in staging, not accepted",
                seq,
                str(path),
            )

        if seq == last + 1:
            expected_prev = accepted[last] if last >= 0 else None
            got_prev = chunk.get("prev_accepted_sha256")
            if expected_prev != got_prev:
                path = self._park(chunk, "prev_mismatch")
                return OfferResult(
                    "refused",
                    "prev_accepted_sha256 does not match the last accepted payload",
                    seq,
                    str(path),
                    extra={"expected_prev": expected_prev, "got_prev": got_prev},
                )
            return self._accept(chunk, head, chain_break=False)

        if seq > last + 1:
            path = self._park(chunk, "future")
            # record a gap for every missing seq in between
            gaps = list(head.get("gaps") or [])
            known = {int(g["seq"]) for g in gaps} | set(accepted) | unr
            noticed = now_iso()
            for missing in range(last + 1, seq):
                if missing not in known:
                    gaps.append({"seq": missing, "noticed": noticed})
            head["gaps"] = gaps
            save_head(self.d, head)
            return OfferResult(
                "staged",
                f"seq {seq} is ahead of last_seq {last}; parked until predecessors arrive",
                seq,
                str(path),
                extra={"gaps": [g["seq"] for g in gaps]},
            )

        # seq < last but not in accepted: a hole being filled
        if seq < last and seq not in accepted:
            if psha in accepted.values():
                return OfferResult(
                    "content_duplicate",
                    "payload already accepted; not used as gap fill",
                    seq,
                )
            # predecessor for this hole
            prev_seq = seq - 1
            if seq == 0:
                expected_prev = None
            elif prev_seq in accepted:
                expected_prev = accepted[prev_seq]
            elif prev_seq in unr:
                expected_prev = None  # chain break at unrecoverable predecessor
            else:
                # still waiting for prev; park this fill too
                path = self._park(chunk, "future")
                return OfferResult("staged", "predecessor of this gap fill is not yet accepted", seq, str(path))
            got_prev = chunk.get("prev_accepted_sha256")
            chain_break = False
            if prev_seq in unr:
                chain_break = True
            elif expected_prev != got_prev:
                path = self._park(chunk, "prev_mismatch")
                return OfferResult("refused", "gap-fill prev hash mismatch", seq, str(path))
            result = self._accept(chunk, head, chain_break=chain_break)
            self._promote_staging()
            return result

        return OfferResult("refused", f"unhandled seq {seq} with last_seq {last}", seq)

    def _park(self, chunk: dict, tag: str) -> Path:
        seq = int(chunk["seq"])
        short = chunk["payload_sha256"][:12]
        path = self.d["staging"] / f"{seq:04d}-{chunk['kind']}-{tag}-{short}.json"
        atomic_write_json(path, chunk, tmp_dir=self.d["tmp"])
        return path

    def _accept(self, chunk: dict, head: dict, *, chain_break: bool) -> OfferResult:
        seq = int(chunk["seq"])
        kind = chunk["kind"]
        dest = self.d["chunks"] / f"{seq:04d}-{kind}.json"
        if dest.exists():
            existing = read_json(dest)
            if existing.get("payload_sha256") == chunk["payload_sha256"]:
                return OfferResult("duplicate", "chunk file already present with same hash", seq, str(dest))
            return OfferResult("conflict", "chunk file already present with different hash", seq, str(dest))
        if chain_break:
            chunk = dict(chunk)
            chunk["chain_break"] = True
        # write chunk file first, then manifest, then head (design 6.4)
        atomic_write_json(dest, chunk, tmp_dir=self.d["tmp"])
        # verify bytes
        written = dest.read_bytes()
        # just check it parses and hash matches
        on_disk = json.loads(written.decode("utf-8"))
        if on_disk.get("payload_sha256") != chunk["payload_sha256"]:
            dest.unlink(missing_ok=True)
            raise ICBError("chunk verify failed after write")
        row = {
            "seq": seq,
            "kind": kind,
            "payload_sha256": chunk["payload_sha256"],
            "chunk": dest.name,
            "produced_at": chunk.get("produced_at"),
            "accepted_at": now_iso(),
            "producer": chunk.get("producer"),
            "sources": chunk.get("sources") or {},
            "chain_break": bool(chain_break),
        }
        append_manifest_line(self.d["manifest"], row)
        accepted = {int(k): v for k, v in (head.get("accepted") or {}).items()}
        accepted[seq] = chunk["payload_sha256"]
        last = max(accepted) if accepted else seq
        # drop this seq from gaps
        gaps = [g for g in (head.get("gaps") or []) if int(g["seq"]) != seq]
        sources = dict(head.get("sources") or {})
        for k, v in (chunk.get("sources") or {}).items():
            if v:
                sources[k] = v
        breaks = list(head.get("chain_breaks") or [])
        if chain_break:
            breaks.append({"seq": seq, "at": now_iso()})
        head["accepted"] = {str(k): v for k, v in sorted(accepted.items())}
        head["last_seq"] = last
        head["gaps"] = gaps
        head["sources"] = sources
        head["chain_breaks"] = breaks
        head["call_id"] = self.call_id
        head["state"] = head.get("state") or "open"
        save_head(self.d, head)
        return OfferResult("accepted", "accepted", seq, str(dest), extra={"chain_break": chain_break})

    def _promote_staging(self) -> list[OfferResult]:
        """Accept staged in-order (or post-unrecoverable) chunks."""
        results: list[OfferResult] = []
        progressed = True
        while progressed:
            progressed = False
            head = self.load_head()
            last = int(head.get("last_seq", -1))
            unr = {int(x["seq"]) for x in head.get("unrecoverable") or []}
            accepted = {int(k): v for k, v in (head.get("accepted") or {}).items()}
            files = sorted(self.d["staging"].glob("*.json"))
            for path in files:
                try:
                    chunk = read_json(path)
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(chunk, dict) or chunk.get("magic") != MAGIC:
                    continue
                seq = chunk.get("seq")
                if not isinstance(seq, int):
                    continue
                psha = chunk.get("payload_sha256")
                # skip conflicts on already-accepted seqs
                if seq in accepted:
                    continue
                # content duplicate: drop the staged file
                if psha in accepted.values():
                    path.unlink(missing_ok=True)
                    results.append(OfferResult("content_duplicate", "staged content duplicate dropped", seq, str(path)))
                    progressed = True
                    continue
                can_accept = False
                chain_break = False
                if seq == last + 1:
                    expected_prev = accepted[last] if last >= 0 else None
                    if chunk.get("prev_accepted_sha256") == expected_prev:
                        can_accept = True
                elif last + 1 in unr and seq > last + 1:
                    # after a declared hole, later chunks may be accepted with a chain break
                    # only the next present staged seq after the hole
                    first_hole = min(s for s in unr if s > last) if any(s > last for s in unr) else None
                    # accept the lowest staged seq that is after the unrecoverable run
                    if first_hole is not None:
                        can_accept = True
                        chain_break = True
                if can_accept:
                    path.unlink(missing_ok=True)
                    r = self._accept(chunk, self.load_head(), chain_break=chain_break)
                    results.append(r)
                    progressed = True
                    break
        return results

    def declare_unrecoverable(self, seqs: list[int], reason: str = "") -> dict:
        head = self.load_head()
        if head.get("state") == "sealed":
            raise ICBError("cannot declare unrecoverable on a sealed buffer")
        existing = {int(x["seq"]) for x in head.get("unrecoverable") or []}
        accepted = {int(k) for k in (head.get("accepted") or {})}
        added = []
        unrec = list(head.get("unrecoverable") or [])
        for s in seqs:
            s = int(s)
            if s in accepted or s in existing:
                continue
            unrec.append({"seq": s, "declared_at": now_iso(), "reason": reason})
            added.append(s)
            existing.add(s)
        head["unrecoverable"] = unrec
        head["gaps"] = [g for g in (head.get("gaps") or []) if int(g["seq"]) not in existing]
        append_manifest_line(
            self.d["manifest"],
            {"event": "unrecoverable", "seqs": added, "declared_at": now_iso(), "reason": reason},
        )
        save_head(self.d, head)
        promoted = self._promote_staging()
        return {"declared": added, "promoted": [r.__dict__ for r in promoted]}

    def commit_next(
        self,
        kind: str,
        payload: Any,
        *,
        producer: str = "box-watcher",
        covers: dict | None = None,
        sources: dict | None = None,
        extra: dict | None = None,
    ) -> OfferResult:
        """Writer-side: assign the next seq at commit time and accept it."""
        head = self.open_or_resume()
        if head.get("state") in ("sealed",):
            raise ICBError("cannot commit to a sealed buffer")
        # if there are recoverable gaps, do not invent a later seq that would jump
        gaps = [int(g["seq"]) for g in (head.get("gaps") or [])]
        if gaps:
            raise ICBError(f"cannot assign next seq while recoverable gaps exist: {gaps}")
        last = int(head.get("last_seq", -1))
        seq = last + 1
        accepted = {int(k): v for k, v in (head.get("accepted") or {}).items()}
        prev = accepted[last] if last >= 0 else None
        chunk = make_chunk(
            call_id=self.call_id,
            seq=seq,
            kind=kind,
            payload=payload,
            producer=producer,
            covers=covers,
            sources=sources,
            prev_accepted_sha256=prev,
            extra=extra,
        )
        return self.offer(chunk)

    def verify(self) -> dict:
        head = recover_buffer(self.d, self.call_id)
        rows = [r for r in load_manifest(self.d["manifest"]) if "seq" in r and "payload_sha256" in r]
        accepted_files = {}
        file_errors = []
        for p in sorted(self.d["chunks"].glob("*.json")):
            try:
                c = read_json(p)
            except (OSError, json.JSONDecodeError) as e:
                file_errors.append({"path": p.name, "error": f"unreadable: {e}"})
                continue
            if not chunk_standalone_ok(c):
                file_errors.append({"path": p.name, "error": "not standalone or hash mismatch"})
                continue
            accepted_files[int(c["seq"])] = c
        accepted = {int(k): v for k, v in (head.get("accepted") or {}).items()}
        last = int(head.get("last_seq", -1))
        unr = sorted({int(x["seq"]) for x in head.get("unrecoverable") or []})
        missing = []
        hash_mismatch = []
        for s in range(0, last + 1):
            if s in accepted:
                if s not in accepted_files:
                    missing.append(s)
                elif accepted_files[s]["payload_sha256"] != accepted[s]:
                    hash_mismatch.append(s)
            elif s not in set(unr):
                missing.append(s)
        staged = [p.name for p in sorted(self.d["staging"].glob("*.json"))]
        empty = last < 0 and not rows
        complete = (not empty) and (not missing) and (not hash_mismatch) and (not file_errors)
        # remaining recoverable gaps?
        recoverable_gaps = [int(g["seq"]) for g in (head.get("gaps") or []) if int(g["seq"]) not in set(unr)]
        if recoverable_gaps:
            complete = False
        report = {
            "magic": MAGIC,
            "call_id": self.call_id,
            "verified_at": now_iso(),
            "state": head.get("state"),
            "last_seq": last,
            "n_accepted": len(accepted),
            "unrecoverable": unr,
            "recoverable_gaps": recoverable_gaps,
            "missing": missing,
            "hash_mismatch": hash_mismatch,
            "file_errors": file_errors,
            "staged": staged,
            "chain_breaks": head.get("chain_breaks") or [],
            "empty": empty,
            "complete": complete,
            "ok_to_seal": complete and head.get("state") != "sealed",
        }
        if empty:
            report["reason"] = "no buffer"
            report["ok_to_seal"] = False
        elif head.get("state") == "sealed":
            report["reason"] = "already sealed"
            report["ok_to_seal"] = False
            report["already_sealed"] = True
        elif not complete:
            report["reason"] = "incomplete or inconsistent"
        else:
            report["reason"] = "complete"
        atomic_write_json(self.d["verify"], report, tmp_dir=self.d["tmp"])
        return report

    def seal(self) -> dict:
        """Verify the set is complete and mark it sealed. Does not run official close-out writes."""
        if self.is_sealed_on_disk() and (_read_head_file(self.d["head"]) or {}).get("state") == "sealed":
            report = self.verify()
            report["sealed"] = True
            report["reason"] = "already sealed"
            return report
        report = self.verify()
        if not report.get("ok_to_seal"):
            report["sealed"] = False
            return report
        head = self.load_head()
        head["state"] = "closing"
        save_head(self.d, head)
        append_manifest_line(self.d["manifest"], {"event": "state", "state": "closing", "at": now_iso()})
        # final verify after closing flag
        report = self.verify()
        if not report.get("complete"):
            report["sealed"] = False
            report["reason"] = "failed final verify while closing"
            return report
        head = self.load_head()
        head["state"] = "sealed"
        head["sealed_at"] = now_iso()
        save_head(self.d, head)
        append_manifest_line(self.d["manifest"], {"event": "state", "state": "sealed", "at": now_iso()})
        # copy to sealed/<call8>/; do not delete the working copy
        dest = self.d["sealed_copy"]
        if dest.exists():
            raise ICBError(f"sealed copy already exists: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.d["base"], dest, ignore=shutil.ignore_patterns("tmp", "*.tmp"))
        # ensure sealed copy head says sealed
        sealed_head_path = dest / "head.json"
        if sealed_head_path.is_file():
            sh = read_json(sealed_head_path)
            sh["state"] = "sealed"
            sh["sealed_at"] = head.get("sealed_at")
            atomic_write_json(sealed_head_path, sh, tmp_dir=dest / "tmp")
        report = self.verify()
        report["sealed"] = True
        report["sealed_at"] = head.get("sealed_at")
        report["sealed_path"] = str(dest)
        atomic_write_json(self.d["verify"], report, tmp_dir=self.d["tmp"])
        if (dest / "tmp").is_dir():
            shutil.rmtree(dest / "tmp", ignore_errors=True)
        return report


def ingest_pc_partial(buf: CallBuffer, src: Path, *, note: str = "") -> OfferResult:
    """Record a mid-call PC snapshot that is already on the box.

    Copies the file into the call's pc-snapshots/ folder (inside the buffer
    only) and commits a pc_partial_ref chunk. Does not write transcripts/raw,
    does not run archive_stage.py, and does not touch the PC.
    """
    src = Path(src)
    if not src.is_file():
        raise ICBError(f"pc partial source not found: {src}")
    data = src.read_bytes()
    h = sha256_bytes(data)
    buf.open_or_resume()
    dest_dir = buf.d["pc_snapshots"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.exists():
        if sha256_bytes(dest.read_bytes()) != h:
            dest = dest_dir / f"{src.stem}.{h[:12]}{src.suffix}"
        else:
            dest = dest  # identical
    if not dest.exists():
        atomic_write_bytes(dest, data, tmp_dir=buf.d["tmp"])
    payload = {
        "filename": src.name,
        "stored_as": dest.name,
        "bytes": len(data),
        "sha256": h,
        "note": note or "box-local copy of a mid-call PC snapshot; official raw/partial store stays with archive_call.py",
    }
    return buf.commit_next(
        "pc_partial_ref",
        payload,
        producer="pc-stage",
        covers={"from": src.name, "to": src.name},
        sources={"partial_sha256": h},
    )


def working_digest_from_turns(turns: list[dict], *, limit: int = 30) -> dict:
    """A self-contained working digest. Never written to near_field_digest.txt."""
    slice_ = turns[-limit:]
    lines = []
    for t in slice_:
        speaker = t.get("speaker") or t.get("role") or "?"
        text = (t.get("text") or "").replace("\n", " ")
        at = t.get("at") or t.get("atMs") or t.get("produced_at") or ""
        tid = t.get("id") or ""
        lines.append(f"{speaker} {at} {tid}: {text}")
    body = "\n".join(lines)
    return {
        "kind": "working_digest",
        "canonical": False,
        "note": "Working digest in the buffer only. Canonical near_field_digest.txt is built at close and must pass digest-check.",
        "n_turns_total": len(turns),
        "n_turns_included": len(slice_),
        "text": body,
        "text_sha256": sha256_bytes(body.encode("utf-8")),
    }


def turns_index_payload(turns: list[dict], *, source_file: str = "", source_sha256: str = "") -> dict:
    entries = []
    for t in turns:
        text = t.get("text") or ""
        entries.append(
            {
                "id": t.get("id") or "",
                "speaker": t.get("speaker") or t.get("role") or "?",
                "at": t.get("at") or t.get("atMs") or "",
                "text_sha256": sha256_bytes(str(text).encode("utf-8")),
                "text_len": len(str(text)),
            }
        )
    return {
        "n": len(entries),
        "entries": entries,
        "source_file": source_file,
        "source_sha256": source_sha256,
        "note": "Mechanical index only; no prose.",
    }


def load_turns_from_app_json(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    h = sha256_bytes(raw)
    data = json.loads(raw.decode("utf-8"))
    out = []
    for t in data.get("turns") or []:
        if not isinstance(t, dict):
            continue
        out.append(
            {
                "id": t.get("id") or "",
                "speaker": t.get("speaker") or "",
                "text": t.get("text") or "",
                "atMs": t.get("atMs"),
                "at": t.get("atMs"),
            }
        )
    return out, h


def current_call_file(config: dict) -> Path:
    return Path(config.get("run_dir") or (JOB_DIR / "run")) / "current_call"


def pid_file(config: dict, call_id: str) -> Path:
    return Path(config.get("run_dir") or (JOB_DIR / "run")) / f"{normalize_call_id(call_id)}.pid"


def log_file(config: dict, call_id: str) -> Path:
    return Path(config.get("log_dir") or (JOB_DIR / "logs")) / f"watcher-{normalize_call_id(call_id)}.log"


def read_pid(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        pid = int(path.read_text(encoding="utf-8").strip().split()[0])
    except (OSError, ValueError):
        return None
    return pid


def pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def find_running_watchers(config: dict) -> list[tuple[str, int]]:
    run = Path(config.get("run_dir") or (JOB_DIR / "run"))
    found = []
    if not run.is_dir():
        return found
    for p in run.glob("*.pid"):
        if p.name == "current_call":
            continue
        call = p.stem
        pid = read_pid(p)
        if pid and pid_is_running(pid):
            found.append((call, pid))
        elif pid and not pid_is_running(pid):
            # leftover pid file from a dead process
            try:
                p.unlink()
            except OSError:
                pass
    return found
