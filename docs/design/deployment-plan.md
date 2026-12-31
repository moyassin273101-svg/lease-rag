# Deployment plan: one VM on Oracle Cloud Infrastructure (design only)

| | |
|---|---|
| Status | Design. The package it describes is built and tested **on a development machine only** (branch `feat/deployment-package`, 2026-12-30: [runbook](../deployment/runbook.md), [session note](../handoff/feat-deployment-package.md) with the differences from this plan). Nothing exists in Oracle and no control counts as in place |
| Date | 2026-12-24 |
| Decision it follows | OPEN-12, decided 2026-12-24: [ADR-0016](../adr/0016-hosting-oci-single-vm.md) |
| Review | ADR-0016 decisions 4 to 9 accepted by the Architect on 2026-12-27, except the access option (section 4) and the certificate (section 5.2), which wait for the project lead. Revised the same day after the review of pull request 82 (sections 4, 5.1, 6.3, 6.4, 7.3, 8, 11, 13, 15, 17) |
| Data | Synthetic data only at first. Real contracts stay out until OPEN-7 is answered |

Rule 14 applies to every line: a control described here is **designed**, not in place. It
counts as in place only after the check named for it in section 15 has been run on the real
machine and its result recorded.

How to read the "Oracle fact" marks: **[V]** was read in Oracle's own documentation or price
list on 2026-12-24 (sources in section 14). **[U]** was not found or not opened there; it has
to be checked in the tenancy before it is relied on.

## 1. What was decided, and what this plan adds

Decided by the project lead (OPEN-12):

- Oracle Cloud Infrastructure, region Saudi Arabia Central (Riyadh), `me-riyadh-1`. Backups
  copied to Saudi Arabia West (Jeddah), `me-jeddah-1`.
- One `VM.Standard.E4.Flex` (x86), 2 OCPU, 16 GB memory, 100 GB disk, Ubuntu 24.04, Docker
  Compose. About 60 USD a month. Synthetic data at first.

This plan adds how that machine is laid out, reached, supplied with secrets, backed up,
released to, watched and installed. Where it had to choose, the choice is marked
**Proposed** and listed in section 16 for the Architect and the lead.

Three findings from Oracle's documentation change the decided picture and need an answer
before installation (details in the sections named):

1. **A pay-as-you-go tenancy is limited to one subscribed region** [V, from a summarized
   read]. Copying backups to Jeddah needs a limit increase request first, or a Universal
   Credits contract (section 8).
2. **The default limit for E4 on pay-as-you-go is 6 OCPU and 96 GB** per availability domain
   [V]. A temporary resize to 4 OCPU fits; 8 OCPU needs a limit increase (section 12).
3. **Oracle's network rules filter by address range, not by host name** [V]. "Egress to the
   model host only" cannot be done with a network security group. Oracle's product for it,
   Network Firewall, costs 2.75 USD an hour, about 2,046 USD a month [V]. This plan does it
   on the machine instead (section 6).

One finding from the code: the model client reads no proxy variables on purpose
(`providers/openai_compatible.py`), so an ordinary forward proxy cannot be used for egress.
Section 6 uses a pass-through gateway that needs no code change.

## 2. Layout

```
 office users ── (access path, section 4) ──► 443/tcp
                                               │
 ┌──────────────────────── VM (Ubuntu 24.04, Docker Compose) ────────────────────────┐
 │  proxy  (TLS, static frontend, /api → api, SSE)          networks: edge, app      │
 │    │                                                                              │
 │  api ───────────────► db (PostgreSQL 17 + pgvector, TLS)  network: app (internal) │
 │    │  └──────────────► embedder                           network: embed (internal)│
 │    └─► model-gateway ─► the model host only, 443          networks: llm (internal),│
 │                                                                     egress        │
 │  worker ─────────────► db                                 network: app            │
 │  loader ─────────────► db, embedder        networks: ingest-db, embed (internal)  │
 │  stage-a0/a1/a2        no network                                                 │
 │  volumes: pgdata, store (original PDFs), scratch (never backed up)                │
 └───────────────────────────────────────────────────────────────────────────────────┘
        │ outbound only                                  │ outbound only
        ▼                                                ▼
  Oracle services through a service gateway:       the model host (HTTPS)
  Vault secrets, Object Storage (backups),
  Container Registry, Monitoring
        │
        ▼ replication (after the region limit is raised)
  Object Storage bucket in Jeddah
```

- One virtual cloud network with one subnet in a compartment of its own (`lease-rag`), not
  the root compartment. Oracle allows the root compartment for small tenancies and
  recommends planning compartments first [V].
