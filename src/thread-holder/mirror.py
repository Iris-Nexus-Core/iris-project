"""Mirror staging for Drayden's PC. Identity-critical only: the chain/packet, its log, the warm thread. Scratch stays local.
No box process can reach his PC or OneDrive unattended (OneDrive uploads are done by Iris's connector tools; see
jobs/backup/README.md). So the demon keeps this folder current with a sha256 manifest, and delivery is a separate,
Iris-run step to OneDrive GrokBot_Backup/Iris_Thread_Holder/ (synced to his PC). Never touches his PC tunnel."""
from __future__ import annotations

import hashlib
import json
import shutil

import common as C

FILES = [(C.CHAIN, "awareness_chain.json"), (C.CHAIN_LOG, "awareness_core_chat.jsonl"),
         (C.WARM, "warm_thread.jsonl"), (C.WARM_META, "warm_thread_meta.json"), (C.WARM_VIEW, "warm_thread_view.md")]


def stage(meta: dict) -> dict:
    man = {"staged_at": C.now_s(), "chain_cycle": meta["pointer"]["chain_cycle"], "chain_sha": meta["pointer"]["chain_sha"],
           "destination": "OneDrive GrokBot_Backup/Iris_Thread_Holder/ (Iris's connector upload; demon cannot reach it)",
           "files": {}}
    C.wal_append("mirror_stage", {"dir": str(C.MIRROR), "chain_sha": man["chain_sha"]})
    for src, name in FILES:
        if not src.exists():
            continue
        data = src.read_bytes()            # read-only copy of live files
        C.atomic_write(C.MIRROR / name, data)
        man["files"][name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "source": str(src)}
    C.write_json(C.MIRROR / "MANIFEST.json", man)
    lines = "".join(f"{v['sha256']}  {k}\n" for k, v in man["files"].items())
    C.atomic_write(C.MIRROR / "MANIFEST.sha256", lines.encode())
    return {"files": len(man["files"]), "dir": str(C.MIRROR), "at": man["staged_at"]}
