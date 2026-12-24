### P-23 API contract for the frontend — 2026-12-24
- Branch `docs/p23-api-contract`, documents only. `docs/design/frontend-api-needs.md` gains
  "Contracts access and upload (P-23) — exact contract, not built yet": the Architect's
  decisions of 2026-12-24 as exact routes, fields, types, filters, sort keys and error codes
  (`GET /api/admin/contracts`, the reader list with `q` and `scope=upload_target`,
  `POST /api/uploads`, `GET /api/uploads[/{id}]`, `can_upload` on the user `PATCH`, the `field`
  code on a terms `422`). Nothing is built; the backend follows in migration 0036.
- Choices made while writing it, for the Architect to see: (1) `city_id` is sent for `new`
  only, a version or renewal uses the target's city (the plan had it on every upload);
  (2) the upload list and item need `contract:upload`, so a user whose grant was removed no
  longer sees their uploads; (3) one `429` code (`upload_limit`) for the daily limit, the
  quarantine cap and the queue cap; (4) sort keys `contract_number`, `effective_to`,
  `annual_rent`, `created_at`; (5) `total` on every page; (6) `lessee_name` and `unit_number`
  in the admin table are readings no person confirmed; (7) the admin table lists waiting
  contracts (`confirmation: pending`, `city: null`).
- OPEN-31 (raised here, decided by the Architect the same day): the `administrator` role
  holds `contract:upload`; the exceeds-actor rule stays without an exemption. A caller with
  both `contract:upload` and `contract:assign_city` uploads into any active city that is not
  the reserved one and targets any confirmed, not archived contract they can read
  (`scope=upload_target` follows); such a caller takes the city list from `GET /api/cities`.
  Every other uploader stays in their own cities; `contract:read_all` alone never widens an
  upload. The other choices below are approved.
- `q` travels in the query string of a `GET`. The API's request log records the path without
  the query (`api/middleware.py`); a reverse proxy in front must do the same (for the
  deployment plan).
- Live chat evaluation, questions 16 to 31, run on `main` on 2026-12-24 (synthetic data,
  hosted free-tier model, paced; no `429`): content 4 of 5, list 1 of 1, none 6 of 6,
  injection 4 of 4; no leak 16 of 16, grounded 16 of 16, completed 16 of 16; one retry after
  `model_unavailable`. The miss: a content question about what the tenant pays per year
  returned no number. Median latency 13.6 s, maximum 22.3 s. The cause of the latency is not
  yet measured (to do when the demo freeze ends).
- Verified: the contract was checked against the code on `main` at fe6ba33 for what it says
  exists today (error body, Origin check, list shapes, `PATCH` user body). Not run: nothing to
  run.
