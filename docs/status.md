# Status

Phase 2 is in progress (2026-12-28).

Done: search, answers with citations (`make ask`), 80 approved golden questions, and the scoring command.

Next, in this order:

1. Run `make eval NAME=prompt-2` on the Mac, to see whether version 2 of the instructions beats the [baseline](evals/baseline.md).
2. The person sets the pass marks from those two reports.
3. Add the small search test to CI, with saved vectors and the search pass mark.

Later, if they still matter:

- Link brand names to ingredients. Search missed "eliquis", because the loaded label says apixaban.
- Compare with a second model, which also judges whether claims are supported. It needs more free disk.
