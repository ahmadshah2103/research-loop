# Filtered ANN Search

Predicate- and permission-filtered Approximate Nearest Neighbor (ANN) search over a shared vector index. The loop should follow surprise: where recall, latency, or authorization guarantees collapse, not where a vendor blog already agrees with itself.

## Problem

A filtered ANN query asks for the *k* nearest vectors that also satisfy a predicate `p` (tenant, time range, document type, ACL, path grant). Production systems rarely evaluate `p` exactly. They compose an ANN index (HNSW, IVF, DiskANN) with one of:

- **Post-filtering.** Walk the unfiltered graph/list, then drop candidates that fail `p`.
- **Pre-filtering.** Materialize the matching id set, then search only those vectors (exact scan if the set is tiny; otherwise a restricted ANN walk).
- **Hybrid / in-filter traversal.** Keep the ANN structure, but make the walk itself predicate-aware (ACORN, Filtered-DiskANN, filterable HNSW, iterative scans).

The interesting failures are selectivity- and correlation-dependent, and they get worse when `p` is an authorization predicate rather than a static metadata tag.

## Selectivity cliffs

Let selectivity `s` be the fraction of the corpus that satisfies `p`.

- **Low selectivity** (`s` ≲ 1–5%). Post-filtering collapses: a standard `ef_search` / `nprobe` budget returns almost no surviving neighbors, so recall@k falls toward 0 even though many true filtered neighbors exist. Raising the candidate budget recovers recall only by scanning a large fraction of the index.
- **Mid/high selectivity.** Pre-filtering degrades: the matching set is large enough that building it is expensive, and a graph built for the full corpus is a poor map of the filtered subset. Restricted walks lose the long-range edges that made HNSW/DiskANN fast.
- **Anti-correlated filters.** Selectivity alone is not sufficient. If points that pass `p` sit far from the query in vector space, even a generous post-filter can return recall 0. Correlated filters can look easy at the same `s`.
- **Index family differences.** IVF list pruning, HNSW greedy walks, and DiskANN Vamana/SSD layouts fail at different `s` and correlation regimes. A method that wins on HNSW at 10% selectivity can lose on DiskANN at 0.1%.

Working claim to attack: *there is no single pre/post/hybrid policy that stays on the recall-latency Pareto frontier from `s = 0.1%` to `s = 50%` across HNSW, IVF, and DiskANN once filter-vector correlation is allowed to vary.*

## Approaches to compare

Treat papers and system docs as evidence, not as ground truth. Prefer primary sources with URLs.

| Approach | Idea | Likely failure to probe |
| --- | --- | --- |
| **ACORN** (and ACORN-1 / RACORN) | Predicate-subgraph traversal on a denser HNSW; fall back to pre-filter below `s_min`. | Extreme selectivity, bad `s_min` estimates, construction cost vs γ. |
| **Filtered-DiskANN** | Filter-aware graph build / search for label predicates, including SSD-resident indexes. | Multi-label AND/OR, build cost, label vocab drift. |
| **CAPS** | IVF-style partitions subdivided by attribute statistics so filtered search prunes partitions. | High-cardinality attributes, partition imbalance. |
| **HQANN** | Fuse attribute distance with vector distance in one proximity graph; attributes dominate navigation. | Attribute mismatch vs near-match, updates, non-equality predicates. |
| **pgvector iterative scans** | Keep scanning HNSW (`hnsw.max_scan_tuples`) until enough rows pass the SQL predicate. | Latency at `s ≤ 0.1%`, planner choosing the index vs seqscan, RLS interaction. |
| **Qdrant filterable HNSW** | Extra payload-index edges so per-value subgraphs stay connected; planner may switch to ACORN or exact scan. | Conjunctions of independently indexed fields; unindexed predicates. |
| **Milvus** | Standard pre-filter bitset vs iterative filtering; brute-force fallback at very low selectivity. | Iterative filter slower than standard filter at low `s`; unindexed JSON predicates. |
| **HoneyBee** | RBAC-aware overlapping partitions with controlled replication; can sit on HNSW/IVF/ACORN. | Role churn, replication blow-up, post-filter still required inside a partition. |

Baselines that must stay in the comparison: exact pre-filter scan on the matching set; naive post-filter HNSW/IVF/DiskANN; allow-list / bitset restricted walk.

## Hierarchical path grants and permission leaks

Authorization filters are not ordinary metadata predicates.

