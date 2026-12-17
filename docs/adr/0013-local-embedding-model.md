# 0013 — Local embedding model

| | |
|---|---|
| Status | Accepted |
| Date | 2026-12-17 |
| Deciders | Project lead (local open-source embeddings approved 2026-12-17); Architect (selection rule, P-16) |
| Related | OPEN-7, F-96, F-108, [ADR-0003](0003-hosted-models-with-conditions.md), [ADR-0010](0010-right-sized-scalability.md), [ADR-0011](0011-v1-technology-stack-and-repository-layout.md), [phase6-plan.md](../design/phase6-plan.md) |

## Context

Keyword search finds a passage only through its words. P-16 adds semantic search with a model
that runs on our own machine: no contract text leaves it, so OPEN-7 (hosted processing) is not
touched. The prompt set the selection rule: the best **hybrid** recall among the candidates whose
query embedding has p95 ≤ 150 ms on CPU and that can re-embed 50,000 chunks in ≤ 2 h on the
development machine (≥ 7 chunks/s).

Spike (`spikes/embeddings/`, synthetic data only): 12 synthetic contracts (one in three scanned
and read by OCR), 117 current chunks, 68 questions — the 48 of the existing evaluation and 20
new paraphrase questions that name the contract by its lessee only and avoid the clause's own
words (F-96). A question counts at k when one of the first k results is the expected contract
and page. Hybrid = Reciprocal Rank Fusion (k = 60) of the keyword ranking of `POST /search` and
the vector ranking; the weights are (keyword, vector). Each chunk is embedded with the values
that identify its contract (number, parties, unit) before its text, as the loader writes it.
CPU: the development laptop, 16 logical cores, PyTorch 2.16 (CPU build), sentence-transformers
6.3; throughput with batch 32; query latency one query at a time, 400 queries.

| Model (pinned revision) | License | Dims | Throughput | 50k chunks | Query p50 / p95 (4 threads) |
|---|---|---|---|---|---|
| `BAAI/bge-m3` (`5617a9f6…`) | MIT | 1024 | 6.2 chunks/s | 2.24 h | 268 / 449 ms (default threads) |
| `intfloat/multilingual-e5-base` (`d1287505…`) | MIT | 768 | 19.4 chunks/s | 0.72 h | 66 / 85 ms |
| `intfloat/multilingual-e5-small` (`614241f6…`) | MIT | 384 | 52.3 chunks/s | 0.27 h | 23 / 31 ms |

Recall@1 / @3 / @5 / @10:

| Group (n) | Keyword | bge-m3 hybrid 1:1 | e5-base hybrid 1:0.7 | e5-small vector | **e5-small hybrid 1:0.7** |
|---|---|---|---|---|---|
| all (68) | 0.56 / 0.99 / 0.99 / 1.00 | 0.72 / 0.93 / 0.97 / 0.99 | 0.90 / 0.99 / 1.00 / 1.00 | 0.76 / 0.94 / 0.97 / 1.00 | **0.96 / 1.00 / 1.00 / 1.00** |
| lookup (24) | 0.88 / 1.00 / 1.00 / 1.00 | 0.54 / 0.79 / 0.92 / 0.96 | 0.92 / 0.96 / 1.00 / 1.00 | 0.58 / 0.88 / 0.96 / 1.00 | **1.00 / 1.00 / 1.00 / 1.00** |
| clause (24) | 0.46 / 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 / 1.00 | 0.88 / 0.96 / 0.96 / 1.00 | **1.00 / 1.00 / 1.00 / 1.00** |
| paraphrase (20) | 0.30 / 0.95 / 0.95 / 1.00 | 0.60 / 1.00 / 1.00 / 1.00 | 0.75 / 1.00 / 1.00 / 1.00 | 0.85 / 1.00 / 1.00 / 1.00 | **0.85 / 1.00 / 1.00 / 1.00** |
| scanned (21) | 0.57 / 1.00 / 1.00 / 1.00 | 0.76 / 0.86 / 1.00 / 1.00 | 0.95 / 0.95 / 1.00 / 1.00 | 0.57 / 0.86 / 0.90 / 1.00 | **1.00 / 1.00 / 1.00 / 1.00** |

With the default thread count the query p95 had long tails (e5-base 162–204 ms, e5-small
174 ms) while the median was low; a fixed count of 4 threads removed them.

## Decision

1. **Model: `intfloat/multilingual-e5-small`**, revision
   `614241f622f53c4eeff9890bdc4f31cfecc418b3`, 384 dimensions, cosine distance on normalized
   vectors, prefixes `query: ` and `passage: `. It has the best hybrid recall of the three and
   meets both limits with a wide margin. bge-m3 misses both limits. e5-base meets them but
   ranks lower in hybrid on this set.
2. **Hybrid weights:** keyword 1.0, vector 0.7, RRF k = 60 (settings). With equal weights hybrid
   fell below keyword-only on lookups at @3 for e5-base; at 1:0.7 hybrid is at least keyword-only
   in every group and every k for e5-small.
3. **The embedder runs with 4 threads** (`LEASE_EMBEDDER_THREADS`).
4. **Integrity:** the image fetches only the files listed in `embedder/model.lock`, at that
   revision, and fails the build on any SHA-256 mismatch. Nothing of the model is committed.
5. **No hosted embedding** (OPEN-7 unchanged).

## Consequences

- The column is `vector(384)` (migration 0025). Another model means a new column or table, a
  migration and a full re-embed (≈ 16 min for 50,000 chunks with this model).
- The evidence is weak in one way: synthetic contracts share one template, and real wording
  can only be judged after OPEN-7. e5-base is the measured fallback if real text needs a larger
  model; its limits are met too.
- The embedder image carries PyTorch (CPU) and the model (≈ 0.47 GB of weights); it is the only
  image with them ([ADR-0011](0011-v1-technology-stack-and-repository-layout.md) addendum).
