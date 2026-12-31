# feat/deployment-package

Session note, 2026-12-30. Order: Architect's message of 2026-12-30, item 3. Branched from
`feat/chat-archive`, because migration numbers have no gaps (0038 is there). The PR was opened on
2026-12-31, after #94 was merged, by the Architect's order. Nothing was created in Oracle, no account was opened, no new image was pulled.

## What is built

| Part | Files |
|---|---|
| Production compose file | `compose.prod.yaml`, `deploy/settings.env.example`, `deploy/secrets.list` |
| Proxy and model gateway (one nginx image) | `deploy/proxy/` |
| Database with TLS only | `deploy/db/`, `deploy/bin/db-cert.sh` |
| Secrets from the vault into memory | `deploy/bin/fetch-secrets.sh`, `deploy/with-secrets.sh`, `rotate.sh` |
| Start, release, rollback | `deploy/bin/start.sh`, `release.sh`, `check-config.sh`, `build-images.sh` |
| Backup, restore, restore test | `deploy/bin/backup.sh`, `restore.sh`, `restore-test.sh`, `compare.sh` |
| Monitoring and 12 alarms | `deploy/monitoring/`, migration `0039`, `infrastructure/counts.py` |
| Host: setup, firewall, checks, systemd | `deploy/bin/host-setup.sh`, `firewall.sh`, `verify.sh`, `deploy/systemd/` |
| Runbook | `docs/deployment/runbook.md` |
| Local test, from nothing to nothing | `deploy/test/all.sh` (8 minutes) |

VPN or allow-list, the host name and the certificate are settings.

## Decided by the Architect, 2026-12-31

1. Migration 0039 (F-149) is approved. F-148, F-150 and all differences below are accepted.
2. The machine has 24 GB. The limits of the containers add up to 15.7 GB with the scanner.
3. The restore test runs on the server. `restore.sh` and `restore-test.sh` refuse a private key
   that is not in memory and delete it at the end, also after a failure. Two named people keep the
   key offline; the runbook has the table the lead fills in, outside the repository.
4. No GitHub release job now. `build-images.sh --push` builds on the lead's workstation, pushes to
   Oracle's registry and compares the registry's digests with its own; `--check` does the
   comparison alone; `fetch-images.sh` fetches by digest on the server. Steps: runbook, "Images".
5. `docs/deployment/oracle-steps-ar.md`: one page in Arabic for the lead.

Corrected by the order of 2026-12-31 after #94: the Arabic page says that the account is opened only
on the Architect's word, and it, the plan and its step 14 list the four things needed in writing
before the first real contract.

Also on this branch, by the order of 2026-12-31 after #96: the direct writes of the chat archive are
recorded as an accepted exception (F-151, `database-security.md`, `.coderabbit.yaml`), and the review
rules say that a malformed ID in a body is `422`.

## Changed by the checks and the review of #97 (2026-12-31)

**Firewall:** `firewall.sh` replaces its rules in one step (`iptables-restore`); a change that fails
leaves the old rules in force. The rules are also applied before Docker starts, because Docker
starts the containers again before it reports that it is ready (a drop-in for `docker.service`).
**The drop-in has not run on a real machine.**

**Backup and restore:**

- `restore.sh` can be run again after it was cut off, with the same set; until it has finished,
  `start.sh`, `backup.sh`, `rotate.sh` and `release.sh` refuse.
- `restore.sh` checks that nothing is here, stops the services, checks again, and only then marks the
  restore as begun. Before, a run cut off between the mark and the stop could have made the next run
  replace data written in between.
- A store that cannot be read is an error and no longer an empty list. Before, such a backup would
  have been called complete.
- A file registered twice no longer makes a good restore fail (`dump.sh hashes`).
- `backup.sh` saves the chain before the list of saved files.
- The private key is claimed by one run at a time, and deleted also when that run stops at the lock.
- `restore-test.sh` checks for volumes of an earlier test before it registers its clean-up.
- The synthetic password of the restore test is no longer written to a file (CodeQL).

**Others:** `rotate.sh` can be run again after it was cut off, and starts again a service that the
failed attempt left stopped; "ready" means every expected service, not every one that is listed; the
local test has a project of its own (`lease-rag-prodtest`), so its clean-up cannot reach the real one; `release.sh` keeps the last release that
passed its checks as the one to go back to; the application starts by
itself when the vault answers late at boot; the two absence alarms wait their minutes and stay on;
the monitoring reads its settings from a fixed directory, and its parts run together so that one
that hangs does not cost the others; `verify.sh` no longer passes a check whose evidence could not
be read; `compose.sh` for a person. New test: `deploy/test/again.sh`.

