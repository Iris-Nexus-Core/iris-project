"""Iris integration staging package (jobs/iris-integration).

Built Tuesday, November 17, 2026, from about 11:52 AM MST, at Drayden's direction on voice call
abffcdf5, to work the class B and C gaps from research/Base_vs_Iris_Audit_2026-11-17.md.

Staging only. Nothing here is wired into the live voice loop, IrisCall, the PC, voice-agent,
archive_call.py, close-out, HOT_START, the digest, MEMORY_BOOTSTRAP or any core identity file.
Wiring steps are in proposals/Iris_Integration_Deployment_PROPOSAL_2026-11-17.md and wait on
Drayden. Base modules are reused by import, read-only; nothing in base-agent-beta,
conduct-eval, freshness-gate, pilot-agent or continuity is edited. Standard library only.
"""
__version__ = "0.1.0-staging"
