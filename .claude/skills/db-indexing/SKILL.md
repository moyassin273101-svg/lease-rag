---
name: db-indexing
description: PostgreSQL and pgvector indexing rules for Lease-RAG. Read before designing tables, writing migrations that add indexes, tuning queries, or changing vector or Arabic text search.
---

# Database indexing

Proposed index table and rationale: `docs/security/database-security.md` §10.

## Always index

- **Every foreign key column.** PostgreSQL does not do this automatically. Without it, joins and
  cascade deletes scan the child table.
- **Every column used in an RLS policy predicate.** The policy runs for every row access.
  The most important indexes (ADR-0008): `city_id` on `contracts` and every contract-derived
  child table; `user_cities (user_id, city_id)` plus `(city_id)`, with the PK on `users.id`;
  `user_roles (user_id, role_id)` and `role_permissions (role_id, permission_id)` for the
  `contract:read_all` lookup.
- **Composite foreign keys** `(contract_id, city_id)` on child tables, plus
  `UNIQUE (id, city_id)` on `contracts` as their target. An existing index leading with
  `contract_id` may serve the FK; confirm with `EXPLAIN`.
- **The renewal self-reference** `contracts.renews_contract_id` (ADR-0006), and the sync lookup
  keys: source item id (`UNIQUE`) and content SHA-256 (ADR-0007).
- **Every business key** with a `UNIQUE` constraint (`contract_number`, `permissions.code`,
  `roles.name`, user login identifier).
- **Junction tables** in both directions: composite primary key plus an index on the second column.

## Choosing the index type

| Need | Type |
|---|---|
| Equality, range, sort | B-tree |
| Composite filter | B-tree, equality columns first, then range / sort column |
| Subset of rows (live rows, failed runs, contracts in the reserved `UNASSIGNED` city, open ingestion jobs by `contract_id`) | Partial index with `WHERE` |
| Vector similarity | HNSW with the operator class of the model's metric (`vector_cosine_ops`, `vector_l2_ops`, `vector_ip_ops`) |
| Arabic keyword search | GIN on `tsvector` (`arabic` configuration) and/or `pg_trgm` — evaluate on real contract text first |
| Large append-only time series (audit) | B-tree on time; consider BRIN when it grows |

## pgvector specifics

- The query operator must match the index operator class, or the index is not used.
- HNSW on `vector` supports up to 2,000 dimensions. Larger models need `halfvec` or reduced dimensions.
- ANN indexes filter after the scan. With RLS, a user with few contracts may get fewer than `k`
  rows. Use iterative scans (check the installed pgvector version) or exact search for small
  authorized sets. **Never remove the access filter to improve recall.**
- With ~1,000 contracts, measure exact search before assuming an ANN index is needed.
- Vector indexes hold contract-derived data. Treat them as confidential.

## Process

1. Start from a real query, not a guess.
2. Run `EXPLAIN (ANALYZE, BUFFERS)` **as `lease_app` with user context set**. RLS changes the plan;
   a superuser plan is misleading.
3. Add the index in a migration. On populated tables use `CREATE INDEX CONCURRENTLY` in a
   non-transactional migration, and check for an `INVALID` index afterwards.
4. Record the query the index serves in the migration comment.
5. Re-check after data volume changes.

## Avoid

- Speculative indexes. Each one slows writes and enlarges backups.
- Duplicate or prefix-redundant indexes (`(a)` when `(a, b)` exists).
- Indexing low-cardinality columns alone (status, boolean). Use a partial index instead.
- Functions on indexed columns in `WHERE` without a matching expression index.
- Indexes that put personal data in a second place without need.

## Review checklist

- [ ] All foreign keys indexed.
- [ ] RLS predicate columns indexed.
- [ ] Unique constraints on business keys.
- [ ] Vector operator class matches the query operator.
- [ ] Plan verified as `lease_app`.
- [ ] No redundant index added.