- Network security groups, not security lists (Oracle's own recommendation [V]). Rules are
  stateful by default; with no rule, no traffic is allowed [V].
- Administration through OCI Bastion (section 5). No SSH port open to the internet.
- **One API instance.** ADR-0010 asks for at least two instances behind a load balancer once
  hosting is decided. One VM cannot give that. ADR-0016 records the exception; the
  consequence is in section 13 (planned and unplanned downtime).

## 3. The production compose file

> **Changed on 2026-12-31 (Architect):** the machine has **24 GB** of memory, not 16, because of the
> virus scanner (3.2). Images are built on the lead's workstation in the first phase, not by a
> GitHub job (9.1). The restore test runs on the server, with the private key in memory only while
> it runs (8.3). Where an older sentence of this plan says otherwise, this note holds.

**Proposed:** a separate file, `compose.prod.yaml`, never an override on top of
`compose.yaml`. The development file says on its first line that it is not a production
deployment, and an override could leave a development value in force without anyone seeing
it. The production file has no `build:` entry and no development service.

### 3.1 What is different from `compose.yaml`

| Topic | Development (`compose.yaml`) | Production (`compose.prod.yaml`) |
|---|---|---|
| Images | built locally, tag `:local` | pulled from the registry, **pinned by digest** in a release file (section 9) |
| `LEASE_ENVIRONMENT` | `development` | `production` (the default of the code) |
| `LEASE_DEV_AUTH` | `true` | `false`. The API refuses to start with it outside development (`config.py`) |
| `LEASE_PASSWORD_LOGIN` | set in `.env.dev` | `true`, under ADR-0015 (interim password login, conditional on the CEO's written acceptance) |
| `LEASE_SESSION_COOKIE_SECURE` | `false` | `true` (the default; the API refuses `false` outside development) |
| `LEASE_TRUSTED_ORIGINS` | two `http://…:5173` origins | exactly one: the `https://` origin users type. No wildcard, no second name |
| `LEASE_HSTS_ENABLED` | off | `true`, switched on after the certificate renewal has worked once |
| `LEASE_TRUSTED_PROXIES` | empty | the fixed address of the proxy container only (section 5.3) |
| `LEASE_DB_SSLMODE` | `disable` | `verify-full` (the API refuses anything else in production). The database serves TLS with a certificate for the name `db` from a private authority made at install; see the open item below |
| `LEASE_ENABLE_OPENAPI` | — | `false` (the default) |
| Database port | published on `127.0.0.1` | **not published** |
| API port | published on `127.0.0.1:8000` | **not published**; only the proxy reaches it |
| Services absent | — | `seed`, `register`, anything under `scripts/dev/`. `scripts/dev/mark-test-db.sh` must never be run here: it marks a database as one the tests may delete from |
| Tools kept | — | `migrate`, `bootstrap`, `purge`, `backfill-embeddings` (profile `tools`, run by hand) |
| Services added | — | `proxy` (section 5), `model-gateway` (section 6) |
| Restart | `unless-stopped` on some | `unless-stopped` on every long-running service |
| Logs | Docker default (unbounded) | `json-file` with `max-size: 10m`, `max-file: 5` on every service |
| Ingestion source | `register` (development stand-in) | none yet: contracts arrive through the upload of P-23 when it is built. The Microsoft Graph fetcher of ADR-0007 is not built |

**Open item (build):** how the Python database driver is given the private authority's
certificate for `verify-full` (a mounted file and the `PGSSLROOTCERT` variable is the
expected way). It has not been tried. The job settings (`DatabaseTarget` in
`infrastructure/pg.py`) default to `verify-full` but, unlike the API settings, do not refuse
a weaker mode in production; the production file sets it explicitly for every service.

### 3.2 Memory, process and CPU limits (2 OCPU, 16 GB)

The development file limits only the sandboxes and the embedder. **Proposed** limits for
every service, so one container cannot take the machine down:

| Service | Memory | PIDs | CPU | Why |
|---|---|---|---|---|
| `db` | 5 GB | 256 | — | `shared_buffers` 2 GB proposed (to be set in the server command), index builds, page pictures |
| `api` | 1 GB | 128 | — | password hashing takes about 64 MiB an operation; `LEASE_PASSWORD_HASH_CONCURRENCY=2` on this machine |
| `embedder` | 2 GB | 128 | 1.0 | as today; `LEASE_EMBEDDER_THREADS=2` (it is 4 today, on a larger machine) |
| `worker` | 256 MB | 64 | — | purge loop |
| `loader` | 1 GB | 64 | — | holds one contract's pages and pictures |
| `stage-a0`, `stage-a1`, `stage-a2` | 1 GB each | 64 | 1.0 for `stage-a2` | as today. A1 measured at 291 MB peak for 100 large pages (page-images-plan.md) |
| `proxy` | 128 MB | 64 | — | |
| `model-gateway` | 64 MB | 32 | — | |
| **Sum of limits** | **12.4 GB** | | | about 3.5 GB left for the system and the file cache |

**OCR concurrency 1:** one `stage-a2` container, Tesseract fixed to one thread
(`OMP_THREAD_LIMIT=1`, already in the image), one loader that works one job at a time. The
production file starts exactly one of each and never uses `--scale`. The CPU limit on
`stage-a2` and the embedder keeps one OCPU free for the API and the database while a
contract is read.

These numbers are estimates from the development machine. They are checked on the VM with a
synthetic load before any real contract (section 15).

**Not in the table yet: the upload scan (P-23 part 2, not built).** `clamd` needs 3 GiB at
the least by ClamAV's documentation (Architect, 2026-12-28), and the host runs `freshclam`,
which loads the signatures once more when it tests them. That does not fit in 16 GB beside
the 12.4 GB above. **Decided 2026-12-31: the VM has 24 GB** (about 9 USD a month more,
[p23-uploads-design.md](p23-uploads-design.md), 3.1).

### 3.3 Hardening kept from the development file

`read_only`, `cap_drop: ALL`, `no-new-privileges`, non-root user 10001 in every image,
sandboxes with `network_mode: none`, internal networks for the database, the embedder and
ingestion. New in production: `db`, `api` and `worker` move to internal networks too, so
that no application container has a route to the internet (section 6).

## 4. Who can reach it: three options compared

The application must not be public. Three ways to give office users access:

| | A. Office VPN (site-to-site IPSec) | B. Own VPN server | C. Office address allow-list |
|---|---|---|---|
| How | Oracle Site-to-Site VPN between the office firewall and the network; the VM has no public address | A VPN server (for example WireGuard) on the VM or a second small VM; each user installs a client and gets a key | The VM has a public address; the network rule accepts 443 only from the office's public address |
| Oracle facts | IPSec, two tunnels, free of charge; needs a device on the office side and its public address [V]. Whether that address must be static: not stated [U] | Oracle has no managed client VPN in the pages read; it points to a Marketplace product [U as a negative] | Ingress rules can be limited by source address range [V] |
| Open to the internet | Nothing | One UDP port of software we run and patch ourselves | Port 443, filtered by source address; the TLS endpoint exists on a public address |
| Works outside the office | Only through the office network | Yes | No |
| Depends on | The office firewall supporting IPSec, and someone who can configure it | A new piece of software, a key per user, removing keys when people leave | The office having a fixed public address. Everyone behind that address reaches the login page, guests on the office network included |
| Effort for the lead | Medium, once; needs the office network administrator | High, continuous | Low |
| Cost | 0 USD [V] | 0 on the same VM; a second VM costs extra | Public address price not found [U] |

**Recommendation:** A when the office firewall can do IPSec and has a stable public address;
it is the only option with nothing on the internet. C is acceptable **for the synthetic
phase only** when A is not possible yet, and only with a fixed office address. B only when
people must work from outside the office, because it adds software that we would have to
keep safe ourselves.

**Option B has no install procedure.** The runbook of section 17 has steps for A and C
only. B needs decisions this plan does not make: where the VPN server runs, the public
address and the one inbound port it needs (which the rest of the plan avoids), and how
user keys are issued and removed. If B is chosen, the installation stops at step 5 of the
runbook until a procedure for B has been written and approved.

The choice is the lead's (section 16, question 1). It also decides whether the VM has a
public address and how the certificate is obtained (section 5.2).

## 5. Reverse proxy and administration

### 5.1 Proxy

**Proposed:** nginx from the official image, pinned by digest. It is a new dependency and
needs approval by name (section 16, question 3). The same image can serve as the model
gateway of section 6, so one piece of software covers both. No Oracle load balancer in
front: it would add a hop that always appends to `X-Forwarded-For` and cannot be told not to
[V], and its idle timeout defaults to 60 s [V].

What the proxy does, and why:

| Item | Setting | Reason |
|---|---|---|
| TLS | 1.2 and 1.3 only; port 80 not open, or only a redirect | — |
| Frontend | serves the built files of `frontend/` from its own image | Nothing serves them today; the API serves no static files |
| Frontend headers | Content-Security-Policy and the other security headers on the static files. The policy includes **`img-src 'self' blob:`** | ADR-0011: the proxy must send the frontend's own security headers; the API sets them only on its own answers. `blob:` is needed for the page pictures: the frontend fetches a picture from the API with the session cookie and shows it from a `blob:` address, which `default-src 'self'` alone would block. No other source is added: no `data:`, no outside host |
| `/api/` | forwarded to `api:8000` **without** the `/api` prefix | The API routes have no prefix; the cookie path is `/api` (F-56) |
| Streaming (chat) | buffering off for `/api/chat`; read timeout 120 s | The chat is Server-Sent Events. One answer is limited to 60 s by the API and **there is no heartbeat event**, so the timeout must be longer than 60 s. The API already sends `X-Accel-Buffering: no` |
| Upload size | 21 MB body limit on the upload route, 1 MB elsewhere | The file limit is 20 MB (P-23) |
| Client address | the proxy **replaces** `X-Forwarded-For` with the address it saw; it never passes on what the client sent | Section 5.3 |
| Identity headers | none added; any `X-User…`, `X-Role…` style header from the client is not special to the API | ADR-0010: the proxy never adds identity or scope headers |
| Access log | method, **path without the query string**, status, size, duration, request ID | The contracts cursor and search text travel in the query string (F-60). The log format names the path variable, not the request line. No `Referer`, no cookies |
| Error log | level `warn` | An nginx error line can contain the request line with its query string. **Open item:** confirm in a test that no query string reaches the error log, or filter it |
| Health | `/api/health/ready` passes through | Used by the checks of section 11 |

### 5.2 Certificate

Users need a certificate their browsers trust without a warning, for a name that the office
can resolve. The application is not public, so the usual automatic method (a file fetched
over port 80 from the internet) does not work.

| Option | Needs | Note |
|---|---|---|
| Public certificate by DNS challenge (**proposed**) | control of a DNS zone, and a renewal job that can write one DNS record | Renewal is automatic; the renewal tool is one more dependency |
| Bought certificate, imported | a yearly manual renewal | Simple; someone has to remember |
| Private authority | the authority's certificate installed on every office computer | Only if the company already has one |

Oracle's Certificates service manages private authorities and imported certificates and is
free [V]; that it can issue publicly trusted certificates was not found [U]. It is not
needed for this plan.

The name and the method are the lead's decision (section 16, question 2).

### 5.3 The correct client address for the lockout

The login lockout counts failures for a user name (5) and for a source address (20 in 15
minutes). Behind a proxy every request comes from the proxy's address. If the API did not
know that, 20 failed logins from anyone would lock out everyone.

The code already handles it (`api/client_address.py`): `X-Forwarded-For` is used only when
the direct peer is inside `LEASE_TRUSTED_PROXIES`, and then the right-most address that is
not a trusted proxy is taken. The API server ignores proxy headers by itself
(`--no-proxy-headers`).

Design:

- The `app` network has a fixed range; the proxy has a fixed address on it.
- `LEASE_TRUSTED_PROXIES` is that one address, not the whole range.
- The proxy overwrites `X-Forwarded-For` with the address of its own peer.
- With option A or B of section 4 the peer is the user's office or VPN address; with option
  C it is the office's one public address, so **the whole office shares one source counter**
  and 20 failures in 15 minutes from any office computers stop logins for all of them until
  the window passes. That is a property of option C, not a fault of the proxy.

Check (section 15): a request with a forged `X-Forwarded-For` from outside must be counted
under the real address.

### 5.4 Administration through OCI Bastion

- A Bastion in the network, with a client allow-list holding the lead's address only (up to
  20 ranges are allowed [V]). Sessions last at most 3 hours [V]. The service is free [V].
- The target needs no public address [V]. A managed SSH session needs the Bastion plugin of
  the Oracle Cloud Agent, which is not on by default, and a running SSH server [V]. The
  network needs a service gateway for it [V].
- The VM's network rule accepts port 22 only from the Bastion's private endpoint. The exact
  rule was not on the pages read [U].
- No password login over SSH; keys only. Console users sign in with multi-factor
  authentication; Oracle's console sign-on policy enforces it when active [V].
- Who can open a session on the VM can read every secret the VM can read (section 7): the
  group of people allowed to create Bastion sessions is as small as the group that may know
  the secrets.

## 6. Egress: the model host only

### 6.1 What is needed

At run time only the API calls out, to the host of `LEASE_LLM_BASE_URL`, over HTTPS. The
embedding model is downloaded when the image is built and runs offline. Nothing else in the
application needs the internet. The host itself needs Oracle's services (secrets, backups,
registry, monitoring) and system updates.

