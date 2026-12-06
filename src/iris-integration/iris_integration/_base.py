"""Read-only import access to the sibling packages this staging package reuses.

Adds branches/base-agent-beta and jobs/conduct-eval to sys.path so their modules can be imported
unchanged (attribution: base_agent_beta.conduct, .logs, .store, .clock, .context_discipline;
conduct_eval.recorded). Nothing is copied or edited.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # jobs/iris-integration
JOBS = HERE.parent                                      # jobs/
OPENTRAIN = JOBS.parent                                 # /workspace/iris
for p in (OPENTRAIN / "branches" / "base-agent-beta", JOBS / "conduct-eval"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from base_agent_beta import conduct as base_conduct            # noqa: E402
from base_agent_beta.logs import ChainLog                       # noqa: E402
from base_agent_beta.store import UserStore                     # noqa: E402
from base_agent_beta.clock import Clock, FixedClock             # noqa: E402
from base_agent_beta import context_discipline as base_cd       # noqa: E402
from conduct_eval import recorded as ce_recorded                # noqa: E402

STOP = set("""a an the and or but so of to in on at for with is are was were be been it its it's that this
these those i you we they he she my your our me us them as if then than not no yes do does did just
can could would should will what when where who how which there here from by about into out up down
over very really also like""".split())


def content_words(text: str) -> list[str]:
    import re
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) > 3 and w not in STOP]


def overlap(a: str, b: str) -> float:
    """Share of a's content words that also appear in b (0..1). 0 when a has none."""
    wa, wb = set(content_words(a)), set(content_words(b))
    return round(len(wa & wb) / len(wa), 3) if wa else 0.0
