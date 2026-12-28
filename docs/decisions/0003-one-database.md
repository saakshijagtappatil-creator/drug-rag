# 3. One database: Postgres with pgvector

Date: 2026-12-28

## Options

- Qdrant for search and Postgres for everything else, as first planned
- Postgres with the pgvector extension for both

## Choice

Postgres with pgvector. Postgres also does the keyword half of hybrid search with its full-text index.

## Why

- A label, its vectors and its access level change together, in one transaction. With two databases, a failed step can leave them out of step.
- The role filter in phase 4 is part of the same query as the search.
- One service less to run, back up and explain. The planned size, tens of thousands of chunks, is small for pgvector.

## Consequences

- Phase 2 has to combine the two result lists itself. Qdrant has this built in.
- Postgres keyword ranking is simpler than BM25. The reranker and the evals in phase 2 will show if that matters.
- A filter can leave a vector search with too few results. Turn on pgvector's iterative scans when filtering.
- The full load in phase 7 may have millions of chunks. Measure memory and speed on a sample first. `halfvec` halves the vector size if needed.
- Postgres moved to a new Docker volume, `pgvector-data`. The old volumes held no data and can be deleted.
