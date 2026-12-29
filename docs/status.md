# Status

Phase 2 is in progress (2026-12-28).

Done: search, answers with citations (`make ask`), 80 approved golden questions, and the scoring command.

Next, in this order:

1. Run `make search-sample` on the Mac, then add its file and the test that reads it, so CI checks the search.

Later, if they still matter:

- Link brand names to ingredients. Search missed "eliquis", because the loaded label says apixaban.
- Compare with a second model, which also judges whether claims are supported. It needs more free disk.
