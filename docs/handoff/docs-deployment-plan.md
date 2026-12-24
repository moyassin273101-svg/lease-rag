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