### 6.2 Options

| Option | Enforced by | Verdict |
|---|---|---|
| Network security group rule to the model host | Oracle | Not possible by name: rules take address ranges only [V]. The host's addresses belong to a content network and change |
| OCI Network Firewall with a host-name list | Oracle | Works by name [V]; about 2,046 USD a month [V]. Rejected for cost |
| Forward proxy with an allow-list | the machine | Needs the client to use a proxy; the model client reads no proxy variables on purpose. Would need a code change |
| **Pass-through gateway by server name (proposed)** | the machine | No code change, no decryption |

### 6.3 Proposed design

1. **No application container has a route out.** `db`, `api`, `worker` and the tools sit on
   internal Docker networks. Today `db`, `api` and `worker` are on the default network,
   which has one.
2. **One small container, `model-gateway`, is the only one on a network with a route out.**
   It listens on 443 on an internal network (`llm`) that only the API shares. It reads the
   server name of the TLS greeting **without decrypting anything** and forwards the
   connection to that host on port 443 only when the name is exactly the model host. Every
   other name is closed.
3. The API finds the gateway under the model host's own name (a network alias on `llm`). It
   connects as it does today, validates the real host's certificate as it does today, and
   the gateway sees only encrypted bytes. The model key never reaches the gateway in the
   clear.
4. **Second layer, Oracle's rule:** outbound traffic from the VM is allowed to TCP 443 and to
   Oracle's services through the service gateway; nothing else. This does not name the host,
   it removes every other port.
5. **Third layer, the host firewall:** the VM forwards traffic from Docker networks to the
   outside only for the `egress` network.
6. **No outside DNS from the internal containers.** A name lookup is a way out too: data
   can leave inside the names a container asks for, with no route at all. The containers on
   internal networks (`api`, `db`, `worker`, `loader`, `embedder`, the tools) resolve the
   names of the other services and nothing else; a lookup of an outside name must fail.
   The API never needs one: the model host's name is an alias of the gateway (point 3).
   Only `model-gateway`, on the `egress` network, resolves the model host. Docker's
   built-in resolver is expected not to pass lookups on to outside resolvers for a
   container that is only on internal networks; that was not read in Docker's
   documentation for the version to be installed [U], so it counts only after the check of
   section 15 has passed: that check watches whether the question leaves the machine, not
   only whether the lookup fails. If it fails, the lookups are blocked on the host before any
   real contract.

What this does and does not give:

- It stops the API, the database and the ingestion containers from reaching any other host,
  including when a prompt injection or a flaw makes one of them try.
- It does not stop someone with root on the VM. It relies on the server name, which the
  caller chooses: a caller inside the API container could reach another service **on the
  same host name only**. That is the accepted limit of filtering by name without
  decryption; Oracle's own firewall has the same limit and calls it best effort [V].
- It is our own configuration, not a product control. It is in place only after the test of
  section 15 has shown that the API container cannot open a connection to any other host or
  port.

### 6.4 System updates, the registry, and the 443-only rule

Oracle's services (vault, backups, registry, monitoring) go through the service gateway
(free [V]). Ubuntu's package servers are on the internet, and only the host talks to them,
never a container.

- **Port 80 against the 443-only rule.** Ubuntu's package sources are normally written as
  `http://` addresses, port 80, and point 4 of section 6.3 allows outbound 443 only. Left
  like that, the unattended security updates of section 10 would fail without anyone
  noticing. **Proposed:** the rule stays 443 only, and the host setup script rewrites the
  package sources to `https://`. No outbound rule for port 80 is added. That the package
  servers the image uses answer on HTTPS was not checked [U]; the check is in section 15.
  If they do not, a rule for port 80 is a change to this plan that needs approval; it is
  not opened quietly.
- **Option A (private subnet):** the host's way out is the NAT gateway (price not found
  [U]).
- **Option C (public subnet, public address):** the host's way out is the internet
  gateway, with its own public address; a NAT gateway is not used. The outbound rule is
  the same, TCP 443 only. Inbound stays 443 from the office address only: the rules are
  stateful, so answers to the host's own outbound connections come back without an
  inbound rule [V]. Whether a public subnet's route table can also send Oracle's services
  through the service gateway was not checked [U]; if it cannot, they are reached at
  their public addresses on 443, which the same rule allows. The second and third layers
  and the DNS rule of section 6.3 do not change with the option.
- New application images come from the registry by the same path, pulled by the host
  (section 9).

## 7. Secrets: OCI Vault through an instance principal

### 7.1 What is a secret here

Eight database passwords (`LEASE_DB_SUPERUSER_PASSWORD`, `…MIGRATOR…`, `…APP…`, `…MAINT…`,
`…INGEST…`, `…BOOTSTRAP…`, `…FETCH…`, and since P-23 `…MOVER…`), `LEASE_AUTH_HMAC_KEY`, `LEASE_EMBEDDER_KEY`,
`LEASE_LLM_API_KEY`, the TLS private key, and the registry pull credential if one is needed
(section 9). None of them is in an image, in the repository, in the compose file or in
GitHub.

### 7.2 Design

- One vault of the default kind with a software-protected key: no vault charge, software
  keys and secrets are free [V]. A virtual private vault costs 3.724 USD an hour [V] and is
  not needed.
- The VM is the only member of a dynamic group, matched by its instance ID (the variable
  `instance.id` is documented [V]; a one-instance rule was not found word for word [U]).
  A replacement machine has a new instance ID: until the rule names it, it can read no
  secret (section 17, "The machine is gone").
- One policy lets that group **read secret contents in this compartment, for this vault
  only**. The pieces are documented: `read secret-bundles` grants the read, and
  `target.vault.id` can limit it [V]. The combined statement for a dynamic group was not
  found word for word [U]; it is written and tested at install:
  `Allow dynamic-group lease-rag-vm to read secret-bundles in compartment lease-rag where target.vault.id = '<vault OCID>'`
