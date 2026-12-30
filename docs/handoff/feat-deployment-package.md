# feat/deployment-package

Session note, 2026-12-30. Order: Architect's message of 2026-12-30, item 3. Branched from
`feat/chat-archive`, because migration numbers have no gaps (0038 is there). **No PR yet**, as
ordered. Nothing was created in Oracle, no account was opened, no new image was pulled.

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
| Local test, from nothing to nothing | `deploy/test/all.sh` (6 minutes) |

VPN or allow-list, the host name and the certificate are settings.

## Needs a decision or a review

1. **Migration 0039 (Architect, security).** F-149. The plan's "count query with the maintenance
   role" was not possible: that login reads no table. One function returns four numbers.
2. **The real virus scan (lead).** `compose.prod.yaml` requires it and no setting turns it off.
   The local test ran with a stand-in that speaks clamd's protocol. The image
   `clamav/clamav:1.5.5_base@sha256:ee425afd8686954aa1cb6588d92d38ede7b26323e8a1c16b4a9fa1d05032463a`
   has not been pulled; F-140 stays open.
3. **Memory (lead).** The limits add up to 15.7 GB with the scanner: 16 GB is not enough. 24 GB
   is about 9 USD a month more (plan 3.2).
4. **Where the restore test runs (lead).** It needs the private backup key in memory. On the VM
   this means the VM can read the backups while it runs.
5. **How images get to the registry (Architect).** `build-images.sh` builds and pins; the
   release job in GitHub and its sign-in to Oracle's registry are not built (plan 9.1, [U]).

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
