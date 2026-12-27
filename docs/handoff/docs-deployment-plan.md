### Deployment plan, design only (OPEN-12) — 2026-12-24
- Branch `docs/deployment-plan` from `main` at cf7f48e. Documents only. **No cloud resource,
  account, image or configuration file was created.**
- New: `docs/design/deployment-plan.md` and `docs/adr/0016-hosting-oci-single-vm.md`.
  OPEN-12 row marked decided (hosting; the secrets manager is proposed); ADR index updated.
- The plan covers: a separate production compose file; reverse proxy (TLS, streaming, client
  address for the lockout, no query strings in logs); three access options compared;
  administration through OCI Bastion; egress to the model host; secrets in OCI Vault;
  encrypted daily backups for 30 days with a copy in Jeddah and a restore test; images by
  digest, migrate first, rollback; monitoring without contract text; the temporary resize
  for the first 1,000 contracts; a monthly cost table; a table of Oracle facts marked
  verified or not; a verification list; an install runbook.
- Oracle facts were read on 2026-12-24 in Oracle's documentation and price list (through a
  research agent; most pages through a summarizing tool, prices and limits in raw text).
  Section 14 marks each one; the unverified ones are named.
- Findings that change the decided picture: (1) a pay-as-you-go tenancy has one region, so
  the copy to Jeddah needs a limit increase first; (2) the default E4 limit is 6 OCPU, so a
  resize to 8 needs a request; (3) Oracle's network rules cannot name a host, and its
  firewall product costs about 2,046 USD a month, so egress is enforced on the machine;
  (4) the model client reads no proxy variables, so the plan uses a pass-through gateway by
  TLS server name instead of a forward proxy; (5) more OCPUs alone do not speed ingestion,
  because one loader works one job at a time: the resize needs ingestion lanes, which are
  not built or tested; (6) ADR-0010 asks for two API instances, one VM gives one.
- Open questions for the lead and the Architect: section 16 of the plan (12 questions).
- Stopped here for review, as asked. Nothing is built from this plan until it is approved.

### Deployment plan, review of pull request 82 — 2026-12-27
- Same branch. Documents only; nothing was created or run on any machine.
- CodeRabbit's five threads, all checked as valid by the Architect, fixed in the plan:
  (1) rotation fetches the secret again into `/run/lease-rag/` and recreates the service
  (section 7.3); (2) original PDFs get a weekly full copy plus daily increments, all kept
  30 days, a complete restore reaches back about 23 days, an alarm fires when the newest
  full copy is older than 8 days, the restore test compares every registered PDF with its
  stored hash, cost table updated (sections 8, 11, 13); (3) option B has no install steps
  and stops the runbook until its own procedure is approved (sections 4, 17); (4) step 11
  runs only the checks possible then, a new step 14 runs the backup, restore and alarm
  checks, no real contract before all pass (sections 15, 17); (5) a replacement machine is
  put into the dynamic group, the old ID removed, and its vault access checked before
  services start (sections 7.2, 17).
- Added from the Architect's review: `img-src 'self' blob:` in the frontend's policy
  (section 5.1); no outside DNS from internal containers (6.3, check in 15); package
  updates over `https://` so that the outbound rule stays 443 only, and the way out under
  option C (new section 6.4).
- ADR-0016 decisions 4 to 9 set to accepted (Architect, 2026-12-27), except the access
  option and the certificate, which wait for the project lead. ADR index and the OPEN-12
  row follow.
- **Open:** the Architect's answers to questions 8 to 12 of section 16 are not written
  into the plan: the executor did not have the message that holds them. The wording of
  section 6.4 and of the DNS point was written without that message and is marked
  proposed or [U] where it rests on an unchecked fact.
- One point for the Architect: the check "a backup is gone after 30 days" can only be seen
  on day 31, so section 15 checks the deletion rule at install and the deletion itself
  then.
- Second CodeRabbit round on that push, four threads, all checked as valid and fixed:
  backup ages are computed by the monitoring timer from time stamps, not sent by the
  backup job, so a stopped job raises its alarm (8.2, 11, 15); the DNS check captures the
  host's outbound DNS traffic with a control lookup, because a failed lookup alone does
  not show that nothing left (6.3, 15); real contracts also need the CEO's written risk
  acceptance of ADR-0015 (15, step 14); on a replacement machine the restore set is
  written down first and the backup timer is turned on only after the restore is checked
  ("The machine is gone").