- At start, a root-owned script on the host reads each secret with the instance's own
  identity (no stored user key; Oracle rotates the instance's certificates [V]) and writes
  them to a memory-only directory (`/run/lease-rag/`, mode 0700). Compose reads the values
  from there. Nothing is written to disk; after a reboot the script runs again.
- Each service gets only its own secrets, as today: the API has the `lease_app` password and
  no other database password.
- The script needs Oracle's command-line tool on the host. It is a host tool, not an
  application dependency; it still needs approval (section 16, question 3).

### 7.3 Limits to know

- **Anyone who can log in to the VM has the VM's rights** [V]: they can read every secret
  the VM can. Section 5.4 keeps that group small. Root on the VM can also read the values in
  memory.
- The database roles get their passwords once, when the database is first created
  (`docker/postgres/initdb/10-bootstrap.sh`). Changing a secret in the vault does not change
  the role. **Rotation is a procedure, in this order:**
  1. create a new version of the secret in the vault;
  2. set the same value on the role with `ALTER ROLE … PASSWORD`;
  3. run the fetch script of section 7.2 again, so that `/run/lease-rag/` holds the new
     value;
  4. **recreate** the one service that uses it (a new container, not a restart).

  A plain restart keeps the value the container was created with, so the service would go
  on using the old password and fail to connect. Between steps 2 and 4 the service cannot
  open new database connections; the procedure is run in one go, in a quiet hour. A secret
  that is not a database password skips step 2, and every service that reads it is
  recreated. Oracle's automatic rotation covers its own database products, not a PostgreSQL
  in a container [V].
- The superuser password is used at first start and by the backup (section 8). It is not
  given to any application container.
- A second copy of every secret exists nowhere by design. If the vault is deleted, the
  secrets are gone; the backup key of section 8 is the one secret that must also exist
  offline.

## 8. Backups: encrypted, daily, 30 days, copied to Jeddah, restore tested

OPEN-10 (retention, recovery point and recovery time) is still open. The lead's numbers for
this plan are daily and 30 days. **Proposed** until OPEN-10 is answered: at most 24 hours of
data lost, service back within one working day.

### 8.1 What is backed up

| Data | Where it lives | In the backup |
|---|---|---|
| Everything in PostgreSQL: contracts, pages, **page pictures**, chunks, embeddings, users, sessions, audit log | volume `pgdata` | Yes: a logical dump of the whole database, and the roles |
| Original PDFs | volume `store` | Yes: a **full copy of the store every week**, and every day an increment (the files added since the previous run). All kept 30 days |
| Scratch (files being processed) | volume `scratch` | **No, never** (ADR-0004, R17) |
| Quarantine (uploaded files not yet scanned; P-23 part 2, not built) | volume `quarantine` | **No, never** (Architect, 2026-12-28). After a restore, an upload that was received and has no file becomes `rejected`, `upload_again` by itself ([p23-uploads-design.md](p23-uploads-design.md), 2.5) |
| Secrets | Vault | No. The vault is Oracle's; the backup key is kept offline (8.2) |
| Images, compose file, release file | registry, repository | No; they are rebuilt from the repository |

Whole-disk backups of the VM are **not** used: they would include the scratch volume, and a
copy of a running database's disk is only crash-consistent. Oracle's volume backups exist,
are encrypted and can be copied across regions with a user-defined policy [V]; they stay an
option for later, with the scratch volume moved off the disk first.

### 8.2 How

1. Every night a timer on the host runs the dump inside the database container (local
   connection, the superuser, because every table is under forced row-level security).
   The dump is the whole database every night.
2. The same timer copies the original PDFs. **Once a week it makes a full copy of the whole
   store; on the other nights an increment**, holding only the files added since the
   previous run. Increments alone are not enough: a file that is added once and never
   changes would be in one increment only, and the 30-day rule of step 6 would delete that
   increment and with it the only copy. The weekly full copy puts every file into a new
   object again before the old one is deleted. When the marker of the previous run is
   missing (a new machine), the run makes a full copy. The copy is streamed to the bucket,
   so no second copy of the store lies on the VM's disk; that the upload tool accepts a
   stream was not checked [U].
3. Dumps and store copies are **encrypted on the VM before they leave it**, to a public
   key. The private key is not on the VM, except in memory while a restore or a restore
   test runs: a stolen VM, or a stolen bucket, cannot read a backup. Two named people keep
   the private key offline (decided 2026-12-31; the runbook has the table). **Losing it
   loses every backup.** The tool is a new dependency (proposed: `age`; `gpg`, already in
   Ubuntu, is the alternative) and needs approval.
4. The encrypted files go to a private Object Storage bucket in Riyadh with the VM's own
   identity. New buckets are private; Oracle encrypts every object at rest and that cannot
   be turned off [V]. So a backup is encrypted twice, once with our key.
5. The VM's policy for that bucket allows creating objects and nothing else, so a
   compromised VM cannot read or delete old backups. The exact policy text was not checked
   [U].
6. A lifecycle rule deletes every object 30 days after creation [V]: dumps, full store
   copies and increments alike. The standard tier is used: the cheaper infrequent-access
   tier has a 31-day minimum [V].
7. A replication policy copies new objects to a bucket in Jeddah [V for the feature; the
   pair Riyadh to Jeddah is not named anywhere, U]. Deletions are replicated too [V], so
   Jeddah also holds 30 days. The destination bucket is read-only and cannot have versioning
   or retention rules [V].
8. After a successful upload the backup script writes two time stamps on the VM: the last
   successful run and the last successful **full** store copy. It sends nothing to
   monitoring itself. **The ages are computed and sent by the monitoring script of section
   11, which is a separate timer**: the age of the newest backup run in hours, the age of
   the newest full store copy in days. So when the backup job stops, hangs or is switched
   off while the machine keeps running, the two numbers go on growing and their alarms
   fire. A missing time stamp is reported as an age above every limit, never as zero.

**What can be restored, and from how far back.** A restore of the store uses the newest
full copy and every increment made after it; the database comes from one dump. With a full
copy every 7 days and everything deleted at 30 days, the oldest full copy still in the
bucket is between 23 and 29 days old, and increments older than it are of no use without
it. So the real window for a **complete** restore (database and every PDF) is **about 23
days**, not 30. Dumps alone go back 30 days. If the weekly full copy fails and nobody
acts, that window shrinks week by week, and after 30 days files are lost: the alarm
"newest full copy older than 8 days" (section 11) is what prevents it.

**Before Jeddah works:** a pay-as-you-go tenancy has one region. The lead files a limit
increase for a second region, or the copy to Jeddah waits. Until then the plan has one
region of backups and says so.

### 8.3 Restore test

A backup counts only after a restore from it has worked. The test runs on the server
(decided 2026-12-31): the private key is in `/run` only while it runs, and the script deletes it.

- **Before any real contract, and then monthly:** take the newest dump, the newest full
  store copy and every increment after it from the Riyadh bucket (and once from Jeddah),
  decrypt them with the offline key, restore the dump into an empty database in a container
  with no network and the store into an empty directory, and check: the migration list is
  complete; row counts match the numbers recorded at backup time; every table still has
  row-level security enabled and forced; **every PDF registered in the database is present
  in the restored store and matches its stored hash** (all of them, not a sample; the test
  fails on one missing or different file and reports the counts); the application starts
  against it and a synthetic user can log in.
- **`ANALYZE` after every restore (F-142).** A restored database has no planner statistics
  until autovacuum reaches each table; the admin contracts list ran into the statement
  timeout in that state (measured with 1,010 synthetic contracts). Run `ANALYZE` on the
  restored database, as the owner role, before the application is started against it.
- Once uploads exist (P-23 part 2): the restore test also checks that no upload stays
  `received` for more than 30 minutes after the restore (the quarantine is not restored, so
  each becomes `upload_again`).
- The date, the backup used, the time it took and the result go into a log in the
  repository (no data, numbers only).
- The time it took is the measured recovery time; it replaces the proposal above.

### 8.4 Consequences

- A contract deleted from the system stays in backups for up to 30 days, in both regions
  (R8). If a regulation needs faster removal, OPEN-7 and OPEN-10 decide it.
- The dump grows with the page pictures (estimate for 1,000 contracts: 1.7 to 17 GB,
  page-images-plan.md). Thirty daily copies of 17 GB are about 510 GB in each region; at
  0.0255 USD a GB a month [V] that is about 13 USD a region. Section 13 has the table.
- The store copies add up to six times the size of the store: four or five weekly full
  copies are in the bucket at once, plus the increments of 30 days, which during the first
  load are one more store. At the 20 MB limit for 1,000 files (20 GB) that is about 120 GB,
  about 3 USD a region; at the size of the spike's sample (about 0.6 MB a file, 0.6 GB)
  about 4 GB. The real sizes are unknown until real contracts are read (OPEN-7).

## 9. Images and releases

### 9.1 Images

> **First phase (decided 2026-12-31):** no release job in GitHub. The lead's workstation builds and
> pushes with `deploy/bin/build-images.sh`, and the script compares the digests with the registry's
> (runbook, "Images"). The release job below is a later improvement.

- Four images: API, ingestion, embedder, and the proxy with the built frontend. CI builds
  the first three today, scans them with Trivy and **pushes nothing**. New: a release job
  that builds from a tag, scans, and pushes to a private repository in Oracle's Container
  Registry in Riyadh. Registry storage is charged like Object Storage [V]. Oracle's
  Vulnerability Scanning can scan registry images and is free [V]; it is a second scan, not
  a replacement for the one in CI.
- The scan fails the release on a HIGH or CRITICAL finding that has a fix, as CI does today.
- **Pinned by digest:** the release job writes a release file with the four digests. The
  compose file refers to images only as `name@sha256:…` from that file. A tag is never
  deployed. Base images and the database image are already pinned by digest.
- **Open items [U]:** how GitHub authenticates to the registry (ci-cd.md asks for short-lived
  identity, not a stored password; whether Oracle supports that for GitHub was not checked),
  and how the VM pulls (with its instance identity, or with a pull-only credential kept in
  the vault).

### 9.2 Release order: migrate first

1. Read the list of new migrations. **A file named `*.destructive.sql` stops the release**
   until the lead's approval for this deployment is recorded (ci-cd.md §4 asks for two
   approvals: on the pull request and at deployment).
