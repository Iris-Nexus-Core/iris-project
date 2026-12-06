# Pre-ship manifest

The machine-readable list is `PRE_SHIP_MANIFEST.json`; `python3 -m base_agent.shipcheck` prints the current blockers. At build start all nine items are open, so the build is **not shippable**, by design.

| ID | Must be done before ship |
|---|---|
| S1 | Values documents posted into `slots/values/` |
| S3 | Base agent identity material (never a protected persona) posted into `slots/identity/` |
| D1 | Model backend chosen and wired behind the decide interface |
| D3 | Plain-language note for the tester: what it is, what it stores, how to delete it |
| D4 | Log return route from the phone to Drayden decided |
| D5 | Source of human-to-human trust signals decided, with the tester's consent |
