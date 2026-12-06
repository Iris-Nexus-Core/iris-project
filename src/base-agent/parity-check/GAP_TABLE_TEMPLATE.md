# Pre-merge parity check: gap-table template

Approved: Tuesday, November 24, 2026, 6:23 PM MST, voice call 83465010.
Written: Tuesday, November 24, 2026, about 6:26 PM MST (America/Phoenix).

Copy this file. Do not fill in this original. File the filled copy with the review of that check, for example under `reviews/parity-check-<date>/`, or next to the merge proposal it precedes. Leave the sort category, Drayden's decision, and the decision date blank until he has decided the item. The column layout follows the November 17, 2026 audit, with the decision columns that the standard practice requires.

How to fill the table is in `PROCEDURE.md` in this folder. Presence classes and sort categories are defined there.

## Header (fill this first)

- Date and time (America/Phoenix):
- Requested on (call or message):
- Prepared by:
- Reference build (name, version or phase, folder):
- Live agent (what counts as the live path, and which folders were searched):
- Merge under consideration (named, not applied):
- Status: Audit only / Decide in progress / All gaps decided / Integrate in progress

## Capability table

| # | Capability | Present in the reference build? | Present in the live agent? | Evidence / file | Presence class | Sort category | Reasoning | Discussion status | Drayden's decision | Date |
|---|---|---|---|---|---|---|---|---|---|---|
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |
|  |  |  |  |  |  |  |  | Open |  |  |

Column notes:

- **#** is a stable id for this check (for example F1). Reuse an earlier id only when it is the same capability.
- **Capability** is the short name of the feature, with the defining file or module in the reference build when there is one.
- **Present in the reference build?** and **Present in the live agent?** are yes, no, or partial. "Partial" goes with presence class "A, narrow" or with a B that covers only part of the feature.
- **Evidence / file** names the file, rule, test, or live record that supports the two presence answers. If a search found nothing, say where you looked.
- **Presence class** is A, A narrow, B, C, or D, assigned in the audit step from the files, not from a preferred outcome.
- **Sort category** is one of: left out on purpose, worth keeping in parallel, actually missing. Leave it blank until Drayden decides. Class A items that are not narrow do not need a sort category. Class D items, if he agrees they do not apply, are recorded as left out on purpose.
- **Reasoning** is the plain-language basis for the presence class, and later for the sort category, including any live miss or test result.
- **Discussion status** is Open, Decided, or Deferred.
- **Drayden's decision** is his own wording, or a short accurate paraphrase he has accepted, not a category label by itself.
- **Date** is the date and time of his decision, in America/Phoenix. It is never earlier than the discussion.

## Counts

| Presence class | Count | Items |
|---|---|---|
| (A) Integrated |  |  |
| (A, narrow) |  |  |
| (B) Rule or text only, or built but not wired |  |  |
| (C) Absent |  |  |
| (D) Not applicable by design |  |  |
| **Total** |  |  |

Gaps that need a decision are every B, every C, every narrow A, and every D that has not yet been confirmed.

## Reverse direction (optional)

Capabilities the live agent has that the reference build lacks. These are not gaps in the live agent. List them when the merge might carry them the other way, or might overwrite them. They become discussion items only in that case.

| # | Capability | Evidence / file | Notes | Discussion status | Drayden's decision | Date |
|---|---|---|---|---|---|---|
|  |  |  |  |  |  |  |

## Decision log

Fill this during the decide step. One row per gap that needed a decision.

| # | Sort category | Drayden's decision | Date (America/Phoenix) | Follow-up (proposal, out of scope, or deferred) |
|---|---|---|---|---|
|  |  |  |  |  |
