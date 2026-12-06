# Pre-merge parity check: written procedure

Approved: Tuesday, November 24, 2026, 6:23 PM MST, voice call 83465010.
Written: Tuesday, November 24, 2026, about 6:26 PM MST (America/Phoenix).
Status: the practice is in place. This document does not itself run the check.


## 1. Purpose

This is a repeatable check that is run before any merge. It lists every capability gap between a reference build and the live agent, and it sorts each gap three ways: left out on purpose, worth keeping in parallel, or actually missing.

The reason is to keep a merge from silently dropping, overwriting, or adding a capability. A gap is visible, discussed, and decided before any code or rule is changed. The method already existed in the November 17, 2026 audit; this file writes that method down so it can be used the same way every time.

## 2. Terms

- **Reference build.** The source being compared from. This is usually a package, branch, or job whose capabilities might be merged into the live agent, or the other way around. Name the build, its version or phase, and its root folder at the top of the gap table.
- **Live agent.** The assistant's operating setup as it actually runs today: the files loaded at call start, the close-out path, the capture path, and any other code or rules that already shape a live session. It is not a staging folder, a proposal, or a test harness.
- **Gap.** A capability that is not present in the same form on both sides. An item that is already integrated in the same form is listed for completeness, but it is not a gap and does not need a decision. An item whose live coverage is only partial still counts as a gap.
- **Left out on purpose.** Drayden's decision that the live agent should not gain this capability, or that the reference build should not gain the live agent's form of it. The difference is kept, and no merge step is written for it.
- **Worth keeping in parallel.** Drayden's decision that both forms should continue to exist side by side, without folding one into the other. Each side may keep its own file, rule, or tool. The gap remains visible so a later merge does not collapse them by accident.
- **Actually missing.** Drayden's decision that the capability should be considered for integration. This is not approval to change files. Integration still needs its own proposal and a later yes.
- **Presence class.** The factual standing of a capability in the live agent, taken from the November 17 audit method, and filled in during the audit step, before any decision:
  - **(A) Integrated.** Mechanized and part of the running setup: it runs at call start, in close-out, or in capture. "Narrow" means it covers only part of what the reference feature covers.
  - **(B) Rule or text only, or built but not wired.** The behavior exists as a rule in a loaded file, or code exists but is run by hand, staged, or not in the live path. The evidence cell says which.
  - **(C) Absent.** No rule in a loaded file and no code in the live setup.
  - **(D) Not applicable to the live agent by design.** The reason is given, and the item is still listed.

## 3. Rules, and the reason behind each

1. **The check runs before any merge, every time.** Reason: Drayden set this as standard practice on November 19, 2026. A merge that starts from memory, or from an old audit, can miss a gap that has opened or closed since then.
2. **Audit first, decide second, integrate third.** Reason: a decision made before the evidence is written is a guess, and an integration made before a decision is an automatic change. The November 17 order is kept: list and classify first, discuss second, and only then write or apply a merge proposal.
3. **Every gap is a discussion item, never an automatic change.** Reason: presence class, sort category, and priority are findings or recommendations, not authority to edit. No file is created, wired, or deleted as a result of the audit itself.
4. **Drayden decides each gap.** Reason: the three sort categories are his to assign. The person running the check may propose a category and a reason, but the recorded decision is his, with a date. Until he has decided a gap, its sort category and decision cells stay blank, and no integrate step is written for it.
5. **Nothing is backdated, and old decisions are not silently reused.** Reason: a decision from an earlier audit still has to be checked against the present files. If it still holds, it is copied forward with today's date and a pointer to the earlier record. If it does not, it is listed as open.

## 4. Inputs

- This procedure, and the gap-table template in the same folder (`GAP_TABLE_TEMPLATE.md`).
- The reference build: its README or design notes, source, tests, and version or phase mark.
- The live agent: the files actually loaded at call start, the close-out and capture tools in the live path, and recent evidence such as a call record or a test run. Say which folders were searched.
- Prior audits and recorded decisions, if any, used only as history, not as a substitute for a fresh look at the files.
- The merge or proposal under consideration, named but not applied.