2. Take a backup now and wait for it to finish.
3. Pull the new images by digest.
4. Stop ingestion (`loader`, `stage-a*`).
5. Run the migrations with the migrator role (`migrate`, profile `tools`). The runner itself
   refuses a destructive statement outside a `*.destructive.sql` file.
6. Start the new API, worker, embedder and proxy.
7. Check: `/api/health/ready` through the proxy, a login, one synthetic chat question, one
   page picture.
8. Start ingestion.

Images that must change together (Stage A, the loader and the API when the result format
changes, as with the page pictures) are one release, never two.

### 9.3 Rollback

- **Code:** put the previous release file back and start the services. Migrations are
  written expand-then-contract (ci-cd.md), so the previous code runs on the new schema.
- **A destructive migration cannot be rolled back by code.** The way back is the backup of
  step 2, which loses what was written since. That is why it needs its own approval.
- The previous release file is kept on the VM and in the repository history.

## 10. The host

- Ubuntu 24.04 from Oracle's platform images [V; its fit with this shape was not checked,
  U]. Unattended security updates on. Docker from its official packages (a host tool).
- Disk: one 100 GB volume, Balanced performance. Oracle encrypts volumes at rest, always
  [V]. **This plan does not add database-level encryption**; PostgreSQL has none built in
  (database-security.md §13). Encryption in transit between the VM and its volume is
  optional [V]; how to switch it on was not read [U].
- Disk budget: system and images about 15 GB; database up to about 30 GB with pictures at
  the high estimate; original PDFs up to 20 GB (1,000 files at the 20 MB limit); scratch up
  to about 1 GB a job; the rest is headroom. An alarm at 80 % (section 11).
- Time in UTC on the host; the application already stores times with a zone.

## 11. Monitoring without contract text

Rule 11 holds for everything that leaves the VM: no contract text, no personal data, no
tokens, no connection strings.

| What | How | Leaves the VM as |
|---|---|---|
| CPU, memory, load, disk and network activity | Oracle Cloud Agent's monitoring plugin; needs the service gateway [V] | numbers |
| Disk space used | the agent's list has disk activity, not space used [V]; a small host script sends it as a custom metric | a number |
| Is the application answering | the host script calls `/api/health/ready` through the proxy every minute | 0 or 1 |
| Age of the newest backup | computed every minute by the monitoring host script from the time stamp of the last successful run; **not sent by the backup job** (section 8.2, step 8) | hours |
| Age of the newest full copy of the original PDFs | the same, from the time stamp of the last successful full copy | days |
| Days until the certificate expires | host script | a number |
| Ingestion: jobs failed or dead, versions needing attention, size of the page pictures | a count query with the maintenance role | numbers |
| Chat: answers that ended in an error, model timeouts | counted from the API's log lines by the host script | numbers |
| Cost | an Oracle budget with an e-mail alert at 80 USD; budgets alert, they do not stop anything [V]; that they are free was not found [U] | — |

- Alarms go to an e-mail topic: Oracle's alarms are evaluated every minute and publish to
  Notifications [V]; 1,000 e-mails a month are free [V]. Proposed alarms: CPU over 85 % for
  15 minutes, memory over 90 %, disk over 80 %, application not answering for 3 minutes,
  newest backup older than 26 hours, **newest full copy of the original PDFs older than 8
  days**, certificate under 21 days, any dead ingestion job, **the upload mover blocked for
  10 minutes** (its pass line in the log is a warning with `blocked=` and the reason:
  the scanner, the signatures, the disk, the store, the database or the quarantine; counted
  from the log by the host script, p23-uploads-design.md 3.4),
  **and no data from the VM for 5 minutes**. Whether an alarm can fire on missing data was
  not checked [U]; without it, a VM that is down sends nothing and nobody is told.
- The policy the VM needs to send custom metrics was not found [U].
- **Logs stay on the VM** in this first stage, rotated (section 3.1), read through a Bastion
  session. The API log is JSON with method, path without query string, status, duration and
  request ID, and it never contains contract text; but paths contain contract identifiers,
  and shipping logs to a second service is a new copy to protect. Sending them to Oracle's
  Logging service (10 GB a month free [V]) is a later decision.
- The storage warning for page pictures (15 GB) is a log line today; nothing reads it. The
  count query above turns it into an alarm.
- Nothing outside can check the application, because it is not public. That is intended;
  the price is that every check runs on the machine it checks. The "no data" alarm is the
  only thing that notices the machine itself.

## 12. The first 1,000 contracts: temporary resize

What the code does today: one loader takes one job at a time; Stage A2 reads one page at a
time with one Tesseract thread. **More OCPUs alone do not make ingestion faster.** A resize
helps only together with more ingestion lanes.

- **`ANALYZE` after the load (F-142).** When the first load, or any later bulk load or
  backfill, is finished, run `ANALYZE` as the owner role before users work on the result.
  The load generator and the two backfill tools of the repository do it themselves
  (`refresh_statistics`); a load through the ingestion queue does not, so it is a step of
  the procedure.
- **Measure first.** On the 2 OCPU machine, ingest 20 synthetic scanned contracts and record
  seconds a page. Without that number every duration below is arithmetic, not an estimate:
  1,000 contracts × 10 pages × 5 s is about 14 hours; × 30 pages × 10 s is about 83 hours.
- **Decided (Architect, 2026-12-27): one lane, no parallel lanes; measure first.** The load
  starts with the one loader as it is, and the measurement above says how long it takes.
  The three points below (lanes, the resize to 4 OCPU with three lanes, 8 OCPU) are **not
  done**: a resize helps only together with lanes. They stay here as a later option, to be
  proposed again only if the measured time is not acceptable.
- **Lanes (proposed, not tested):** a lane is one loader with its own worker name, its own
  three sandboxes and **its own scratch volume**. The job queue already hands a job to one
  claimant only. Two sandboxes on one scratch volume would both see the same job directory,
  so lanes must not share scratch. Running several lanes has never been tried; it is tested
  with synthetic contracts before it is relied on.
- **Resize to 4 OCPU and 32 GB for the load, three lanes.** Each lane is limited to about
  4 GB. Oracle lets a flexible shape change size on an existing instance; a running instance
  is rebooted by the change, and Oracle recommends shutting the system down first [V]. Plan
  a few minutes of downtime at each end. Addresses and volumes stay [V].
- **8 OCPU needs a limit increase** (default 6 OCPU on pay-as-you-go [V]). It is not worth
  asking for unless the measurement says the load would take more than a week at 4 OCPU.
- Cost of one week at 4 OCPU and 32 GB: about 12 USD more than a normal month; at 8 OCPU
  and 64 GB about 37 USD more (section 13).
- Order with one lane: backup, measure 20 synthetic scanned contracts, load, watch the
  "needs attention" list and the picture size, backup. (With the later option: backup, stop
  services, resize, start with the lane file, load, stop, resize back, backup.) Real
  contracts only after OPEN-7.
- After the load the embeddings index and the database have grown; the memory table of
  section 3.2 is checked again at 2 OCPU before users are told it is ready.

## 13. Monthly cost

List prices in USD, pay-as-you-go, before tax, 744 hours. Oracle states the same prices in
every region except outbound data [V]. Source and date for every row: Oracle's price list
and its price feed, read 2026-12-24 (section 14).

