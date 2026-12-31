# Status

Phase 4, login and roles, is merged (2026-12-31). Every score reached its pass mark. [Simpler answers for visitors](visitor-answers.md) are built. Before the merge, `make eval-agent` has to run on the Mac, and a person has to check the questions in `backend/app/evals/kinds.toml`. Phase 5, the answer cache, comes next.

Later, if they still matter:

- Compare with a second model, which also judges whether claims are supported. It needs more free disk.
- Find out why one answer took 123 seconds in the last scoring. The slowest took 24 before.