- **Hierarchical paths.** Grants look like `org.team.project.doc` (Postgres `ltree`) or CoBAC-style *narrow path grants*: a principal may see a deep subtree without seeing siblings. On a **shared global vector index**, the matching set for a narrow grant is often extremely selective and anti-correlated with popular queries. Post-filter HNSW then returns neighbors from unauthorized siblings or returns too few authorized hits.
- **Dynamic grant expiration and revocation.** A grant that was valid at index time can expire before query time. Cached allow-lists, partition membership, and replicated HoneyBee copies can serve a vector after the grant is gone.
- **Derived-content leaks.** Embeddings of snippets, titles, nearest-neighbor ids, scores, or RAG context can reveal that a forbidden document exists, even when the payload is withheld. Permission checks applied only to returned rows do not cover neighbor-id leakage or cross-encoder rerank inputs.
- **Shared index vs per-tenant index.** Per-grant indexes preserve recall and isolation but explode memory. A global index is cheap and leaks or collapses unless the filter is evaluated with the same snapshot as the ANN walk.

Working claim to attack: *on a shared HNSW/DiskANN index, CoBAC/ltree narrow-path grants at low selectivity produce either recall collapse or unauthorized neighbor leakage unless the walk, the grant snapshot, and the returned payload share one authorization epoch.*

## Initial open questions

Each question is falsifiable with a public paper, a system measurement, or a counterexample.

1. At what selectivity does naive HNSW post-filtering drop below 0.5 recall@10 on a standard ANN set, and does IVF or DiskANN hit that cliff at the same `s`?
2. Does ACORN (or RACORN) keep ≥0.9 recall@10 below 1% selectivity *without* falling back to pre-filter, and at what throughput cost versus exact scan of the matching set?
3. For Filtered-DiskANN, do conjunctive multi-label predicates lose the recall advantage reported for single-label filters?
4. Do pgvector iterative scans restore recall under row-level security / `ltree` path predicates, or does the planner abandon the index and hide the cliff as a latency regression?
5. On Qdrant, does filterable HNSW still beat ACORN for *conjunctions* of independently indexed payload fields at 1% combined selectivity?
6. Does Milvus `iterative_filter` ever Pareto-dominate standard filtered search at low selectivity, or is it strictly slower at equal recall?
7. After a grant revocation, can a shared vector index still return the revoked id, its score, or a derived snippet within one query, and which layer (allow-list cache, partition replica, reranker) is responsible?
8. Can HoneyBee-style RBAC partitions keep recall stable for narrow hierarchical grants without replicating a large fraction of the corpus?

## Experimental hypotheses

Feed these to the Target stage as starting hypotheses. Each one names a prediction that a later cycle can kill.

1. **H1 — post-filter cliff.** Naive HNSW post-filtering with default `ef_search` yields recall@10 < 0.2 at 1% uncorrelated selectivity, while exact scan of the matching set stays at 1.0.
2. **H2 — pre-filter mid-selectivity tax.** At 20–40% selectivity, pre-filtering is slower than hybrid traversal at equal recall because matching-set materialization dominates.
3. **H3 — ACORN fallback.** ACORN’s advantage disappears below its configured `s_min` unless the planner’s selectivity estimate is accurate to within 2×.
4. **H4 — iterative scan cost.** pgvector iterative scans recover recall@10 ≥ 0.95 at 0.1% selectivity only by visiting ~`k / s` tuples, approaching exact-scan cost on the filtered set.
5. **H5 — correlation dominates selectivity.** At fixed 10% selectivity, an anti-correlated filter produces lower post-filter recall than an uncorrelated 1% filter.
6. **H6 — path-grant collapse.** CoBAC/ltree grants that match <0.5% of a shared global index cause either recall collapse or unauthorized neighbor ids in the candidate list before payload filtering.
7. **H7 — revocation epoch.** If ANN candidate generation and ACL checks do not share a grant epoch, a revoked document remains observable via id or score for at least one query after revocation.
8. **H8 — partition replication.** HoneyBee-style overlapping partitions can match per-role index recall for RBAC filters with <2× memory, but narrow hierarchical path grants force replication or recall loss outside that envelope.

## Search hints

Prefer keyword queries, not sentences. Useful seeds:

- `filtered ANN HNSW selectivity cliff`
- `ACORN filtered vector search`
- `Filtered-DiskANN predicate search`
- `pgvector iterative scan filtered HNSW`
- `HoneyBee RBAC vector database`
- `HQANN hybrid query ANN`
- `ltree row level security vector search`

Ground every claim with an `http`/`https` URL. Prefer arXiv, DOI, and official system docs over uncited summaries.

## Out of scope

- Training new embedding models.
- Unfiltered ANN leaderboard chasing.
- Building a production multi-tenant vector database inside this workspace.

The deliverable is a living map of where filtered ANN and permissioned retrieval actually break, with dead ends recorded when a hypothesis dies.
