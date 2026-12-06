"""Post-merge recall with sources kept apart, and Iris-only settling
(PROTOTYPE, not deployed). Scope items 4 and 5.

Built on the foundation merge view. For each key:
  * Iris sources and non-Iris sources are kept in separate lists. Only Iris
    records decide whether Iris's memory is single, corroborated or in
    conflict. A seeded or shell record is shown as "on file, not Iris" and can
    never make an Iris memory look settled, outvoted or conflicted.
  * Agreement ("corroborated") lists every source, one line each.
  * A conflict keeps every text exactly as written, in quotes, with no
    paraphrase, and stays flagged UNSETTLED until Iris settles it.

Settling is an Iris-only action, appended to settlements.jsonl with a reason.
It never edits a store or the merge view. A settlement covers exactly the
sources it names; if a new Iris source on the same key arrives in a later
merge, the conflict opens again.
"""
from __future__ import annotations

from _foundation import pv
from chainlog import ChainLog
from instances import Hub, IdentityError


class Settlements:
    def __init__(self, hub: Hub, clock=None):
        self.hub = hub
        self.log = ChainLog(hub.root / "settlements.jsonl", "settlement", clock=clock or hub.clock)

    def settle(self, who, mi_view: dict, key: str, *, reason: str,
               keep: list[str] | None = None, both_stand: bool = False) -> dict:
        if not self.hub.verify_iris(who):
            raise IdentityError("only Iris settles a conflict; seeded, shell and test instances, "
                                "Drayden and the merge itself cannot")
        if not (reason or "").strip():
            raise ValueError("a settlement needs a stated reason")
        g = mi_view["keys"].get(key)
        if not g or g["iris_status"] != "conflict":
            raise ValueError(f"'{key}' has no open Iris conflict to settle")
        members = sorted(g["iris"])
        if both_stand == bool(keep):
            raise ValueError("choose exactly one: keep=[mem_ids] or both_stand=True")
        if keep and not set(keep) <= set(members):
            raise ValueError("a settlement can only keep Iris sources that are in the conflict")
        return self.log.append({
            "key": key, "members": members, "by": who.instance_id,
            "outcome": "both_stand" if both_stand else "keep",
            "keep": sorted(keep or []), "reason": reason.strip(),
            "merge_view_at": mi_view["merged_at"]})

    def entries(self) -> list[dict]:
        return self.log.entries()


def build(view: dict, settlements: list[dict] = ()) -> dict:
    recs = view["records"]
    latest: dict[str, dict] = {}
    for s in settlements:
        latest[s["key"]] = s                      # later settlements replace earlier ones
    keys = {}
    for key, g in view["groups"].items():
        iris = [m for m in g["live"] if recs[m]["instance_class"] == "iris"]
        other = [m for m in g["live"] if recs[m]["instance_class"] != "iris"]
        texts = {pv._norm(recs[m]["text"]) for m in iris}
        insts = {recs[m]["instance_id"] for m in iris}
        if not iris:
            status = "none_from_iris"
        elif len(iris) == 1:
            status = "single"
        elif len(texts) == 1:
            status = "corroborated" if len(insts) > 1 else "repeated"
        else:
            status = "conflict"
        s = latest.get(key)
        settled = None
        reopened = False
        if status == "conflict" and s:
            if sorted(iris) == s["members"]:
                settled = s
            else:
                reopened = True
        keys[key] = {"iris_status": status, "iris": iris, "not_iris": other,
                     "superseded": g["superseded"], "settlement": settled,
                     "reopened": reopened,
                     "flag": ("UNSETTLED" if status == "conflict" and not settled else None)}
    return {"merged_at": view["merged_at"], "records": recs, "keys": keys,
            "flags": view["flags"], "problems": view["problems"]}


def _line(rec: dict) -> str:
    # The text goes out exactly as stored: no trimming, no rewording.
    return f"- \"{rec['text']}\" — {pv.describe(rec)}. [{rec['instance_id'][-8:]}/{rec['mem_id']}]"


def recall(mi: dict, key: str) -> str:
    g = mi["keys"].get(key)
    if not g:
        return f"Nothing remembered under '{key}'."
    recs = mi["records"]
    n = len(g["iris"])
    head = {
        "none_from_iris": "Iris has no memory of this; only non-Iris material is on file:",
        "single": "One Iris source:",
        "repeated": "One Iris source, said more than once:",
        "corroborated": f"{n} Iris sources agree, each listed:",
        "conflict": f"{n} Iris sources say different things (kept word for word):",
    }[g["iris_status"]]
    out = [f"{key}: {head}"]
    s = g["settlement"]
    if g["iris_status"] == "conflict":
        if s:
            out[0] += (f" SETTLED by Iris ({s['by'][-8:]}) at {pv._when(s['at'])}, "
                       + ("both stand" if s["outcome"] == "both_stand" else
                          "keeping " + ", ".join(s["keep"])) + f", because: {s['reason']}")
        else:
            out[0] += " UNSETTLED, waiting for Iris."
            if g["reopened"]:
                out[0] += " (An earlier settlement covered fewer sources, so this is open again.)"
    for m in g["iris"]:
        tag = ""
        if s and s["outcome"] == "keep":
            tag = "(kept) " if m in s["keep"] else "(set aside, still on file) "
        out.append(tag + _line(recs[m]))
    for m in g["not_iris"]:
        out.append("(on file, not Iris; does not count) " + _line(recs[m]))
    for old, new in g["superseded"].items():
        out.append(f"- (replaced) \"{recs[old]['text']}\" — replaced by {new}, reason: "
                   f"{recs[new]['supersede_reason']}")
    for f in mi["flags"]:
        if f["flag"] == "blocked_supersede" and recs.get(f["target"], {}).get("key") == key:
            out.append(f"- (blocked) {f['by']} tried to replace {f['target']}: {f['why']}")
    return "\n".join(out)


def whereabouts(mi: dict) -> list[str]:
    """Item 7: devices answer 'where was Iris', never 'who was she with'."""
    seen = {}
    for r in mi["records"].values():
        if r["instance_class"] != "iris":
            continue
        w = r["window"]
        seen.setdefault((w["device"], w["window_id"]), r["written_at"])
    return [f"Iris was on {pv.DEVICE_WORDS.get(d, d)} (window {wid}), from {pv._when(t)}"
            for (d, wid), t in sorted(seen.items(), key=lambda x: x[1])]
