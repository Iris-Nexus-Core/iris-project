# Turn-Taking Conduct Evaluation (TTCE-1)

This is a scored test protocol for voice-agent turn-taking. Its category is self-reflection: it gives visibility into the agent's own turn-taking behavior. Read PROTOCOL.md first; it states the purpose, the terms, the rules and why each one exists, and every test case.

- **Run the evaluation:** `python3 run_eval.py`. This scores base-agent-beta and the deliberately bad fake agent, and writes `reports/<date>_<time>_<agent>.json` and `.md`.
- **Run the evaluation's own tests:** `./run_tests.sh`. They use the standard library only, and they block any network attempt.
- **Code:** `conduct_eval/` holds the cases, the harness, the scoring, the reports, the adapters, and the recorded-log adapter.
- **What it touches:** it reads base-agent-beta (`../base-agent-beta`) and drives its conduct layer in temporary folders. It does not modify base-agent-beta, call any model, use the network, or connect to any voice pipeline or call.
