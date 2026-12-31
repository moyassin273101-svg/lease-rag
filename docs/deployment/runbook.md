# Runbook: installing and running Lease-RAG on the VM

| | |
|---|---|
| Status | **Tested on a development machine only**, with synthetic data, a self-signed certificate, directories in place of Oracle's vault and bucket, and a stand-in for the virus scanner. Nothing exists in Oracle. A control counts only after its check has passed on the real machine (rule 14) |
| Design | [deployment-plan.md](../design/deployment-plan.md) |
| For | the project lead, with the implementation agent at hand |

The console steps (account, network, machine, vault, bucket) are steps 1 to 9 of
[section 17 of the plan](../design/deployment-plan.md#17-install-runbook-for-the-project-lead).
This document has the commands on the machine: steps 9.5, 10, 11, 12 and 13, and daily work.
All commands run as root, in `/opt/lease-rag`. Type no password or key into a chat.

## Before you start: decisions that are settings

Three answers are still open. They change values in one file and no code:

| Open | Setting in `/etc/lease-rag/settings.env` |
|---|---|
| VPN or allow-list | `LEASE_ACCESS_OPTION`, `LEASE_ALLOWED_SOURCES`, `LEASE_BIND_ADDRESS` |
| Host name | `LEASE_HOST_NAME`, `LEASE_ORIGIN` |
| Certificate | the file `LEASE_TLS_CERT_FILE`, and its key as the secret `LEASE_TLS_KEY` |

With a VPN the office's internal range goes into `LEASE_ALLOWED_SOURCES`; with an allow-list
only the office's public address as `x.x.x.x/32`. The start script refuses anything wider
than the option allows. The option "VPN server of our own" has no steps here.

**Memory:** the machine has 24 GB (decided 2026-12-31). The limits of all containers together are
15.7 GB, of which 3 GB are the virus scanner.

The steps in Oracle's console are also written on one page in Arabic for the project lead:
[oracle-steps-ar.md](oracle-steps-ar.md).

## 1. Prepare the machine (plan, step 10)

1. Copy the files of the release to `/opt/lease-rag`: `compose.prod.yaml`, `deploy/`, `docker/`.
2. `deploy/bin/host-setup.sh`. It installs Docker, `age`, Oracle's command-line tool and
   the virus signatures' updater, changes the package sources to `https://`, turns swap off
   and automatic security updates on. **It has not been run on a real machine yet.**
3. Fill in `/etc/lease-rag/settings.env`. Copy `release.env` and `tls.crt` to `/etc/lease-rag/`.
4. Secrets: the vault holds one secret for every name in `deploy/secrets.list` (eight
   database passwords, two keys of our own, the model key, the certificate's key). Passwords:
   32 to 128 characters, no space, quote or backslash.
5. Check: `deploy/bin/fetch-secrets.sh --check` prints twelve lines "readable" and no value.
   **Stop if a line says MISSING.**

## Images: build, push, check (on the lead's workstation)

No GitHub job does this in the first phase (Architect, 2026-12-31). Commands in Git Bash, in a
clean copy of the release's commit. `<namespace>` is the tenancy's Object Storage namespace.

1. **Once, in the console** (Developer Services, Container Registry, compartment `lease-rag`):
   create four **private** repositories: `lease-rag-api`, `lease-rag-ingest`,
   `lease-rag-embedder`, `lease-rag-proxy`. A push to a repository that does not exist would
   fail, or land outside the compartment.
2. **A token for this release:** console, profile menu, User settings, Tokens and keys, Auth
   tokens, Generate token, description `lease-rag release`. It is shown once. Do not save it.
   A user can have two at most.
3. Sign in. The token is typed at the prompt, never on the command line:

   ```sh
   docker login ruh.ocir.io --username '<namespace>/<user name>'
   ```

   A user of an identity domain is `<namespace>/<domain>/<user name>`.
4. Build and push:

   ```sh
   (cd frontend && npm ci && npm run build)
   deploy/bin/build-images.sh ruh.ocir.io/<namespace>/lease-rag <version> release.env --push
   ```

   It refuses changes that are not committed. At the end it asks the registry for the digest
   of each image and prints four lines `same`. **Stop on a line `DIFFERENT`.**
5. Copy `release.env` to the machine. **On the machine**, sign in with the same token, kept in
   memory only, fetch the images, and check once more:

   ```sh
   export DOCKER_CONFIG=/run/lease-rag/docker; install -d -m 0700 "$DOCKER_CONFIG"
   docker login ruh.ocir.io --username '<namespace>/<user name>'
   deploy/bin/fetch-images.sh release.env
   docker logout ruh.ocir.io; rm -rf "$DOCKER_CONFIG"; unset DOCKER_CONFIG
   ```

   `fetch-images.sh` pulls by digest, so Docker itself refuses other content, and prints one
   line `present` for each of the six images.
6. **Remove the token:** `docker logout ruh.ocir.io` on the workstation, then delete the token in
   the console. Check: the list of auth tokens no longer shows it.

Read in Oracle's documentation on 2026-12-31: the server name, the form of the user name, the
token steps, the limit of two. Not tried against a real registry.

## 2. Start

1. `deploy/bin/firewall.sh`, then `deploy/bin/start.sh`. The first start takes a few minutes: it
   reads the secrets into memory, makes the database, runs the migrations and starts the
   services. It ends with `started`. After a reboot the machine does the same by itself.
2. The first administrator, with your own address and name:

   ```sh
   deploy/bin/tool.sh bootstrap administrator --email <address> --display-name "<name>"
   deploy/bin/tool.sh bootstrap set-password --email <address> --login-name <login name>
   ```

   The second command shows a temporary password once. Sign in and change it.
3. Check: the login page opens without a certificate warning; you can sign in.

## 3. Checks (plan, step 11)

`deploy/bin/verify.sh` runs about 45 checks and prints `pass`, `FAIL` or `by hand`. Every line
must be `pass`, or done by hand and written down. The ones by hand:

- **DNS.** In one session run `python3 deploy/test/dns_capture.py 25 probe-api probe-gateway`; in a
  second one, meanwhile, look up `probe-api.example.com` in `api` and `probe-gateway.example.com`
  in `model-gateway`. Only `probe-gateway` may be reported as having left the machine. Repeat
  for `db`, `worker`, `loader`, `embedder`, `mover` and `proxy`, with a new word each time.
- **Not public.** From a phone on mobile data the address does not answer.
- **Client address.** Enter a wrong password 5 times: that login name is locked, others are not.
- **Limits.** Upload several synthetic contracts and ask questions meanwhile;
  `deploy/bin/compose.sh ps` shows no restart.
- **Rollback.** Release and roll back once (section 6).
- **A boot without the vault.** Before the first real contract: put a wrong `LEASE_OCI_VAULT_ID` into
  `/etc/lease-rag/settings.env` and restart the machine. `systemctl status lease-rag` shows failed
  attempts, one after the other. Put the right value back and **give no other command**: the
  application must start by itself within a few minutes. The same restart shows that the firewall
  rules are there before Docker: `journalctl -b -u docker` has the line of `firewall.sh` first.

## 4. Backups (plan, step 12)

1. On **your own computer**: `age-keygen -o lease-rag-backup.key`. It prints the public key. Put
   that one line into `/etc/lease-rag/backup.pub` on the machine. Keep the key file offline
   with the two people named below. **Without it no backup can be read.** Never on the server's
   disk, never in the vault, never in the repository.

   | Who keeps the private key | Name | Where it is kept | Given on |
   |---|---|---|---|
   | First person | *(the lead fills this in, on paper or in the company's records)* | | |
   | Second person | *(the same)* | | |

   The repository is public: the names are written in the lead's own copy of this page, not here.
2. `deploy/bin/backup.sh`. It ends with `is complete`. Then `systemctl enable --now
   lease-rag-backup.timer`: every night at 01:30, Riyadh time.
3. A backup is a folder in the bucket: `db.dump.age`, `roles.sql.age`, `store-full.tar.age` or
   `store-increment.tar.age`, and `manifest.json.age`. **A folder without a manifest is not
   complete and cannot be restored.**

### Restore test: before any real contract, then every month

1. Download from the bucket the newest folder and every folder back to the newest one that
   holds `store-full.tar.age`. The machine itself cannot read the bucket; do it from your
   console session.
2. Put them on the server, for example in `/root/sets`. One of the two key holders brings the
   private key and puts it into memory: `install -m 0600 /dev/stdin /run/lease-rag/backup.key`,
   paste the key, Enter, Ctrl+D.
3. `deploy/bin/restore-test.sh /root/sets <newest folder> /run/lease-rag/backup.key`. It restores
   into a throwaway copy without any network, compares every count with the manifest, checks
   **every** PDF by its hash, starts the application on it, signs a synthetic person in, and
   removes the copy.
4. It must end with `RESTORE TEST PASSED`. The script deletes the key from the machine at the
   end, also when the test fails. Check: `ls /run/lease-rag/backup.key` finds nothing. Write down
   the date, the folder and the seconds it took. Delete `/root/sets`.

## 5. Alarms (plan, step 13)

1. `python3 deploy/monitoring/monitor.py run --dry-run` prints the numbers.
2. `systemctl enable --now lease-rag-monitor.timer`: every minute.
3. `python3 deploy/monitoring/monitor.py alarms` prints one command for each alarm and runs none.
   Read them, set `TOPIC_ID` to your topic, run them.
4. Make each alarm fire once. `systemctl stop lease-rag-backup.timer` and an old time stamp in
   `/var/lib/lease-rag/last-success` and `last-full` for the two backup alarms (keep the old
   values and put them back); stop `api` for four minutes; stop `mover` for eleven
   (`deploy/bin/compose.sh stop mover`).
5. **Switch everything on again:** `systemctl start lease-rag-backup.timer`, then
   `deploy/bin/start.sh`. Check: `systemctl list-timers 'lease-rag-*'` shows both timers with a next
   run, `deploy/bin/compose.sh ps` shows every service running, and the alarms are back to OK.

| Alarm | What to do first |
|---|---|
| `not-answering` | `deploy/bin/compose.sh ps`; the log (`deploy/bin/compose.sh logs <service>`) of the service that is not healthy |
| `backup-old`, `full-copy-old` | `journalctl -u lease-rag-backup`; run `backup.sh` by hand. After 30 days without a full copy, files are lost |
| `uploads-blocked` | the mover's log says the reason after `blocked=` (scanner, signatures, disk, store) |
| `disk-high` | `docker system df`; delete nothing from a volume |
| `certificate-ends` | renew it; then `deploy/bin/rotate.sh LEASE_TLS_KEY` |
| `ingestion-dead` | the administrators' screen "needs attention" |
| `no-data` | the machine itself: Oracle's console |

## 6. Daily work

| Task | Command |
|---|---|
| A new release | images as in "Images" above, copy its files to `/opt/lease-rag`, then `deploy/bin/release.sh <new release.env>`. It makes a backup first and stops at a destructive migration |
| A release with a destructive migration | the same, with `--destructive-approved "<who, date>"`: the approval for this deployment is written to `/var/lib/lease-rag/approvals.log` |
| Back to the release before | `deploy/bin/release.sh --rollback` (the program only; the database keeps its migrations) |
| A new password or key | a new version of the secret in the vault, then `deploy/bin/rotate.sh <name>`. If it is cut off, run it again |
| Restart | `deploy/bin/start.sh` |

Do not use `docker compose` with `compose.yaml` here: that is the development file.

## 7. The machine is gone

In the order of the plan ("When something goes wrong"): new machine, rule of the dynamic
group, then on the machine:

1. Section 1 of this document. **Do not turn the backup timer on.**
2. Download the newest complete folder and what it needs (section 4). Write its name down.
3. Sign in to the registry and fetch the images of the release file by digest, as in "Images",
   steps 2, 3 and 5 on: the new machine has none, and the four repositories are private. The
   manifest of the set names the release that was running. **Stop on a line `MISSING`.**
4. `deploy/bin/start.sh --database`: the database only, empty.
5. `deploy/bin/restore.sh /root/sets <folder> /run/lease-rag/backup.key`. It refuses a database
   that already holds a contract or a person, and stops the services before it begins. If it is cut off, put the key into memory again and
   run it again with the same folder: it starts from the beginning. The application does not
   start before the restore has finished.
6. The script has deleted the private key; check it. `deploy/bin/start.sh`. Sign in with your usual password.
7. Turn the backup timer on (section 4), then sections 3 and 5.

## What was tested, and what was not

Tested on a development machine (2026-12-30): the session note
[feat-deployment-package.md](../handoff/feat-deployment-package.md) has the list. **Not tested:**
`host-setup.sh` and the systemd units on a real Ubuntu machine, everything of Oracle's (the
vault, the bucket, the alarm commands, the policies), the real virus scan (F-140), and the
memory limits under load.