Do not use staging output, unapplied proposals, or a test harness as proof that a capability is already in the live path.

## 5. Outputs

- A filled gap table, dated, copied from the template, and stored with the review of that check (suggested: `reviews/parity-check-<date>/` or next to the merge proposal it precedes).
- A short counts table of presence classes, and a list of gaps that still need a decision.
- After the decide step: each gap carries Drayden's decision, the sort category, the date, and the discussion status.
- After the integrate step: only the work he approved, done under the merge-path checklist, with the usual backups and tests. The check itself produces no code change.

The check is complete as an audit when the gap table is filled and no automatic change has been made. The decide and integrate steps are later stages of the same practice, not part of writing the table.

## 6. Steps, in order

### Step 1. Audit

Work read-only. Do not edit the reference build, the live agent, or any proposal.

1. Name both sides at the top of a fresh copy of the template: what the reference build is, what counts as the live path, the date and time, and the call or request that asked for the check.
2. List every capability of the reference build, by area or phase, as the November 17 audit did. Give each item a stable id, a short name, and the file or module that defines it.
3. For each item, record whether it is present in the reference build, whether it is present in the live agent, the evidence (file, rule, test, or live record), and the presence class (A, B, C, or D). If class A is only partial, mark it "A, narrow" and treat the missing part as a gap.
4. If the live agent has capabilities the reference build lacks, list them in a separate reverse-direction section. Those are not gaps in the live agent. They are discussion items only if the merge might carry them the other way, or might overwrite them.
5. Count the presence classes. Rank the gaps (classes B and C, and any narrow A) if a priority order would help the discussion, and say what the ranking is based on, such as live harm, integrity, or reach.
6. Leave sort category, Drayden's decision, and the decision date blank. Set discussion status to "Open."

When this step ends, the only new file should be the filled table and any review notes that accompany it.

### Step 2. Decide

1. Walk every gap with Drayden. Integrated items (class A, not narrow) are shown for context and do not need a sort category. Class D items are still confirmed with him, because "not applicable by design" is a claim until he accepts it; if he agrees, record the sort category as left out on purpose.
2. Assign each gap exactly one sort category: left out on purpose, worth keeping in parallel, or actually missing. Write the reason in the table, in plain language, with the evidence that was used.
3. Record his decision, the date and time (America/Phoenix), and set discussion status to "Decided." A deferral is a decision only if he says to defer; write that, and leave the item out of the integrate step.
4. Do not change any operating file in this step.

### Step 3. Integrate

1. Begin this step only after steps 1 and 2 are finished and every gap has a recorded decision or an explicit deferral.
2. Follow `MERGE_PATH_CHECKLIST.md` in this folder. Write or update a merge proposal only for the gaps marked actually missing, and only for the work he has approved. Items left out on purpose, and items kept in parallel, are named in the proposal as out of scope, with a pointer to the decision.
3. Apply nothing from the proposal until he gives a separate yes for the application. Back up every existing file before editing, run the relevant tests, and put core-file changes through `core_gate.py`.
4. After the work, note in the gap table what was applied, with the date. Unapplied items stay visible.

## 7. Who decides

Drayden decides each gap. The person running the check fills the factual columns, may suggest a sort category, and must not treat a suggestion as a decision. Nothing in the reference build or the live agent changes automatically, including when a gap is marked actually missing.

## 8. Files in this practice

- `jobs/base-agent/parity-check/PROCEDURE.md` — this procedure.
- `jobs/base-agent/parity-check/GAP_TABLE_TEMPLATE.md` — the table to copy and fill.
- `jobs/base-agent/parity-check/MERGE_PATH_CHECKLIST.md` — the merge-path checklist; the parity check is its first required step.

## 9. Origin

