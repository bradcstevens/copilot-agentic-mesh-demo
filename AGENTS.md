# Contributing to Agentic Mesh

- Before implementation or review, read the [coding standards](docs/publication.md#coding-standards).
  Use [GLOSSARY.md](GLOSSARY.md) for domain names and read the relevant decisions
  in [docs/adr/](docs/adr/). Track work in this repository's GitHub issues.
- Before committing, stage intended paths and run
  `python3.12 .github/scripts/check-repo.py`. For checker changes, also run
  `python3.12 .github/scripts/check-checkers.py`.
- Before changing CI, authentication, deployment or diagnostic output, read the
  [data and lifecycle contracts](docs/ci.md#data-and-lifecycle-contracts).
  Preserve the distinct integration paths and use OIDC for CI authentication;
  application calls use Entra ID. Deployment requires separate authorization.
- Keep runtime identifiers, deployment endpoints, account details, credentials,
  local paths and internal operating material outside source and public outputs.
  Use role labels or explicit placeholders. Synthetic demo data is described in
  [data/README.md](data/README.md).
- Quiet jobs publish fixed stage results and approved failure categories.
  Capture both child-output streams; publish diagnostics only through the
  schema-validating redacting publisher. Keep raw logs, runtime settings and
  deployment-bound packages out of public artifacts, summaries and PRs.
- Before publication, follow [docs/publication.md](docs/publication.md).
  Public checks explicitly skip the unconfigured private naming rule. An
  authorized maintainer must run the strict privately configured publication
  gate for privately sourced imports and release reviews.
