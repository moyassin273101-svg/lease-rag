### P-23, part 1: the admin contracts table and the right to upload (migration 0036) — 2026-12-27
- Branch `feat/p23-admin-contracts` from `main` after #81. Contract:
  `docs/design/frontend-api-needs.md`, "Contracts access and upload (P-23)"; what was built
  and the choices made are listed there under "As built", and in
  `docs/design/p22-p24-plan.md`, "As built, part 1".
- Migration `0036_contract_details_upload_right.sql`, additive: permissions
  `contract:read_details` and `contract:upload`; role `contract_uploader` (only
  `contract:upload`); the `administrator` role holds both (OPEN-31); functions
  `authz.fold_search`, `authz.contract_confirmers`, `authz.list_uploaders`, and
  `authz.update_user` with a fourth argument (the one of 0024 stays). The FORCE lift on
  `app.permissions`, `app.roles` and `app.role_permissions` for the seed rows is the pattern
  of 0013 and 0033. No table, no policy, no index, no table grant.
- API: `GET /api/admin/contracts` (`contract:read_details`); `q` and `scope=upload_target`
  on `GET /api/contracts`; `can_upload` on `PATCH /api/admin/users/{id}` and in
  `GET /api/admin/users`; `field` in every item of `error.details` of a `422` of
  `PUT /api/admin/contracts/{id}/terms` and `POST /api/admin/pending/{id}/confirm`.
  `exceeds_actor` of an `authz` function is now a `403` (it was a `404`; no route reached
  it before).
- Tests: `tests/db/test_contract_table.py` (61 cases): cross-city (the table, the text, the
  target list, the confirmers), cross-user (`can_upload` by an actor without
  `contract:upload`, without `user:manage`, on the own account), unknown user and service
  principal with the same `404` body, `contract:read_all` without the right to upload and
  with it but without a city, mass assignment on the user `PATCH`, the allow-lists of both
  views, every order paged through once, cursors bound to order and filters, forged
  cursors, the folded text with `%` and `_`, the field codes. The security snapshot gained
  the four functions and nothing else.
- Documents in the same pull request, as separate commits (PR policy of 2026-12-27): the PR
  policy in `.claude/skills/git-workflow/SKILL.md`; `auto_incremental_review: false` in
  `.coderabbit.yaml`; the Architect's answers to questions 8 to 12, the accepted
  dependencies and the wording of the deletion check in `docs/design/deployment-plan.md`
  (sections 15, 16 and 17 step 14); the decision on the total size of `app.page_images` in
  OPEN-30; the default pause of the live agentic evaluation is 25 s.
- Verified: see the pull request text for the numbers of the test run. Run on the separate,
  marked test database with synthetic data; not on the development database.
- Open:
  - The upload itself (part 2, migration 0037): quarantine, limits, the status list,
    duplicates, renewal and version targets, the reason code for a page picture that is too
    large, the free-disk threshold, and the ClamAV design (a go-live blocker).
  - The frontend screens for the table, the target picker and `can_upload` are not built.
  - Development stack (step D of 2026-12-27): migrations 0034 and 0035 are applied and the
    services run on ports 55499 and 8011. The page-image backfill and the check of one page
    picture are **not done**: the only account with `contract:reprocess` there has a
    temporary password that must be changed first, and it was not reset.
  - `0036` is not applied to the development database yet.