| Item | Unit price | Quantity | Month |
|---|---|---|---|
| E4 Flex OCPU | 0.025 an OCPU-hour | 2 × 744 | 37.20 |
| E4 Flex memory | 0.0015 a GB-hour | 24 × 744 | 26.78 |
| Volume, storage | 0.0255 a GB-month | 100 GB | 2.55 |
| Volume, Balanced performance | 0.017 a GB-month (10 units × 0.0017) | 100 GB | 1.70 |
| **Machine and disk** | | | **68.23** |
| Database dumps in Riyadh, 30 copies | 0.0255 a GB-month, first 10 GB free | synthetic phase: under 10 GB | 0.00 |
| | | 1,000 contracts, low estimate (about 2 GB a copy, 60 GB) | about 1.30 |
| | | 1,000 contracts, high estimate (about 17 GB a copy, 510 GB) | about 12.75 |
| Original PDFs in Riyadh: weekly full copies (up to 5 at once) and 30 daily increments | 0.0255 a GB-month | synthetic phase: well under 1 GB | 0.00 |
| | | 1,000 contracts, low estimate (store about 0.6 GB, about 4 GB held) | about 0.10 |
| | | 1,000 contracts, high estimate (store 20 GB, about 120 GB held) | about 3.06 |
| Backups in Jeddah | the same again (dumps and PDFs), plus data transfer between regions | after the region limit is raised | 0 to about 16 |
| Registry images | as Object Storage | a few GB | under 1 |
| Vault (default kind, software key), secrets | free | | 0.00 |
| Bastion | free | | 0.00 |
| Site-to-Site VPN (option A) | free | | 0.00 |
| Service gateway | free | | 0.00 |
| Monitoring, alarms, e-mail | free allowances far above this use | | 0.00 |
| Vulnerability Scanning | free | | 0.00 |
| Outbound data | first 10 TB a month free, then 0.05 a GB (Middle East and Africa) | far below | 0.00 |
| NAT gateway | **not found** | | ? |
| Public address (option C only) | **not found** | | ? |
| Budget alert | **not found** | | ? |
| **Expected, synthetic phase** | | | **about 69** |
| **Expected, 1,000 contracts, both regions** | | | **about 72 to 102** |

One-time: a week at 4 OCPU and 32 GB adds 12.43; at 8 OCPU and 64 GB, 37.30 (the other 576
hours at the normal size).

Not in the table: the model provider's charges, a domain name, a bought certificate if that
option is chosen, tax. Whether data copied between regions counts against the free 10 TB
was not checked [U]; at these sizes the worst case is about 0.85 USD a day for a 17 GB
dump, and about 1 USD more on the day of a 20 GB full copy of the PDFs.

Availability: the Riyadh region has one availability domain [V], and this is one machine.
There is no second instance. If the machine or the domain fails, the service is down until
it is restored from the runbook and the last backup. Releases and resizes mean minutes of
planned downtime.

## 14. Oracle facts: what was verified, and where

Read on 2026-12-24 in Oracle's documentation (`docs.oracle.com`), on `oracle.com`, and in the
price feed behind Oracle's price list page (the page fills in its numbers by script; the
feed is `apexapps.oracle.com/pls/apex/cetools/api/v1/products/`, last updated 2026-12-10).
Most documentation pages were read through a summarizing tool; the prices, the service
limits and the privacy brief were checked in the raw text.

| Fact | Source page (under `docs.oracle.com/en-us/iaas/Content/` unless a full address is given) | Mark |
|---|---|---|
| Riyadh `me-riyadh-1` and Jeddah `me-jeddah-1` exist, one availability domain each | `General/Concepts/regions.htm` | V |
| Pay-as-you-go: one subscribed region; increase on request | `General/Concepts/regions.htm` | V (summarized read) |
| Home region is chosen at sign-up and cannot be changed | `Identity/Tasks/managingregions.htm` | V |
| Riyadh can be chosen as home region at sign-up | — | **U** |
| E4.Flex: AMD x86, 1 to 64 OCPU, up to 64 GB an OCPU | `Compute/References/computeshapes.htm` | V |
| E4.Flex is offered in Riyadh | needs a tenancy | **U** |
| Default limit 6 OCPU and 96 GB for E4 on pay-as-you-go | `General/Concepts/servicelimits.htm` | V |
| Ubuntu 24.04 platform image exists | `docs.oracle.com/en-us/iaas/images/` | V |
| That image runs on E4.Flex | — | **U** |
| Resize of a flexible shape; reboot; addresses and volumes kept | `Compute/Tasks/resizinginstances.htm` | V |
| Resize with more than one volume attached may need a detach | same | **U** (read unclear) |
| Prices in section 13 | price feed and `oracle.com/cloud/price-list/` | V, except the three "not found" rows |
| Same price in every region | `oracle.com/cloud/pricing/` | V |
| Bastion: no public address on the target, session types, 3 hours, allow-list, free, plugin for managed SSH | `Bastion/Concepts/bastionoverview.htm`, `Bastion/Tasks/create-bastion.htm` | V |
| Ingress rule from the Bastion endpoint to the target | — | **U** |
| Secrets live in a vault; versions; rotation states; no automatic rotation for our case | `secret-management/overview.htm`, `secret-management/Concepts/manage-secrets.htm` | V |
| Instance principals; anyone on the instance inherits its rights | `Identity/Tasks/callingservicesfrominstances.htm` | V |
| `read secret-bundles`, `target.vault.id`, the dynamic-group policy form | `Identity/Reference/keypolicyreference.htm`, `Identity/Concepts/commonpolicies.htm` | V in parts; the combined statement **U** |
| Security rules: address ranges only, stateful, NSGs recommended | `Network/Concepts/securityrules.htm` | V |
| Network Firewall filters by host name, by server name without decryption "on a best-effort basis" | `network-firewall/overview.htm`, `network-firewall/creating-lists.htm` | V |
| NAT gateway and service gateway behaviour | `Network/Tasks/NATgateway.htm`, `Network/Tasks/servicegateway.htm` | V |
| Site-to-Site VPN: IPSec, two tunnels, office device and its address | `Network/Tasks/overviewIPsec.htm` | V |
| Office address must be static; Oracle has no managed client VPN | same | **U** |
| Object Storage: private by default, always encrypted, lifecycle deletion, replication and its limits | `Object/Tasks/managingbuckets.htm`, `encryption.htm`, `usinglifecyclepolicies.htm`, `usingreplication.htm` | V |
| Replication Riyadh to Jeddah specifically | — | **U** |
| Volumes and volume backups always encrypted; cross-region copy by user-defined policy | `Block/Concepts/blockvolumeencryption.htm`, `Block/Concepts/blockvolumebackups.htm` | V |
| Instance metrics need the agent plugin and a service gateway or public address; alarms every minute | `Compute/References/computemetrics.htm`, `Monitoring/Concepts/monitoringoverview.htm` | V |
| Policy to send custom metrics; an alarm on missing data | — | **U** |
| Vulnerability Scanning scans hosts and registry images, free | `docs.oracle.com/en-us/iaas/scanning/using/overview.htm` | V; Ubuntu 24.04 support **U** |
| Load balancer: appends `X-Forwarded-For` always; idle timeout 60 s default | `Balance/Reference/httpheaders.htm`, `Balance/Reference/connectionreuse.htm` | V |
| Certificates service: private authorities and imported certificates, free | `certificates/overview.htm` | V; public issuing **U** |
| "Your data stays within that region unless you choose to move it"; Oracle may process data globally depending on contract terms | `oracle.com/a/ocom/docs/oci-privacy-features.pdf` (dated October 2023) | V, old document |
| Any statement about Saudi regulation or PDPL | — | **U**: none found. It is OPEN-7's question, not Oracle's to answer |
| Budgets alert by e-mail and do not stop resources | `Billing/Concepts/budgetsoverview.htm` | V; free **U** |
| Multi-factor sign-in policy for the console | `Security/Reference/iam_security_topic-IAM_MFA.htm` | V |

Services described as available "in all commercial regions" (Bastion, Vault, secrets,
Certificates) were not seen named for Riyadh [U]. Step 2 of the runbook checks each one in
the console before anything is built on it.

## 15. Verification before it counts

Each line is a check to run on the real machine. Until it has passed and been recorded, the
control is "designed".

Not every line can be run at the same moment. The Backups, Restore and Alarms lines need
the backups and alarms to exist: they are run after steps 12 and 13 of the runbook, in its
step 14. Every other line is run at step 11. **No real contract is loaded before every
line has passed and been recorded.** One observation is not part of a line and does not
block: that an object is really gone from the bucket after 30 days can only be seen on day
31. What the Backups line requires before real data is that the 30-day deletion rule is on
the bucket; the day-31 observation is recorded later, when it can be made (Architect,
2026-12-27). Real contracts need four things in writing
(Architect, 2026-12-31): the CEO's approval to use real contracts on this system, which
includes but is more than the risk acceptance for the interim password login (ADR-0015;
without it ADR-0012 requires Microsoft Entra ID); the answer to OPEN-7; the real virus scan
passed (F-140); and every line below passed.

