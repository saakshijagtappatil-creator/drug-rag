# Status

Phase 2 is in progress (2026-12-28).

Done: search, answers with citations (`make ask`), 80 draft golden questions, and the scoring command.

Next, in this order:

1. A person checks the questions in `backend/app/evals/golden.toml`. Then `verified` becomes `true`.
2. Run `make eval` on the Mac. It needs both models in Ollama.
3. The person sets the pass marks from the baseline report.
4. Add the small search test to CI, with saved vectors and the search pass mark.
