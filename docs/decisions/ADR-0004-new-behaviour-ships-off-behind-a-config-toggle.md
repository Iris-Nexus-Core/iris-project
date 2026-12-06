# ADR-0004: New behaviour ships off behind a config toggle

* **Date:** 2026-11-24
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-24: close-out driver "shipped OFF" (5:30 PM), cognitive-architecture findings "shipped OFF" (10:01 PM), thinking box v1 "shipped OFF" (10:16 PM), audio enrichment "built and shipped OFF" (11:20 PM)

## Context
Features are built while calls may be live and the owner decides when they go on.

## Decision
Every new subsystem or behaviour change lands disabled behind a JSON toggle (and usually an env override); turning it on is a separate, logged decision.

## Consequences
Safe to merge mid-call; the CHANGELOG records each on/off switch. Costs a second step to enable.
