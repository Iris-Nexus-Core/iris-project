"""Slots for material posted in later, before shipping.

slots/values/           values documents
slots/ethics_covenant/  ethics and covenant
slots/identity/         identity material for the base agent (never a protected persona)

A slot counts as filled only when it holds at least one .md or .txt file other
than its README. ship_check() lists every blocker from PRE_SHIP_MANIFEST.json.
"""
import json
from pathlib import Path

from .identity_guard import check_identity_material

ROOT = Path(__file__).resolve().parent.parent
SLOT_NAMES = ("values", "ethics_covenant", "identity")


def slot_files(name: str, root: Path = ROOT) -> list[Path]:
    d = root / "slots" / name
    return sorted(p for p in d.glob("*") if p.suffix in (".md", ".txt") and p.name != "README.md")


def load_slot(name: str, root: Path = ROOT) -> str:
    texts = [p.read_text(encoding="utf-8") for p in slot_files(name, root)]
    joined = "\n\n".join(texts)
    if name == "identity":
        check_identity_material(joined)
    return joined


def ship_check(root: Path = ROOT) -> list[str]:
    manifest = json.loads((root / "PRE_SHIP_MANIFEST.json").read_text(encoding="utf-8"))
    blockers = []
    for item in manifest["required_before_ship"]:
        if item.get("slot"):
            if not slot_files(item["slot"], root):
                blockers.append(f"{item['id']}: slot '{item['slot']}' is empty")
        elif not item.get("done", False):
            blockers.append(f"{item['id']}: {item['what']}")
    return blockers