Migration 0039, the gateway and the proxy did not change.

`deploy/test/all.sh` passed again on these changes, with the same two expected failures. How the
units behave at boot is still untested; the runbook, section 3, has the test for the real machine.

## Still open

**The real virus scan (lead).** `compose.prod.yaml` requires it and no setting turns it off. The
local test runs with a stand-in that speaks clamd's protocol. The scanner's image has not been
pulled; F-140 stays open, until the lead's separate word.

## Differences from the plan

- Secrets are mounted files, not environment values (F-148).
- The proxy has no outside name server (F-150).
- `rotate.sh` reads the new value from the vault first and then changes the role, in one run.
- The destructive-migration stop is in `start.sh` too, so a release file put in place by hand
  cannot bring one in.
- Two alarms more than the plan's list: page pictures over 15 GB (its text asks for it), and
  the ingestion numbers missing for 10 minutes.
- Every script evaluates against the image's own migration list, not the directory's.
- The application's network has a fixed range outside those Docker takes by itself
  (10.213.77.0/24); it collided here at first.

## Checks, 2026-12-31

- `deploy/test/all.sh`, with images built by the new `build-images.sh`: all passed, 49 checks of
  `verify.sh`, the same two expected failures as below.
- Repeated the same day on the code merged with `main` after #96, with images built from it: all
  passed. An attempt before it stopped at the start, because Docker on the development machine had no
  free network range left (many old projects and a second test at the same time); not a fault of the
  package. Full suite on the same code: 2,459 passed, 1 skipped.
- Repeated on the code merged with `main` after #94, with the frontend built again, and once more
  after the fixes below: all passed, 49 checks, the same two expected failures.
- The first CI run of the PR found four things the local checks do not look for. Each is changed in
  the code, none is suppressed: the restore test's random password was written to a file in the
  container's memory (now it is only in the script's memory); the stand-in host image had no
  non-root user (the test now asks for root by name); `monitor.py` took the project name from the
  environment (now a constant); the test client did not name TLS 1.2 as the lowest version.
- New in it: the private key is gone after a passed and after a failed restore test, a key on a
  disk is refused and left alone, `fetch-images.sh` finds the images by digest.
- `build-images.sh --check`: a right digest is accepted, a wrong one reported (against a public
  registry). `--push` refuses a changed working copy. **A push to Oracle's registry is not tested.**
- **A fault of the test script, fixed:** with `pipefail`, a failed step was printed nowhere and did
  not count. The pass of 2026-12-30 was therefore weaker evidence than it said; the run of today
  counts every step. The firewall test also ended with an error after its checks had passed.
- **A mistake:** the first run of today pulled the scanner's image (never started), against the
  order. It was removed, and `fetch-images.sh` skips it while the test override is set.

## Checks (development machine, 2026-12-30)

- `deploy/test/all.sh`: all passed. 49 checks of `verify.sh`; its two failures are the stand-in
  scanner and the swap of Docker Desktop.
- By hand, outside that script: release, rollback, an unknown image (nothing changed), a
  destructive migration (stopped; passes with an approval), a damaged PDF (found by
  `compare.sh`), a set without manifest or without its full copy (refused), a missing secret (the
  old ones stay), a secrets directory on a disk (refused), DNS capture for eight containers.
- In Chromium: sign-in, contract list, all screens and a page picture work under the
  Content-Security-Policy; an inline script and a `data:` picture are blocked; no request goes
  to another host.
- Each of the 12 alarm rules is made to fire in `tests/unit/test_deployment_package.py`; four of
  them also on the running stack.
- Full suite in a Linux container with Tesseract and PostgreSQL 17: 2,452 passed, 1 skipped (the
  live eval). ruff, format, mypy, shellcheck and check_docs clean.

**Not tested:** `host-setup.sh` and the systemd units on Ubuntu 24.04; the real `oci` tool (the
stand-in accepts only the calls the scripts make; the shape of its answers and of the metric
data is from the documentation or assumed); the alarm commands; the policies; the real scan;
the memory limits under load; a chat answer from a real model through the gateway (only the
TLS connection to the model host was made; no provider request was sent).