| Control | Check |
|---|---|
| Not public | From an address outside the allowed path: port 443 does not answer; port 22 does not answer; the database port does not answer |
| Development login is off | The API refuses to start with `LEASE_DEV_AUTH=true`; the development login route answers as absent |
| Cookies and origin | The session cookie has `Secure`, `HttpOnly`, `SameSite=Strict`, path `/api`; a POST with another `Origin` gets 403 |
| TLS | Only 1.2 and 1.3 answer; the certificate matches the name; HSTS present after it is switched on |
| Database TLS | A client without the authority's certificate cannot connect; the API runs with `verify-full` |
| Streaming | A chat answer arrives piece by piece through the proxy; an answer of 55 s is not cut |
| Client address | A forged `X-Forwarded-For` from a client is not believed; lockout counts the real address |
| Logs | No query string in the proxy's access log or error log; no contract text, token or password in any log (the CI check for the database log, run here) |
| Egress | From inside the API container: the model host on 443 connects; any other host, and any other port, does not. From the database and loader containers: nothing connects |
| DNS | From inside the API, database, worker, loader and embedder containers: a lookup of an outside name fails **and the question never leaves the machine**. A failed lookup alone proves nothing: an outside server may have received the name and answered that it does not exist. So the host's outbound DNS traffic (port 53, UDP and TCP) is captured while a fresh, unique name is looked up in each container: the name must not appear in the capture. Control, in the same capture: the same kind of lookup from `model-gateway` does appear, which shows the capture would have seen a leak. Both results are recorded. The names of the other services resolve; only `model-gateway` resolves the model host |
| Updates | With outbound 443 only (no rule for port 80): the package lists refresh from `https://` sources and a security update installs. Under option C: the same, and nothing but 443 from the office address answers from outside |
| Secrets | No secret in an image, in `docker inspect` of the image, or on disk; the VM reads only its own vault; a second instance cannot |
| Backups | The nightly dump and the store copy of that night exist in Riyadh (and Jeddah when enabled) and cannot be read without the offline key; a full copy of the store exists and is not older than 8 days; the 30-day deletion rule is on the bucket (required before real data). Not part of this line: that an object is really gone after 30 days can only be seen on day 31; it is observed then and recorded, and does not block |
| Restore | Section 8.3, done once before real data: the database restored, and every PDF registered in it found in the restored store with its stored hash |
| Encryption at rest | The volume shows as encrypted in the console (R10: verification is a release gate) |
| Images | The running containers' digests equal the release file; the scan of that release is clean |
| Rollback | A release is rolled back to the previous digests once, on synthetic data |
| Limits | Under a synthetic load (ingestion and chat together) no container is killed for memory and the API still answers |
| Alarms | Each alarm is made to fire once and the e-mail arrives. For the two backup-age alarms: the backup timer is switched off while the machine keeps running, and both alarms fire when their limits pass (the time stamps may be set back for the test, then restored) |
| Bastion | A session opens only from the lead's address and ends by itself |

## 16. Open questions

For the project lead:

1. **Access (section 4):** can the office firewall do IPSec, and does the office have a
   fixed public address? That decides A, B or C.
2. **Name and certificate (section 5.2):** which host name will users type, and does the
   company control the DNS zone for it?
3. **Dependencies, by name:** nginx (proxy and model gateway); Oracle's command-line tool
   on the host; an encryption tool for backups (`age` or `gpg`); a certificate renewal tool
   if the DNS method is chosen.
   **Answered 2026-12-27 (Architect):** nginx, `age` and Oracle's command-line tool on the
   host are accepted. The certificate tool waits for the answer to question 2 (DNS). The
   deployment package is not built yet.
4. **Second region:** file the limit increase for Jeddah, or accept one region of backups
   for the synthetic phase.
5. **Who holds the backup key,** and where the second copy is kept.
6. **OPEN-10:** are 24 hours of possible data loss and one working day of recovery
   acceptable?
7. **Who receives alarm e-mails,** and who acts on them outside working hours (today:
   nobody).

For the Architect (ADR-0016 decisions 4 to 9 were accepted on 2026-12-27, except the access
option and the certificate, which are questions 1 and 2 above; questions 8 to 12 were
answered on 2026-12-27, each answer below its question). The wording of section 6.3
point 6, of section 6.4 and of ADR-0016 decision 8 is accepted; a fact that was not checked
stays marked [U]. The deletion check of section 15 is accepted as written there.

8. **ADR-0010 asks for two API instances.** ADR-0016 proposes one for this deployment. Is
   that accepted as written?
   **Answer:** accepted. One API instance.
9. **OPEN-8 (where original PDFs live):** this plan keeps them on the VM's disk as the
   development setup does, and backs them up. Object Storage as the store is a different
   design.
   **Answer:** accepted for the synthetic phase. To be looked at again before real data.
10. **Model gateway (section 6.3)** instead of Oracle's firewall: accepted with its stated
    limit?
    **Answer:** accepted, with its stated limit.
11. **Logs stay on the VM** in the first stage: accepted?
    **Answer:** accepted.
12. **Lanes for the first load (section 12):** worth building and testing, or load 1,000
    contracts with one lane and wait?
    **Answer:** no lanes. One lane, nothing in parallel; measure first. Section 12 says the
    same.

## 17. Install runbook for the project lead

Written for someone who has not used a cloud console before. Every step says what to do,
what you should see, and when to stop and ask. **Nothing here has been run.** Do the steps
in order; do not skip a "Check". Type no password or key into a chat. Steps marked
**(agent)** are files the implementation agent prepares in the repository after this design
is approved; they do not exist yet.

**Before you start, have ready:** a company e-mail address for the Oracle account; a company
payment card; a phone for the second sign-in factor; the answers to questions 1 to 5 of
section 16; the public address of the place you will administer from.

### Step 1. Create the Oracle account

**Not before the Architect says so.** The region is permanent and the trial credit starts at sign-up.

1. Sign up for Oracle Cloud with the company e-mail. When asked for the **home region**,
   choose **Saudi Arabia Central (Riyadh)**. The home region cannot be changed later.
   **Stop if Riyadh is not offered** and report it: the plan depends on it.
2. Upgrade the account to pay-as-you-go when offered (a free trial has lower limits).
3. Check: you can sign in to the console and the region shown at the top is Riyadh.

### Step 2. Secure the account

1. Turn on multi-factor sign-in for your user (Identity, your profile, security).
2. Do not create API keys for your user.
3. Create a budget of 80 USD a month with an e-mail alert to yourself (Billing, Budgets).
4. Check that these services appear in the console menu in Riyadh: Bastion, Vault, Object
   Storage, Container Registry, Monitoring, Notifications. **Stop if one is missing.**

### Step 3. Make a place for the project

1. Create a compartment named `lease-rag` (Identity, Compartments). Everything below goes
   into it, never into the root compartment.
2. Check: the compartment appears in the list.

### Step 4. Ask for the second region (only if question 4 was answered "yes")

1. Open a limit increase request for a second subscribed region (Governance, Limits, request
   an increase), naming Saudi Arabia West (Jeddah).
2. Go on with the next steps; this can take days. Backups to Jeddah start at step 12.

### Step 5. Network

1. Networking, Virtual cloud networks, **Start VCN wizard**, the option with internet
   connectivity. Name `lease-rag-vcn`, compartment `lease-rag`. The wizard makes a public
   and a private subnet, an internet gateway, a NAT gateway and a service gateway.
2. Create a network security group `lease-rag-vm` in that network. Add **no** rule yet.
3. Which subnet the VM goes into depends on section 4: private for option A, public for
   option C. **Stop here if question 1 is not answered, or if the answer is option B:**
   this runbook has no steps for B (step 8).
4. Check: one VCN, one group, zero rules in the group.

### Step 6. The machine

1. Compute, Instances, Create instance. Name `lease-rag-1`, compartment `lease-rag`.
2. Image: Canonical Ubuntu 24.04. Shape: AMD, `VM.Standard.E4.Flex`, 2 OCPU, 24 GB.
   **Stop if this shape is not offered in Riyadh** and report which ones are.
