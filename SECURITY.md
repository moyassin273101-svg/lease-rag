# Security policy

Lease-RAG is a retrieval system over confidential lease contracts. This repository is **public**
and contains design documents, configuration, and (later) source code only.

## This repository contains no real contract data

No real contracts, extracted contract text, or personal data are stored in this repository, its
issues, pull requests, or CI logs. Tests and examples use synthetic data only. If you believe you
have found real contract content or personal data anywhere in this repository or its history,
treat it as a security issue and **report it privately** (below). Do not open a public issue,
do not quote the content, and do not share it further.

## Reporting a vulnerability

Use GitHub **private vulnerability reporting**:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**.
3. Describe the issue, the affected file or component, and steps to reproduce.

Please do **not** report vulnerabilities or suspected data exposure in public issues, pull
requests, or discussions.

The maintainers respond through the private advisory. No response time is promised yet; the
project has no deployed environment.

## Scope

In scope:

- Source code, database migrations, and configuration in this repository (when present).
- The CI workflows and their supply chain (`.github/`), including pinned actions and tools.
- The security design in `docs/` (for example an authorization or row-level-security flaw in the
  documented design).
- Accidentally committed secrets, credentials, contract content, or personal data.

Out of scope:

- Deployed environments: none exist yet.
- Findings in third-party tools or services themselves — report those to their maintainers.
- Social engineering and physical attacks.

## Supported versions

The project is in its design phase; there are no releases yet. Reports apply to the `main` branch.
