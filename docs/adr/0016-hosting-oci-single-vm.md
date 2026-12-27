# 0016 — Hosting: Oracle Cloud Infrastructure in Riyadh, one VM with Docker Compose

| | |
|---|---|
| Status | Accepted for the hosting choice (project lead, 2026-12-24). Decisions 4 to 9 **accepted** by the Architect on 2026-12-27, except two points that wait for the project lead: which access option (decision 5) and the certificate. Nothing is built or verified |
| Date | 2026-12-24 |
| Deciders | Project lead (business decision); Architect (design) |
| Related | OPEN-12; amends [ADR-0010](0010-right-sized-scalability.md) (decision 1, load balancing) for this deployment; [ADR-0003](0003-hosted-models-with-conditions.md), [ADR-0004](0004-mixed-pdfs-sandboxed-stage-a.md), [ADR-0014](0014-chat-model.md), [ADR-0015](0015-interim-password-login-and-user-import.md); OPEN-7, OPEN-8, OPEN-10 |

## Context

OPEN-12 asked where the system runs and which secrets manager it uses. Until it was answered,
TLS, backups, encryption at rest, egress control and delivery were design only
(`docs/security/database-security.md` §13, `docs/devsecops/ci-cd.md` §4). On 2026-12-24 the
project lead decided the hosting. The design that follows from it is in
[`docs/design/deployment-plan.md`](../design/deployment-plan.md).

Nothing has been created. No environment exists, so no control named here is verified
(CLAUDE.md rule 14).

## Decision

Decided by the project lead:

1. **Oracle Cloud Infrastructure, region Saudi Arabia Central (Riyadh), `me-riyadh-1`.**
   Backups are copied to Saudi Arabia West (Jeddah), `me-jeddah-1`.
2. **One virtual machine**, `VM.Standard.E4.Flex` (x86), 2 OCPU, 16 GB memory, 100 GB disk,
   Ubuntu 24.04, running the services with Docker Compose. PostgreSQL runs in a container
   on that machine; no managed database.
3. **Synthetic data at first.** Real contracts stay out until OPEN-7 is answered.

Proposed with the deployment plan and accepted by the Architect on 2026-12-27, with the two
exceptions named under decision 5:

4. **A separate production compose file**, with no development service and no local build.
5. **The application is not public.** Access for office users is one of three compared
   options (office VPN, own VPN server, office address allow-list). Administration is
   through OCI Bastion only. **Not decided yet, waiting for the project lead:** which of
   the three options, and the host name and certificate method (deployment plan, sections
   4 and 5.2). The own VPN server has no install procedure; choosing it stops the
   installation until one is approved.
6. **Secrets live in OCI Vault** and are read by the machine's own identity (an instance
   principal). This answers the second half of OPEN-12.
7. **Egress to the model host is enforced on the machine**, by a pass-through gateway that
   forwards by TLS server name, because Oracle's network rules cannot name a host and
   Oracle's firewall product costs about 2,000 USD a month.
8. **Backups are encrypted on the machine to a key that is not on it**, kept 30 days in
   Object Storage in Riyadh and replicated to Jeddah: a logical dump of the database every
   day, and of the original PDFs a full copy every week with daily increments. A complete
   restore reaches back about 23 days. A restore test, which compares every registered PDF
   with its stored hash, runs before real data and monthly.
9. **Releases deploy images by digest, migrations first**, by hand from a runbook.

## Consequences

- **One API instance.** ADR-0010 decision 1 says at least two instances behind a load
  balancer once hosting is decided. One machine cannot provide that. For this deployment
  the requirement is set aside: the API stays stateless and the proxy is built so that a
  second instance can be added, but there is none. A failure of the machine, or of the
  region's single availability domain, stops the service until it is rebuilt and restored.
  Releases and resizes mean minutes of planned downtime. ADR-0010's "revisit when" for load
  still applies.
- A pay-as-you-go tenancy is limited to one region. The copy to Jeddah needs a limit
  increase first; until then backups are in one region.
- The default compute limit allows a temporary resize to 4 OCPU but not to 8 without a
  request.
- The database is not a managed service: patching, backups and restore are ours.
- Encryption at rest is Oracle's volume encryption. There is no database-level encryption
  (PostgreSQL has none built in). Verification on the real machine is a release gate (R10).
- Whoever can log in to the machine can read every secret the machine can read. The group
  that may open Bastion sessions is kept as small as the group that may know the secrets.
- New software needs approval by name before it is used: a reverse proxy, Oracle's
  command-line tool on the host, a backup encryption tool.
- OPEN-7 is not answered by this decision. Oracle states that data stays in the chosen
  region unless the customer moves it; whether that satisfies a regulation is OPEN-7's
  question. OPEN-8 and OPEN-10 stay open; the plan names what it assumes for each.
- `docs/security/database-security.md` §13 stays "not verified" until the checks of the
  deployment plan, section 15, have been run and recorded.