3. Networking: the subnet from step 5; no public address for option A; the group
   `lease-rag-vm`.
4. SSH keys: let the console generate a key pair and **save the private key file**. Keep it
   on your computer only; never send it to anyone.
5. Boot volume: 100 GB, Balanced.
6. Under "Oracle Cloud Agent", turn on **Bastion** and **Compute Instance Monitoring**.
7. Check: the instance turns green ("Running"). Its page shows 2 OCPU, 24 GB, and the boot
   volume shows as encrypted.

### Step 7. Administration access

1. Identity and Security, Bastion, Create bastion in the VCN's subnet. In the allow-list
   put **only** your own public address followed by `/32`.
2. In the group `lease-rag-vm`, add one ingress rule: TCP 22 from the Bastion's private
   endpoint address (shown on the Bastion's page).
3. Create a **managed SSH session** to `lease-rag-1`, user `ubuntu`, with your public key.
   Copy the SSH command the console shows and run it on your computer, pointing it at your
   private key file.
4. Check: you get a prompt on the machine. Type `exit`. A session ends by itself after at
   most three hours; make a new one each time.

### Step 8. Who may reach the application

Do the one option chosen in section 4.

- **A:** with the office network administrator, create a Site-to-Site VPN (Networking,
  Customer connectivity). Then add an ingress rule to the group: TCP 443 from the office's
  internal address range.
- **C:** add an ingress rule to the group: TCP 443 from the office's public address `/32`,
  and nothing wider.
- **B: stop. There are no steps for it here.** A VPN server of our own needs a public
  entry point, an inbound rule and a key for every user, and none of that is designed
  (section 4). Do not improvise it. Report that B was chosen and wait until its own
  procedure has been written and approved.
- Check, from a phone on mobile data (not the office network): the address does not answer.

### Step 9. Secrets

1. Identity and Security, Vault, Create vault `lease-rag` (leave "virtual private vault"
   **off**; it is expensive). Create one master key in it, protection mode **Software**.
2. Create one secret for each name in section 7.1. For passwords, use the console's
   "generate" option or a password manager; at least 32 random characters; never a word.
   You get the model key from the model provider; paste it straight into the console.
3. Identity, Dynamic groups: create `lease-rag-vm` with a rule matching the instance's ID
   (copy the instance's OCID from its page).
4. Identity, Policies, in compartment `lease-rag`: add the statement of section 7.2 with
   the vault's OCID.
5. Check **(agent script)**: on the machine, the script lists the names of the secrets it
   could read and prints no value.

### Step 10. Install the application **(agent files)**

1. In a Bastion session, run the host setup script. It installs Docker and Oracle's
   command-line tool, rewrites the package sources to `https://` (section 6.4), turns on
   automatic security updates and the host firewall rules.
2. Copy the compose file and the release file to the machine (the session's copy command).
3. Run the start script. It reads the secrets into memory, creates the database on first
   run, runs the migrations, and starts the services.
4. Create the first administrator: the `bootstrap` tool with your e-mail and name. It
   prints a one-time way to set the password; set it in the browser.
5. Check: from the office, the application's address opens the login page with a valid
   certificate and no warning; you can sign in; the development login is **not** offered.

### Step 11. Checks

Run the verification script **(agent)** and go through section 15 with its output, **for
the checks that are possible now**: every line except Backups, Restore and Alarms, which
need steps 12 and 13 first. Each line is "pass" or it is not done. **Do not load any real
contract.** The remaining three lines are step 14.

### Step 12. Backups

1. Object Storage, create bucket `lease-rag-backup-ruh` (private, the default).
2. Add a lifecycle rule: delete objects 30 days after creation. The console asks you to
   allow the Object Storage service to manage objects; accept the policy it proposes.
3. Create the backup key pair on **your own computer** (the agent gives the one command).
   Copy only the **public** key to the machine. Put the private key on two offline media in
   two places. Write down where.
4. Turn on the nightly timer (agent script). The next morning, check: one new object in
   the bucket, and the monitoring number "backup age" is under 24.
5. When step 4's request is granted: subscribe to Jeddah, create `lease-rag-backup-jed`
   there, and add a replication policy from the Riyadh bucket to it.
6. Wait until the first **full** copy of the original PDFs is in the bucket (the first run
   makes one), then do the **restore test (section 8.3) before anything else is done with
   the system.** Record the result.

### Step 13. Alarms

1. Notifications, create a topic `lease-rag-alarms`, add your e-mail, confirm the e-mail
   Oracle sends you.
2. Create the alarms of section 11 (the agent provides the list with exact names).
3. Check: stop the API container for four minutes in a Bastion session; the e-mail arrives;
   start it again.

### Step 14. Final checks

1. Go through the three lines of section 15 left open at step 11: **Backups**, **Restore**
   (the test of step 12, recorded) and **Alarms** (each alarm made to fire once, the two
   backup-age alarms included).
2. Check: every line of section 15 now has a recorded "pass" with its date. The Backups
   line passes when the 30-day deletion rule is on the bucket. That an object is really
   deleted is seen on day 31 at the earliest: write the date of that observation down when
   it is made. It is not a line of section 15 and does not block (Architect, 2026-12-27).
3. **No real contract is loaded before that.** Passing the checks is not enough by itself.
   Three more conditions, all in writing (Architect, 2026-12-31):
   - the CEO approves the use of real contracts on this system, not only the interim password
     login (ADR-0015). Without the acceptance of that login the condition of ADR-0012 stands:
     real contracts need sign-in through Microsoft Entra ID;
   - OPEN-7 is answered;
   - the real virus scan has passed on the machine (F-140).
4. If a line fails, stop and report it; do not go on with the others as if it had passed.

### When something goes wrong

- **Locked out of the machine:** create a new Bastion session. If that fails, the instance's
  page has a console connection; ask before using it.
- **The application does not answer after a release:** put the previous release file back
  and run the start script (section 9.3).
- **The machine is gone:** do these in order.
  1. Steps 6 and 7 for the new machine.
  2. The new machine has a new instance ID, and the dynamic group `lease-rag-vm` still
     names the old one. Edit the group's rule (step 9, item 3): put in the new instance's
     ID and **remove the old one**.
  3. Check **(agent script)**, before any service is started: on the new machine the script
     of step 9, item 5 lists the names of the secrets and prints no value. **Stop if it
     cannot read them**; step 10 would fail.
  4. **Before anything else, write down which backup will be restored:** the names and
     dates of the newest dump, the newest full copy of the original PDFs and every
     increment after it, all made by the lost machine. This is the restore set. The bucket
     deletes each object 30 days after it was made, so a recovery must not wait for weeks.
  5. Step 10. **Do not turn the backup timer on yet.** The new machine starts with an
     empty database and an empty store; a backup taken now would be the newest object in
     the bucket and would hold nothing.
  6. Restore the restore set of item 4, and only that (section 8.3), then run `ANALYZE` on
     the restored database (F-142) before the application starts. Check it as in
     section 8.3: row counts, and every PDF registered in the database present with its
     stored hash. Compare the counts with the numbers recorded when that backup was made,
     so that the check is against the lost machine's data and not against itself.
  7. Only now copy the backup public key to the machine and turn the timer on (step 12,
     items 3 and 4). The first run makes a full copy of the store. Check the next morning
     that the new dump is about as large as the one that was restored.
  8. Step 11 and step 14. If the machine's address changed, the name users type and the
     rules of step 8 must point to the new one.
- **A secret may have leaked:** create a new version of that secret in the vault, follow the
  rotation procedure for it (section 7.3), and record the date. For the model key, revoke
  it at the provider first.
- **A bill higher than expected:** the budget alert tells you; look at Billing, Cost
  analysis, grouped by service. A virtual private vault, a Network Firewall or a second
  running instance are the usual causes; this plan uses none of them.

## 18. What this plan does not do

- It creates nothing. No account, resource, image or file other than this document and the
  ADR.
- It does not decide OPEN-7 (regulation and residency), OPEN-8 (where PDFs live) or OPEN-10
  (retention and recovery targets).
- No second instance, no staging environment, no automatic deployment from GitHub: releases
  are run by hand from the runbook.
- No database-level encryption beyond Oracle's volume encryption.
- No sign-in through Microsoft Entra ID (ADR-0012 and ADR-0015 cover that).
- No log shipping, no intrusion detection, no web application firewall.
