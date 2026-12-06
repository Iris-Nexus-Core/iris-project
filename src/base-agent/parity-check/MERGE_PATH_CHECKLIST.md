# Merge path checklist

Approved: Tuesday, November 24, 2026, 6:23 PM MST, voice call 83465010.
Written: Tuesday, November 24, 2026, about 6:26 PM MST (America/Phoenix).


The pre-merge parity check is the required first step. Do not skip it, and do not start a merge from memory or from an old audit alone. The written procedure and the gap-table template are in this folder.

Copy the list below into the review folder for the merge, and check each step off there. Do not check steps off in this original.

## Checklist

1. **Audit (required first).** Copy `GAP_TABLE_TEMPLATE.md`, fill it from a fresh look at the reference build and the live agent, and stop. Work read-only. Every capability gap is listed. Sort category and Drayden's decision stay blank. No operating file is changed.
   - [ ] Gap table filled and dated.
   - [ ] Counts completed.
   - [ ] Confirmed: no file in the reference build or the live agent was edited in this step.

2. **Decide.** Walk every gap with Drayden. Record his sort category (left out on purpose, worth keeping in parallel, or actually missing), his decision, and the date. Nothing is an automatic change. A deferral is written as a deferral.
   - [ ] Every gap is Decided or Deferred.
   - [ ] Confirmed: no operating file was edited in this step.

3. **Propose, only after steps 1 and 2.** Write or update a merge proposal only for gaps marked actually missing, and only for the work under discussion. Name the items left out on purpose, and the items kept in parallel, as out of scope, with a pointer to the decision.
   - [ ] Proposal written or updated.
   - [ ] Out-of-scope gaps are named, not silently dropped.
   - [ ] The proposal has not been applied.

4. **Apply, only after a separate yes.** Back up every existing file before editing. Put core-file changes through `core_gate.py`. Do not treat approval of the practice, or a decision that a gap is missing, as approval to apply the proposal.
   - [ ] Separate approval recorded (call or message, date and time).
   - [ ] Backups taken.
   - [ ] Approved items applied; nothing else.

5. **Verify.** Run the relevant tests, including the top-level suite when project files were changed. Note in the gap table what was applied, with the date. Leave unapplied items visible.
   - [ ] Tests run, result recorded.
   - [ ] Gap table updated.
   - [ ] Changelog entry appended, after a backup of the changelog.
