# Status

Phase 3, the agent, is built (2026-12-29). Before it can be merged:

1. A person checks the 50 questions in `backend/app/evals/routing.toml`. Then `verified` becomes true.
2. `make eval-agent` runs on the Mac. No real model has tried the agent yet.
3. The person sets a pass mark for the tool choice, and it goes into `backend/app/evals/marks.py`.

Later, if it still matters: compare with a second model, which also judges whether claims are supported. It needs more free disk.
