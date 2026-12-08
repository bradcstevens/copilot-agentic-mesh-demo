# Continuous integration and delivery

GitHub Actions workflows for Agentic Mesh. These workflows support the current
demo; the [phase 2 roadmap](roadmap.md#phase-2---evaluate-observe-and-govern)
describes planned agent evaluations, observability, traceability, identity and
governance, not capabilities supplied by CI.

Every workflow signs in with
OpenID Connect and stores no credentials ([ADR 0002](adr/0002-entra-id-for-every-call.md)).

## Data and lifecycle contracts

Each workflow section begins with its boundary contract.

Classify every workflow output before publishing it:

- **Source snapshots**, such as an unpacked Copilot Studio solution, are committed
  through a pull request. They contain no environment identifiers and must pass
  the repository checker and the export scan. CI uses
  `--allow-missing-name-config`: only the name rule is skipped because its
  configuration never goes to GitHub. The implementer before pushing, the
  reviewer, and the operator before any publication must each run the strict
  scan locally with the local name configuration and without that flag.
- **Diagnostics** from Azure deploy runs are uploaded only through the shared
  fail-closed redacting publisher in `scripts/ci-artifacts.py`. It supports only
  the three diagnostic kinds described below and requires run-owned Azure
  inventory. Workflows without that inventory, including Power Platform and
  Microsoft 365 workflows, upload no diagnostics artifacts until the publisher
  is extended for them. Mask runtime settings and do not echo them in job logs.
- **Runtime settings for Power Platform and Microsoft 365**, including their
  connection IDs, environment URLs and app IDs, never belong in commits or
  uploads. Store all settings in scope as explicitly allowlisted GitHub
  environment secrets, never variables, so the runner masks them before its
  first log line; they contain no credentials and authentication remains OIDC.
  Before using additional settings, add their non-credential names to the
  allowlist and store them as environment secrets under
  [ADR 0006](adr/0006-mask-runtime-settings-before-runner-logs.md).
  Review settings generation, logging and publication paths to enforce this
  boundary; an in-step `add-mask` cannot protect rendered step headers.
  Power Platform and Microsoft 365 jobs stream no tool output: identifiers
  returned by tools cannot be masked in advance. Use
  `scripts/ci-private-command.py` to capture both output streams only in memory,
  never logs or artifacts. Publish only fixed status lines and allowlisted
  failure categories; discard unrecognized output. Jobs referencing
  allowlisted settings permit only approved bootstrap actions and literal
  single-wrapper `run` commands. Workflow, job and step environment keys must
  read their same-named allowlisted secrets through explicit block mappings.
  Complete job/step key sets, runner values, inherited workflow run defaults
  and per-action inputs also use explicit allowlists so startup hooks cannot
  bypass the wrapper. Quiet jobs permit no job defaults or containers; steps
  permit no shell/directory overrides or continuation on error.
  Azure follows the same quiet-tool principle under
  [ADR 0008](adr/0008-public-ci-output-boundary.md), using
  `scripts/ci-azure-command.py`. Azure client, tenant and subscription IDs are
  allowlisted `ci` environment secrets; only the validated location remains a
  variable. Tool output and bounded failure stderr stay in restricted private
  capture. No ephemeral endpoint is exempt. Only diagnostic stages may defer
  failure until the final report, after unconditional destruction.
- **Installable packages** are validated before any authorized distribution.
  The Microsoft 365 app package is **never a workflow artifact**: CI publishes
  only its validation stages; the presenter downloads it privately from Studio.
  This approved restriction supersedes the earlier seven-day artifact plan.
  Package validation checks the schema,
  required contents and identity fields against
  [ADR 0003](adr/0003-public-demo-identity.md); required package identity fields
  are not permission to bundle runtime settings or diagnostics.

Every state-changing workflow step must be safe to re-run: use idempotent
operations with stable resource, environment, connection and published-agent
targets across attempts. Artifact names may include the attempt number.
No workflow changes the demo environment unless its ticket explicitly
authorizes that change. Any Azure resources a workflow creates must be
destroyed under the existing cleanup rule:
`azd down --force --purge` for that run's environment under `always()`.

<!-- One section per ticket. Each ticket fills only its own section. -->

## Repository checks

### Public check output boundary

All non-Azure check outputs are public: logs, annotations, summaries and
artifacts. Private identifiers, names, name fingerprints, account addresses,
tenant domains, endpoints, source snippets, tool arguments and local paths
must not enter them, including on failure. Only fixed stage outcomes and
allowlisted finding categories with reviewed relative paths and positive line
numbers may be published. Unknown paths use a fixed redacted-path label.
Unknown diagnostics and exceptions produce a fixed failure, never a fallback
to raw output. No captured output or deployment-bound package is uploaded.

Coverage is deny-by-default. `.github/workflow-registry.json` classifies every
workflow and every job as `quiet-check`, `quiet-wrapper`, `inert`, or
`azure-exempt`. Discovered workflows and jobs must agree exactly with this
registry; missing entries, stale entries and unknown classes fail both working
tree and index checks. Quieting follows the job class, never a workflow filename
or the presence of a runtime setting. Only the reviewed local reusable check
workflow is permitted for a check-call job. Inert jobs retain a literal false
condition. Azure jobs are registered as `quiet-wrapper` and additionally require
the Azure-specific operation and action allowlists under ADR 0008, even without
a runtime-setting reference. No live job uses `azure-exempt`; that class remains
only as a synthetic legacy-fixture context.

The self-test runner recursively discovers `check-ci-*.py` and
`check-front-door-*.py` beneath its scripts directory. Discovery and its suite
registry must agree exactly before fixtures or suites execute. Missing,
unregistered, duplicate or non-regular/symlinked suites fail the run.
Inventory findings identify reviewed relative suite paths; unreviewed names
remain redacted under the public-output boundary, including through the quiet
workflow wrapper.

The producers include repository/index and archive scans, checker fixtures,
regression suites, compilation, Docker, bootstrap, authentication, snapshot
publication and inert acceptance/package scaffolds. Child streams remain
private; inherited interpreter hooks and Git hooks must not add an output path.
Existing Power Platform runtime settings remain same-named environment secrets.
No new runtime setting, privileged PR execution or artifact execution is allowed.

The workflow schema uses explicit block mappings for `jobs`, `steps`, `env`
and permissions; `run` block scalars must equal reviewed literal operations.
The repository-check jobs have only read access, no environment and no OIDC.
Power Platform cleanup retains plain `always()`. The acceptance scaffold stays
inert. Azure execution is a separate boundary.

Verification exercises the actual CLI seams with synthetic GUIDs, account
addresses, tenant domains, endpoints, name-check digest forms and bounded
encoding combinations. It captures both streams and summaries, requires
categories and locations to survive, and demonstrates failure with the source
changes reverted. Private real-input replay uses the current repository and a
deliberately seeded throwaway branch. Evidence consists of stage labels only.
Bootstrap success and failure output and platform-owned metadata require
separate private review; unapproved output blocks readiness.

The quiet bootstrap replaces checkout and Python setup actions. System Python
selects and verifies an already cached Python 3.12, exposed only through a
relative private shim. No toolchain download, PATH export or environment-file
publication occurs; a missing cached version fails closed. Git output is
discarded, authentication is per-command and no credential is persisted.
Each check has a literal operation,
not a caller-supplied command. Native/compiler/build errors and assertion details
are captured; only the repository/export scanners can forward fully admitted
finding records. Child environments preserve package-feed defaults but do not
inherit runner publication files or tokens. Power Platform children receive
only the reviewed tool, federation and snapshot settings, never those files.
The acceptance CLI reports format validity without publishing its input record.
Acceptance and Microsoft 365 live deployment remain inert or absent here;
this boundary does not activate pending deployment work.

For public CI this boundary supersedes package-upload wording above: no real
Microsoft 365 ZIP is retained as a public artifact. Validation may publish only
fixed stage outcomes. Presenter package retrieval remains a private operation.

The `Repository checks` workflow (`.github/workflows/checks.yml`) runs on every
pull request and push to `main`. Deploy workflows can also call it with
`workflow_call`; it takes no inputs or secrets.

Its independent jobs run the repository checker, scan a `git archive HEAD`
snapshot, byte-compile `src/` and `scripts/` with Python 3.12, and build each
service image with Docker without pushing. The build contexts are
`src/mcp-server` and `src/a2a-agent`, each with its own `Dockerfile`.
Build success verifies packaging, not application startup or deployment.

The `Checker self-tests` job runs committed adversarial workflow and export fixtures plus the existing CI redaction, diagnostics and re-run checks.

Each job has only `contents: read`; the workflow never signs in to Microsoft,
requests an identity token or pushes an image. Only the scoped GitHub token is
available to the quiet checkout step. The export scanner recognizes remote action
pins only in real step `uses:` entries
in `.github/workflows/*.yml`, never in scalar contents, comments or inputs.
It also recognizes the Azure quiet uploader's single named public action-source
pin in its reviewed helper, with no exception for other digest constants.
Other digest-like material remains forbidden.

The runner has no local forbidden-name configuration. The repository checker
prints its skipped-rule notice. Only the archive-scan job passes
`--allow-missing-name-config` to the public-export scanner: that flag permits
the same skipped naming rule while every other scan rule still runs.
It is not a publication scan. Without the flag, the scanner still requires local
naming configuration and fails closed if it is absent. Never add that
configuration to GitHub.

## Azure sign-in for GitHub Actions

The `Azure sign-in` workflow (`.github/workflows/azure-login.yml`) runs only
through `workflow_dispatch`, using the GitHub environment `ci`. Prove changes
on the permitted validation branch before merge, then confirm on `main`.
It authenticates independently with
the quiet wrapper's OIDC exchange and `azd auth login --federated-credential-provider github`,
checks the configured identity, and creates no Azure resources.

The user-assigned managed identity is **`id-front-door-ci`**, in the dedicated
resource group **`rg-front-door-ci-identity`**, in `eastus2`. Both carry the
`SecurityControl: Ignore` tag. The `github-ci` federated credential trusts only
the repository's immutable-ID subject for the `ci` environment, from
`https://token.actions.githubusercontent.com`, with audience
`api://AzureADTokenExchange`. Its subject is the repository's OIDC
`sub_claim_prefix` followed by `:environment:ci`, not the name-based repository
subject.

Its two role assignments are at **demo subscription scope**, because azd
creates and deletes ephemeral resource groups:

| Role | Reason and restriction |
| --- | --- |
| Contributor | Provision and remove the resource groups and infrastructure, build images in Azure Container Registry, deploy Container Apps, and purge the ephemeral Foundry account. This role cannot grant access. |
| Role Based Access Control Administrator | Create and delete the role assignments required by `infra/resources.bicep` and its Container App upsert module. An Azure condition (version 2.0) restricts both assignment writes and deletes to **Foundry User** and **AcrPull**; no other roles can be granted. |

Foundry User permits the provisioned principals to use Foundry; AcrPull lets
the Container Apps' managed identities pull their images. No Owner or User
Access Administrator role is assigned. Subscription-wide Contributor is
control-plane access, not an isolation boundary to only CI resources; keep
workflows using `ci` restricted to trusted code.

The `ci` environment contains the non-credential secrets `AZURE_CLIENT_ID`,
`AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`, plus the variable `AZURE_LOCATION`
(`eastus2`). The three legacy identity variables have been restored and coexist
with the secrets; their removal is not complete. Until the secret-reading
workflows merge, `main` still reads those variables. The workflow needs
`contents: read` for its reviewed wrapper and `id-token: write` for OIDC.
The identity and its dedicated resource group are persistent bootstrap
resources, separate from ephemeral environments and their cleanup.

### Identity-setting rollout: add, then remove

1. Add the three same-named identity secrets to `ci`, retaining the legacy
   identity variables. The secrets are already present.
2. Merge the workflows that read the secrets.
3. Require a green deploy/destroy run on `main` that proves the merged secrets
   path. A branch run does not satisfy this gate.
4. Remove the three legacy identity variables only after that main proof and
   separate, explicit operator authorization. Retain `AZURE_LOCATION`.

Keep the restored variables throughout review and the main proof. Premature
removal prevents both deployment and destruction from authenticating while
main still reads variables. Do not infer removal authorization from a merge or
a green run alone.

## Test, deploy and destroy

### Azure public-output boundary contract

Approved 2026-12-06; effective before public CI execution.

1. **Protected data and readers.** Treat all logs, annotations and summaries as
   public. Keep subscription, tenant, client, resource and directory identifiers,
   resource endpoints (including ephemeral ones), email addresses and tenant
   domains private. Environment secrets protect rendered runner headers.
2. **Producers and paths.** Installation, OIDC exchange, both CLI sign-ins,
   configuration, deployment and its nested smoke hooks, diagnostic helpers,
   recording-runner recovery, diagnostic upload and authentication cleanup all
   run behind literal quiet operations. Capture both streams, including timeout
   and failure output, in mode-restricted private staging. Disable CLI telemetry
   and debug publication. Derive run-owned environment names inside the wrapper,
   not in rendered step environments. Do not expose interpreter/shell hooks.
3. **Permitted schema.** Publish fixed `azure <operation>: success|failure`
   lines with bounded exit codes and only `operation`, `configuration`,
   `tool-unavailable`, `timeout`, `interrupted` or `internal` failure categories.
   The summary admits only fixed stage names and the four GitHub step outcomes.
   Only the existing inventory-backed redacting publisher produces diagnostic
   artifacts. Its fixed unavailable receipt is the only missing-inventory output.
   The pinned artifact uploader's streams, summary and output files stay private.
   Reviewed checkout/platform metadata is not deployment data.
4. **Normalization and failure.** No child text is normalized into a log line:
   unknown output is private whole. Validate capacity, region, run context and
   summary outcomes before use. Read capacity from the private event file, not
   a rendered environment value. The checker recognizes Azure jobs by environment,
   tool/helper paths, action paths and identity settings, not just secret reads.
   It allowlists job/step keys, inherited defaults, runner, action inputs,
   environments and literal operations. Require literal `ci`, even when a
   dynamic or mapping environment would resolve to it; job/step labels are
   bounded literal text, never expressions. Unknown future execution forms fail.
5. **Useful output.** Keep fixed stage results, redacted diagnostic artifacts
   with seven-day retention and the cleanup summary. Preserve exact selectors,
   Entra cleanup, all retry/fairness deadlines and the existing result rule.
   Diagnostic failures are reported after destruction; they never skip it.
6. **Exclusions.** No raw tool output, stderr, command arguments, dynamic error
   text, resource names or private capture is published, summarized or cached.
   No direct login/setup action bypasses the wrapper. `always()` clears staging,
   project state and private authentication after the final upload/report.
7. **Verification.** Run the committed Azure privacy probes, workflow fixtures,
   diagnostics and recording-runner invariant suites. Seed fake azd/az stdout
   and stderr with synthetic identifiers, endpoints and unknown forms; inspect
   both streams, summary and annotation channels. Source-reversion probes must
   fail. Dispatch this existing workflow on the proof branch before merge;
   privately review its complete log by category counts, require zero findings,
   a green run and successful cleanup results.

The `Test, deploy and destroy` workflow (`.github/workflows/deploy-destroy.yml`)
runs on qualifying pushes to `main` and on manual dispatch, never on pull requests.

**Decision recorded 2026-12-06:** documentation-only pushes do not deploy and
destroy Azure resources. The push trigger uses `paths-ignore` for root-level
Markdown (`*.md`), `docs/**`, `data/README.md` and
`.github/fixtures/checkers/README.md`. These paths have no deployment consumers.
The last two paths are explicitly listed rather than ignoring Markdown
throughout the repository. New Markdown paths elsewhere still trigger deployment
until their consumers have been reviewed. Any push that also changes a
non-ignored path still deploys; manual dispatch and its inputs are unchanged.

The other `data/*.md` files are **deployment inputs**, not documentation:
`data/credit-policy.md` is selected at `scripts/postdeploy.py:95`, while
`data/catalog.md` and `data/houston-stock.md` are selected at
`scripts/postdeploy.py:117`. All three are opened at `scripts/postdeploy.py:143`
and uploaded for agent file search. Keep these paths out of the ignore list.
No other Markdown or `docs/` file is consumed by application code,
infrastructure, azd hooks, Docker image inputs or deployment workflows.
Repository and export scanners additionally read documentation as audit
subjects; those reads do not make a document a deployment input.

In Actions, select the workflow, choose **Run workflow**, and select `main`.
The command-line equivalent is:

```sh
gh workflow run deploy-destroy.yml --ref main
```

It calls the local reusable repository-checks workflow first. After those checks
pass, the `ci` GitHub environment supplies the Azure sign-in secrets above.
Both Azure CLI and azd use GitHub OpenID Connect. Each run uses an isolated
azd environment named `ci-<run-id>-run` and resource group `rg-ci-<run-id>-run`.
The run ID stays constant across retries; the attempt number is used only
to distinguish diagnostic artifacts. It never loads the demo's azd state.
`AZURE_AI_MODEL_CAPACITY=20` is the smallest tested passing allocation for this
smoke workload; the demo's development default remains unchanged.
Manual dispatch accepts `model_capacity`, a strict decimal integer from **1 to
100**, with default **20**. Push runs use that same default. Validation runs before
Azure changes; blank values, signs, whitespace, fractions and out-of-range values
fail validation. To test a different allocation without changing the workflow:

```sh
gh workflow run deploy-destroy.yml --ref main -f model_capacity=30
```

`azd up --no-prompt` provisions and deploys both images and runs the existing
postdeploy hook: document ingestion, Foundry agent configuration, Logistics agent
card and A2A checks, Order tools checks, and both Foundry agents' Responses checks.
The Activity callback remains warning-only under
[ADR 0005](adr/0005-foundry-agent-service-connector.md).
The hook's `interactive: true` streams its standard input/output; it does not
require a terminal or ask questions. CI closes stdin explicitly and retains
the hook's failing exit status.

To exercise the failure path after a successful deployment:

```sh
gh workflow run deploy-destroy.yml --ref main -f fail_after_deploy=true
```

To exercise cancellation, cancel the run while **Deploy and smoke-test** is
running (`gh run cancel <run-id>`), then inspect **Destroy, purge and verify**.
That separate job uses `always()`, a fresh runner and the same deterministic
environment name, so it does not depend on a cancelled runner saving azd state.
Its condition is unconditional, including when repository checks fail and no
deployment occurs; cleanup of a never-created environment exits successfully
after verifying absence, without issuing a deletion.
It discovers this run's environments from resource-group and deployment
`azd-env-name` tags, accepting only the exact stable name or an older numeric
attempt suffix, such as `ci-<run-id>-run-1`. It also recovers orphaned deleted accounts from their exact
run-owned resource-group and account-name patterns. Other run IDs, untagged
lookalike groups and the demo environment are never deletion targets.
It stops remaining ARM deployments for this run, runs guarded
`azd down --force --purge` for environments with remaining resource groups,
purges any remaining soft-deleted Foundry account
belonging to this resource group, and checks that the resource group, tagged
groups and soft-deleted accounts are absent on two consecutive reads.
If a partial deployment prevents azd from finding every resource, cleanup also
deletes the remaining resource group after checking its environment tag.
Any discovery, ownership-read, cancellation, azd, deletion, purge or verification
error still fails the cleanup job, even if later recovery removes the resources.
Errors do not skip the next independent exact recovery step. Environment
discovery reads resource groups, deployments and deleted accounts independently
and repeats once; the stable environment is always attempted, and a failure in
one environment does not skip the others. A failed azd discovery guard refuses
azd but still reaches exact group deletion, account purge and absence checks.
Recovery uses the shared elapsed-time deadline below, not per-environment
retry loops. Fallback deletion issues at most three asynchronous delete commands;
each command's five-minute cap is further limited by its remaining fair share.
An unreadable account record does not prevent other exactly scoped accounts
from being purged. Only two consecutive complete absence reads establish
absence; remaining resources, incomplete verification or any earlier error
keep the final result red.

**Isolation decision recorded 2026-12-06:** the `-run` delimiter terminates the
numeric run ID in every environment-derived name and ownership pattern.
Thus `ci-123-run` is not a substring of either `ci-1234-run` or `ci-1230-run`.
Artifact names remain `<kind>-<run-id>-<attempt>` and are scoped by Actions to
the current run; they are not environment discovery hints.
The pinned azd version's
[completed-deployment discovery](https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/deployment_manager.go#L79-L158)
considers only succeeded/failed deployments and can fall back to
`strings.Contains(deployment.Name, hint)` even when an environment tag differs.
Its destroy path
[takes the first result and derives resource groups from it](https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/provisioning/bicep/bicep_provider.go#L1281-L1299);
[Foundry account purge follows those derived accounts](https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/provisioning/bicep/bicep_provider.go#L1928-L1949).

Before calling azd down, cleanup checks every completed deployment that azd
could select by an exact environment tag or substring hint. At least one must
exist, and each must have the exact environment tag and an anchored name equal
to that environment or that environment plus a numeric deployment suffix.
If any candidate is non-exact, or none exists after cancellation, azd down is
not invoked. Cleanup instead uses the existing exact-group deletion and
group-scoped account purge. It rechecks the group's exact ownership tag before
deletion; an existing untagged group fails closed and needs operator ownership
verification before a retry. Undelimited legacy environment contexts are
rejected rather than passed to azd. These rules do not rely on tagging timing
or on another run being absent.

Cleanup errors fail the cleanup
job visibly, even when the overall run is already cancelled. Never force-cancel
cleanup; a runner outage, lost Azure authorization or a force cancellation can
still require operator recovery. There is no scheduled cleanup.
**Decision recorded 2026-12-06:** the concurrency group
`ephemeral-azure-${{ github.ref }}`, with `cancel-in-progress: false`, serializes
runs on the same ref without cancelling an earlier cleanup. Different refs can
deploy and destroy concurrently because resource and artifact selectors are
run-owned. GitHub keeps only one pending run per group; a newer pending run can
still replace an older pending run on the same ref.

Each default CI run deploys `gpt-5-mini` with `GlobalStandard` capacity **20**.
A read-only quota check on **2026-12-06 at 20:41 UTC**, using the `ci`
environment's subscription and `eastus2` location, reported **2,000** capacity
units of `OpenAI.GlobalStandard.gpt-5-mini` quota and **320** allocated.
The remaining **1,680** units fit **84 additional parallel CI runs** at capacity
20 (`floor((2000 - 320) / 20)`). This is a point-in-time quota headroom
calculation, not an enforced concurrency limit or a regional capacity guarantee.
Existing allocations are already included in the 320; other deployments and
manual capacity overrides change the headroom. Recheck with
`az cognitiveservices usage list --location eastus2` in the CI subscription
before increasing parallel load.

### Cleanup deadline and fairness

**Budget decision recorded 2026-12-06:** `scripts/ci-cleanup.py` starts one
monotonic deadline from the destroy step's **60-minute (3,600-second)** budget.
All phase boundaries derive from that same start; retries never reset it.
Keep the script's default budget and the workflow's destroy-step timeout in
agreement.

| Allocation | Arithmetic and boundary from process start |
| --- | --- |
| Discovery | At most `3600 / 30 = 120` seconds. Six independent reads (three sources, twice) divide the remaining discovery time among remaining reads. |
| Recovery cutoff | `3600 - 300 - 60 = 3240` seconds, or minute 54. After the full discovery allowance, `3240 - 120 = 3120` seconds remain for recovery. |
| Final verification reserve | `3600 / 12 = 300` seconds, minutes 54–59. Verification can start earlier if recovery finishes. |
| Report and exit reserve | `3600 / 60 = 60` seconds, minutes 59–60. No Azure command consumes this reserve. |

Recovery makes round-robin passes over all discovered owned environments.
Every environment receives a first pass before any receives a retry; there is
no nested cancellation, purge or verification retry loop. At each visit, its
time share is the remaining recovery time divided by the remaining environments
in that pass. The share's cumulative phase boundaries are **10%** for
cancellation, **70%** for guarded azd destruction, **80%** for exact fallback
deletion, **90%** for account purge and **100%** for interim verification.
Unused earlier phase time remains available to later phases.

Each pass attempts a cancellation or purge target at most once, deduplicating
deployment scopes/names and account IDs. Multiple targets in a phase divide
its remaining time. azd down is attempted at most once per environment; later
passes use direct exact recovery. Fallback uses `az group delete --no-wait`
so waiting for one server-side deletion cannot block the next environment.
Every command timeout is the smaller of its normal cap and its remaining
phase allocation, except azd down, which may use its entire remaining **70%**
phase allocation for both deletion and purge. The former 1,800-second cap
interrupted a measured 27-minute-2-second group deletion followed by in-flight
Foundry purge that completed about 31 minutes 20 seconds after azd started.
For one environment after the full 120-second discovery and 20-second
preparation allowances, the unchanged phase boundary permits up to
`(3240 - 120 - 20) × 0.7 = 2170` seconds (36 minutes 10 seconds), less
cancellation and context-initialization time. This covers the measured path
with nearly five minutes of headroom without borrowing fallback, purge,
interim-verification, final-verification or report time. Multiple environments
still divide the remaining recovery time; genuinely slow azd calls still time
out at their own phase boundary and leave cleanup red. Other command caps
are unchanged. Between complete passes the wait is
`min(15 seconds, recovery time remaining / (pending environments + 1))`.
No new recovery pass starts with less than one second left before the cutoff.

A `finally` block always runs **two final round-robin verification passes**
before the report reserve. Remaining verification time is divided among the
remaining environment visits, then among four independent reads: exact group
existence, exact-tag group inventory, group-scoped soft-deleted accounts, and
exact-tag active ARM deployments. Final verification performs no mutations.
Only complete empty reads establish absence; active provisioning, remaining
resources, incomplete verification or any earlier error leave cleanup red.

**Result rule confirmed 2026-12-06:** cleanup is red when anything owned remains
or any error occurred on the destroy path, including an error followed by
successful recovery. It is green only when every step succeeded and verification
found nothing owned. The shared `command` runner records every non-zero exit or
exception before control can reach a recovery decision, including setup
commands. All subprocess launches live inside that runner; the synthetic suite
checks this boundary and rejects bypasses or alternate process APIs.

Local context initialization first reads `azd env list --output json` and
selects the exact owned name only if present; otherwise it creates that exact
context. A successfully detected missing context needs no failing selection
command. Any failed inventory, selection, creation or setting command is an
error, even when later exact fallback recovery succeeds. Initialization after
pre-deploy cleanup also checks the sticky result before permitting deployment.

Injected-clock tests advance by each failing command's actual timeout and each
requested retry wait, with no real sleeps or Azure calls. They cover 21 owned
environments with persistent cancellation, purge or verification timeouts, one
slow target among healthy targets, and a 60-second synthetic budget that expires
during recovery. Each case proves first-pass fairness, final verification of
every target, a preserved report reserve, exclusion of other runs and a red
result when work remains or absence cannot be verified.

`check_combined_stage_fairness` in the re-run suite gives the first of 13 owned
environments 20 active deployments and 20 deleted accounts. Its cancellation,
azd destruction, fallback deletion, purge and all four verification reads consume
their actual timeout allocations. At both 3,600-second and 60-second synthetic
budgets, all 12 healthy environments must actually lose their groups and deleted
accounts, while the failing environment remains red and other runs stay intact.
Removing the per-environment time shares makes this test fail: the first target
uses the recovery window and leaves healthy groups behind.

Additional clock cases require all six slow discovery reads within 120 seconds
and advance time between commands to detect recovery spinning past its cutoff.
Mutation checks reject removal of round-robin scheduling, environment/phase/
cancellation/purge shares, discovery and verification allocations, command and
wait clamps, recovery/verification/report boundaries, either final pass and
asynchronous deletion. The clocks and CLI boundaries are synthetic; these are
not live Azure concurrency results.

Every synthetic cleanup invocation now uses the same CLI call recorder, including
the existing isolation, recovery, deadline and asynchronous-deletion cases.
Each record contains the operation, target, phase, start/end clock times and
supplied timeout. Every recovery call must fit before the verification reserve
and inside its environment's current-round fair share; discovery reads share their
120-second window. Final verification calls instead fit before the report
reserve, within the remaining verification visits. Post-cleanup local context
initialization also cannot consume the report reserve.

The shared assertions require an actual call for every discovered owned target
before any target retries, no repeated mutation within an environment visit,
two final visits with all four independent reads before the deadline, unchanged
foreign resources, and exactly the result rule above. The fake subprocess runner
records injected exceptions and non-zero exits; malformed-response injections
have their own explicit failure ledger. The oracle never reads production error
messages or production status. Remaining ownership is checked against the
independent fake Azure state.

The slow-initialization replay has 47 owned environments: every context-selection
attempt consumes its supplied timeout and fails. All owned groups and accounts
must still be recovered, with a red result. In addition, seed `801206` generates
48 reproducible runs with 0–63 owned targets, 60/600/3,600-second budgets, varied
latencies, and successful, transient, persistent and slow operations. Those
operations include each initialization command, discovery, cancellation, azd
destruction, direct deletion, purge and verification. Every call uses the same
invariant assertions; generated runs do not have a separate, weaker oracle.
Removing a timeout clamp at initialization (including select/new/set),
discovery, deletion, purge or verification must fail these assertions.

The command matrix injects a non-zero exit, a runtime exception, an OS exception
and a timeout at each of all 15 command types, including local inventory,
selection, creation/settings and group-scoped cancellation. Operations complete
before the synthetic acknowledgement fails: every owned resource is recovered,
so no leftover can mask a swallowed error. Every one of these 60 cases must end
red. Separate silent non-deletion cases report success while a group deletion
remains pending or an account purge does nothing. With no injected error, these
cases must stay red solely because an owned resource remains.

### Retrying jobs

[GitHub keeps the run ID but increments the attempt number on a retry](https://docs.github.com/en/actions/reference/workflows-and-actions/variables).
[Unselected jobs retain their earlier outputs; dependent jobs rerun with selected failed jobs](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs).
No cleanup target depends on those outputs or the attempt number:

| Retry path | Cleanup and redeployment behavior |
| --- | --- |
| Cleanup job only | Discovers and destroys the same run's remaining environments, including older attempt-suffixed names. An already-clean retry only verifies absence. |
| All jobs | Before `azd up`, finishes cleanup of this run's leftovers, then deploys a fresh copy under the same stable name. Cleanup runs again afterwards. |
| Failed jobs after deployment failure | The retried deployment performs the same pre-deploy cleanup before reusing the name; its dependent cleanup job then destroys the new copy. |

The repository-checks workflow runs a synthetic check of all three paths,
including multiple attempt environments and exclusion of other runs. Its
destroy boundary replays azd's exact-tag/substring selection and covers run
IDs 123, 1234 and 1230, cancellation before deployment or group tagging,
an earlier attempt, and foreign or untagged substring candidates.
Fault injection covers each discovery source, ownership reads, cancellation,
the guard, azd initialization and destruction, fallback deletion, purge and
verification. Single failures still remove exactly owned resources while
preserving other runs. Persistent deletion, purge, verification and malformed
inventory failures stay red without skipping other recoverable environments
or accounts.
If cleanup cannot complete, the pre-deploy gate fails rather than deploying
over leftovers. Cleanup still verifies absence twice when no deletion is needed.

### Diagnosing a Logistics agent timeout

The first capacity-1 deployment's job log and smoke output established read
timeouts, but not their cause. A later capacity-1 run preserved model-request
console logs before destruction: **11 HTTP 429 responses**, followed by SDK retry
waits of **44–58 seconds**, while required Logistics agent checks timed out.
These responses and retry waits, together with the capacity-only comparison
below, establish model throttling as the cause of those timeouts.

A second capacity-1 run reproduced the timeout with six HTTP 429 responses.
A comparison at capacity **20** on that same commit, with application code and
smoke checks unchanged, passed all seven required checks, including all four
Logistics agent checks.
Captured console diagnostics contained **seven HTTP 200 responses, zero HTTP
429 responses and no retry waits**. Capacity 20 is the smallest tested passing
allocation, not proof that lower untested values would fail or that a larger
workload cannot throttle.

The Logistics check sends three sequential blocking requests, each with a
120-second read timeout. The outer 300-second retry budget covers the whole
check, restarts earlier requests on retry, and is checked between attempts,
not during an in-flight request. It is not a hard five-minute wall-clock limit.
The Logistics agent uses `FoundryChatClient` with delivery tools; one request
can require multiple model exchanges. The application does not explicitly set
model-output, SDK retry or SDK timeout limits, or record per-request model usage.

Capacity 1 is approximately 1,000 tokens per minute for this deployment.
The failing run's metrics recorded 4,778 processed prompt tokens and 4,579
generated tokens over the run window. These are aggregate measurements, not
per-request input/output/reasoning token counts or a precise peak-rate measurement.
Quota availability is not evidence that the allocated request rate is adequate.
[Azure rate limiting uses an estimated token budget, not just billed token usage](https://learn.microsoft.com/azure/foundry/openai/how-to/quota#understanding-rate-limits).
Use model-request evidence to diagnose later timeouts; do not raise timeouts
to hide throttling.

After account purge, read-only queries for the original request and token
metrics returned resource-not-found. The cleanup job now captures and uploads
**pre-destroy diagnostics before calling azd down**, under `always()`:

- Both run-owned Container Apps' recent console and system logs, tail **300**
  per log. Both use JSON-lines format; console logs use the latest revision and
  one replica. Both pass through the same
  normalizing, fail-closed redacting publisher. The infrastructure keeps one
  replica per app.
- The model deployment's numeric capacity and one-minute request metrics: total
  requests, requests split by status, an explicit **429** series, and processed
  prompt/generated completion token usage. Every query filters to this run's
  model deployment.
- The window from GitHub's original run creation time through capture time,
  including earlier attempts of the same run. Empty metric series are not proof
  of zero requests or zero throttling: metrics can lag ingestion.

Metric output uses an allowlist: metric name, aggregation, time bucket and
finite numeric value only. HTTP status series use numeric status suffixes in
the metric name, such as `AzureOpenAIRequests.HTTP429`. Resource IDs, names,
endpoints, arbitrary dimensions and service error text are never emitted from
metric responses. The parser reads Azure's `statuscode` dimension name
case-insensitively and requires a valid HTTP status on every by-status series.
Unrecognized response shapes fail capture rather than silently dropping data;
recognized empty series and null time buckets remain valid ingestion-lag cases.

**Every artifact uses one publishing function** in `scripts/ci-artifacts.py`:
smoke output, provisioning failures and pre-destroy diagnostics. Capture writes
only to the private, ignored `ci-private/` directory, outside either image's build
context; these files are never uploaded. After `azd up`, the deploy job lists its
run-owned resource groups and their resources. Cleanup builds the same full
inventory before destruction, including this run's earlier attempt-suffixed
groups. The publisher always supplies this inventory to the shared redactor.

`scripts/ci-diagnostic-schema.py` defines the source-specific publication boundary.
System events accept only the observed scalar fields (`TimeStamp`, `Type`,
`ContainerAppName`, `RevisionName`, `ReplicaName`, `Msg`, `Reason`, `EventSource`,
`Count`); the three app/revision/replica identity fields are excluded even when
their values are absent from inventory. Console events accept only `TimeStamp`
and scalar `Log`. CLI connection records may have an unzoned ISO timestamp;
normalization preserves that fact rather than inventing a timezone.
Azure system events also emit Go-style UTC timestamps,
`YYYY-MM-DD HH:MM:SS[.fraction] +0000 UTC`, with up to nine fractional digits.
The shared event parser recognizes that exact form and normalizes it to ISO
UTC at Python's microsecond precision before publication; unknown clock forms
still fail capture.
Provisioning diagnostics use `deploy-failures.py --json`:
only validated scalar report messages are retained, and structured Azure errors
accept only `error`, `code`, `message`, `target`, `status` and recursive `details`.
Provisioning operations must be an array of recognized operation objects with
typed properties and a known provisioning state. Every operation is validated
before filtering for failures, including successful and pending operations.
Unknown collection shapes, fields, nested values, states or operation kinds
make capture unavailable rather than reporting no failures. Known pending
operations return the non-success in-progress outcome.
Resource discovery and auxiliary identity reads also require the expected
collection/object types and nonempty identifying fields before filtering.
Malformed discovery cannot be treated as an empty resource inventory.
Metric responses allow only the known Azure metadata, status/model dimensions
and timestamp/total bucket fields; metadata is excluded from publication.
All retained strings are validated and canonicalized before redaction.
Unknown keys, unexpected nested values, duplicate keys, non-JSON source lines,
invalid scalar types or lines over **8 KiB** fail capture or publication.
Empty or whitespace-only console/system streams also fail capture; they are not
silently treated as evidence that no events exist.
Each source is limited to **16 MiB**. Smoke output remains bounded scalar text,
with the same normalization and identity redaction.

**Azure diagnostic-read boundary:** Azure job logs are public-safe. On a failed
diagnostic read, the shared reader writes the command's raw stderr only to
restricted private staging, capped at **2,048 bytes per
logical read across both attempts**. Successful reads do not print their
stderr; unexpected stderr from a log-stream read makes that read fail.
Provisioning, capture and inventory use this reader. Their stdout remains
private input to the fail-closed publisher. The workflow never redirects
failure stderr into that input, an artifact or the step summary. Validation
failures report their reason only to private capture, without copying response
payloads to the public report. These rules do not change the separate Power
Platform and Microsoft 365 quiet-output boundary.

GitHub run discovery requests only `created_at` with `--jq`; structured Azure
reads use `--query` to select the fields their parser consumes, including
nested provisioning targets and metric dimensions/buckets. Unused Azure
metadata is excluded at the source, not accepted as arbitrary published text.
Container App log streams do not support that projection; every JSON line
still passes the strict event schema. Structured transport JSON has a separate
**256 KiB** response limit, not the event-line limit. Read-only measurements
found **38 bytes** for projected run metadata, **24,969 bytes** for projected
subscription deployment history, **1,673 bytes** for provisioning operations
and **6,960 bytes** for a one-hour status-metric response. The response budget
therefore leaves more than tenfold headroom over the largest measured response.
Observed app-event lines were under **512 bytes**, leaving at least sixteenfold
headroom within the unchanged **8 KiB** event limit; a **300-line** stream at
that maximum also fits comfortably within the unchanged **16 MiB** source limit.
Compact multi-record JSON may exceed 8 KiB; individual retained event fields
and publication lines may not.

Each command attempt has at most **20 seconds**, within the existing overall
**45-second** provisioning/inventory or **150-second** capture deadline.
A timeout or recognized transient transport/service error gets one retry after
one second, only when that deadline permits the wait. Permanent errors and
schema failures are not retried. Exhaustion fails capture; it never postpones
destruction beyond the existing step budgets. Verify these boundaries with
the diagnostic and publisher regression suites, then a branch-dispatched
deploy/destroy run: all four diagnostic outcomes must succeed, both apps'
system events and status-labelled metric records must be in the redacted
artifact, and cleanup must independently verify absence.

**Diagnostic publication threat model:** an identifier must not remain readable
after a reader decodes it by eye. Supported encodings are JSON escapes,
case-insensitive percent-encoding, and HTML entities: named, decimal and
hexadecimal, with or without a semicolon. Single, double and mixed encodings
use the same decoder. Binary-to-text encodings, such as base64 and hex dumps,
are out of scope because they do not show an identifier to a reader.

Normalization applies those three decoders and removes ANSI sequences for at
most **four rounds**, including the round that confirms the text is unchanged.
If the fourth round still changes the text, capture/publication fails closed;
it never publishes partially decoded text. Ordinary ampersands and percent
characters that are not supported escapes remain readable, including query
strings and percentages. Only after reaching the fixed point is every character
outside printable ASCII (plus tab) replaced with the fixed `::` placeholder.
Even one opaque character then triggers whole-run redaction, including an HTML
entity that expands to a Unicode double-colon symbol. Embedded CR/LF characters
receive the same placeholder;
JSON-lines and smoke-line separators are framing, not retained message text.
Matching is case-insensitive in this canonical text. The
redactor removes inventory names with their unique suffixes, revision suffixes,
complete ARM paths, GUIDs even next to word characters, email addresses, Container
App FQDNs, endpoint hosts and IPv4/IPv6 addresses. Address handling includes full,
compressed and mapped IPv6, the unspecified `::` address, zone IDs, bracketed
addresses and ports. Addresses are removed from colon-delimited, key/value,
URL and JSON-string message text in every source, including smoke output;
unsupported metric value strings fail capture instead of being retained.
Address redaction does not depend on recognizing a valid IP address. It removes
the entire maximal hexadecimal/digit/colon/dot/percent run, including adjacent
brackets, when the run has at least two colons or three dots. Hexadecimal prefixes
and suffixes are removed with the run. The rest of a non-allowlisted token,
including zone IDs and adjacent brackets/ports, is removed even when decoding
consumed the original percent boundary. Only two whole-run forms are allowlisted:
valid 24-hour `HH:MM:SS` clocks and the same clocks with one to seven
fractional-second digits.
These preserve the time portions of source timestamps. Extra colons, brackets,
prefixes or suffixes prevent that exception; unknown address-like runs are
redacted even when no IP parser would recognize them.
Artifacts contain normalized, redacted values, never the encoded
source. Canonical strings are serialized before a single final redactor call.
The publisher writes exactly that call's ASCII bytes; no subsequent schema pass,
decoding, unescaping, serialization or text joining can change them.
All rules match the same input; overlapping matches merge before replacement
so one rule cannot hide another identity. Inventory contents
are never logged or uploaded.

Publishing fails closed: unavailable, empty or invalid inventory, or unreadable
source output, leaves **only a fixed message saying redaction was skipped**.
No partially redacted source is uploaded. Safe placeholders are written before
inventory calls and replaced atomically only after successful redaction.

Discovery requires this run's generated names and environment tags; unrelated
groups, apps and accounts are not captured. The collector makes only read calls,
limits each command to 20 seconds and the overall capture reads to 150 seconds,
retains only schema-valid partial log events on timeout, and attempts remaining
reads after a failed command. Malformed partial logs fail capture; raw partial
metric responses are discarded. Provisioning diagnostic reads have a separate
45-second overall budget and 20-second command limits. Inventory
reads have a separate 45-second overall budget and 20-second command limits.
A never-created environment cleans up successfully; without inventory its
artifacts contain only the fixed redaction-skipped message.
Run metadata access uses `actions: read` only in the cleanup job.

Capture, artifact publishing and upload have three-, one- and two-minute step
limits and `continue-on-error: true`. Destruction still runs under its own
`always()` if any fails; capture/redaction/upload outcomes appear in the summary,
with an explicit error for incomplete diagnostics. Every cleanup step has an
explicit step timeout. The **90-minute cleanup job** reserves:

| Phase | Maximum minutes |
| --- | ---: |
| Checkout, Python setup, azd setup, Azure sign-in, cleanup context | 5 × 2 = 10 |
| Provisioning diagnostics, pre-destroy capture, redaction, upload | 1 + 3 + 1 + 2 = 7 |
| Destroy, purge and verify | 60 |
| Failure artifact upload and final report | 2 + 1 = 3 |
| Action post-hooks, cancellation handling and runner overhead margin | 10 |
| Total | 90 |

Thus all pre-destroy step budgets sum to **17 minutes**; **17 + 60 + 3 = 80**
leaves ten minutes of margin. The destruction allowance exceeds the previously
observed roughly 30-minute destruction. A step timeout fails that step, leaving
the reserved time for destruction under plain `always()` on a fresh cleanup
runner; diagnostics cannot consume the destruction allowance.

[GitHub cancels a job when its job timeout expires](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idtimeout-minutes).
The [runner re-evaluates remaining step conditions on cancellation](https://github.com/actions/runner/blob/main/src/Runner.Worker/StepsRunner.cs),
so `always()` steps can still start, but
[the server forcibly terminates cancelled work after its cancellation grace period](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation).
The [runner also kills a worker that exceeds that cancellation timeout](https://github.com/actions/runner/blob/main/src/Runner.Listener/JobDispatcher.cs).
The documented five-minute grace period is not a destruction budget.
This workflow therefore bounds
each preceding step and reserves destruction time **before** the job deadline;
it never relies on post-timeout `always()` execution. Runner loss, force
cancellation or platform delays beyond the margin can still require operator
recovery; no workflow can guarantee execution after its runner is terminated.
After destruction has been attempted, the unconditional report step fails the
cleanup job if provisioning capture, pre-destroy capture, redaction or artifact
upload did not succeed.
Incomplete diagnostics therefore fail the run rather than leaving it green;
they never gate or skip destruction. Never disable cleanup for evidence retention.

Endpoint-redacted smoke output is retained for every deployment, so a later
cleanup failure cannot lose it. Failed deployments or cleanup jobs also retain
the output of `scripts/deploy-failures.py`. Pre-destroy diagnostics are retained
for every cleanup attempt, including failures and cancellations, and uploaded
before destruction. These are the only **three artifact types**, retained for
seven days; cleanup output stays in the job log and summary.
Diagnostics unavailable before provisioning
are reported as such.
No setup file, azd state or generated endpoint file is uploaded.
For cancellation, smoke output is best-effort on the cancelled runner;
provisioning diagnostics and cleanup verification run independently.

Allow roughly 20–40 minutes for checks, provisioning, builds and smoke checks,
plus deletion time; these are planning estimates, not measured CI timings.
Deployment has a 60-minute job limit; cleanup has 90 minutes including diagnostic
capture/upload. Azure bills the temporary
Container Apps, registry builds/storage, log ingestion and Foundry model/file-search
usage until deletion. Capacity 20 is a quota setting, not a spending limit.
Charges depend on duration, usage, region and subscription pricing; deletion
stops ongoing resource charges but does not refund usage already incurred.

## Entra agent identity cleanup boundary contract

**Operator-approved on 2026-12-06.** The one-time completed-run soft deletion
under the operator's sign-in and the CI read grants `AgentIdentity.Read.All`
and `AgentIdentityBlueprint.Read.All` are approved, including admin consent.
For routine cleanup, attempt Foundry agent deletion first, before `azd down`,
under a strict non-blocking budget; verify directory absence after destruction.
If branch evidence shows that Foundry leaves directory objects, the Graph
fallback and its `Application.ReadWrite.OwnedBy` and
`AgentIdentity.DeleteRestore.All` grants are pre-approved. Record every actual
grant by date and permission name only. Retain tombstones for 30 days; no
permanent deletion, new directory role or quota-exhaustion experiment is approved.
Approval is not evidence that a grant or cleanup has been executed.

The README demo teardown uses `scripts/ci-cleanup.py --demo-environment` with
the explicitly selected azd environment. It shares CI's resource-group,
account and project ownership selection and two-agent allowlist, with a
20-second total Foundry-attempt budget. After ownership preflight, a Foundry
failure cannot skip `azd down --force --purge` and remains a failed final result.
This local mode uses the operator's existing Entra sign-in and does not invoke
the CI Graph phase, grant permissions or delete directory objects. CI continues
to use its existing OIDC/run-scoped path and budgets.

### Same-environment Foundry recovery

Account deletion and purge alone have left retained agents after same-environment
recreation. This observation does not establish why retention occurred or promise
a directory-object cascade. Prevention is Foundry-first teardown; recovery is
limited to the demo's two reserved agent names in its configured project.
Do not run concurrent bring-up or teardown operations for one environment.

Postdeploy recognizes only HTTP 409 with service code `conflict` and the exact
workspace-identity-changed/read-current-agent message, optionally followed by
the service's request-ID suffix. It reads the current agent and retries version
creation once. If that same conflict persists, it requires:

- The project endpoint and resource group from this environment's outputs.
- Exact environment ownership tags on the resource group, derived account and
  project, using the same scoped Azure discovery as CI cleanup.
- A timezone-aware project creation timestamp and a complete, nonempty inventory
  of at most 100 agent versions, including drafts, all strictly older than that
  timestamp. The raw page must explicitly report `has_more: false`; an SDK
  continuation token does not establish completeness. The entire timestamp
  second must predate project creation. Missing fields, unknown fields or another
  page are not evidence of staleness.
- An unchanged agent and latest version on an immediate final read.

Only then does it delete that one whole stale agent and recreate its version once.
This removes the retained version history; reconnect back ends after a fresh
deployment as described in the README. It never deletes another agent, project,
account or directory object. All recovery calls share the original operation
deadline, with SDK retries disabled and bounded request timeouts. Ordinary version
creation retries only transport failures and HTTP 408, 429, 500, 502, 503 or 504;
identity conflicts and other service failures no longer consume blind retries.
Refresh and replacement failures stop immediately.

New recovery diagnostics contain fixed stage labels and categories, not service
messages, request IDs, endpoints or ownership records:

| Category | Action |
| --- | --- |
| `foundry-stale-ownership-unverified` | Verify the selected environment's outputs and Azure ownership privately; no stale-agent deletion is authorized. |
| `foundry-stale-age-unverified` | Investigate missing, changed, current or incomplete version evidence privately; no stale-agent deletion is authorized. |
| `foundry-refresh-rejected`, `foundry-version-rejected` | Investigate the service failure privately; it did not authorize stale-agent deletion. |
| `foundry-recovery-timeout` | Stop concurrent operations, verify environment health, then rerun postdeploy. |
| `foundry-recovery-create-failed` | A verified stale-agent delete may have occurred; rerun postdeploy after checking environment health privately. |
| `demo-teardown-ownership-unverified` | Correct the selected environment or ownership evidence before teardown; no deletion was started. |
| `demo-teardown-foundry-incomplete`, `demo-teardown-azure-failed` | Inspect cleanup privately and finish scoped cleanup; do not provision another environment over incomplete teardown. |

### Lifecycle and observed baseline

[Foundry's identity model](https://learn.microsoft.com/azure/foundry/agents/concepts/agent-identity)
documents that creating an agent creates its own agent identity blueprint
(an application) and default agent identity (a specialized service principal).
`scripts/postdeploy.py` creates the Customer Care and Supply Chain agents through
`project.agents.create_version`; a new run therefore leaves two pairs if directory
cleanup does not occur. A retry or partial failure must use discovery, not assume
exactly four objects or require a successful postdeploy hook.

| Foundry operation | Directory lifecycle guarantee and dated evidence |
| --- | --- |
| Create a current-model agent | A unique blueprint and default instance identity are documented as provisioned. On **2026-12-06**, the branch proof completed deployment and smoke checks, but did not inventory directory objects between creation requests. The exact creation point remains **unverified**. |
| Delete a current-model agent | On **2026-12-06**, both Foundry agent-delete requests succeeded in **6.98 seconds**. The subsequent combined destruction path verified absence; agent deletion alone causing directory-pair removal remains **unverified**, and is not promised by the cited page. |
| Delete a project | The page promises removal of the shared blueprint and identity for **legacy** project identities, not the current per-agent pairs. The **2026-12-06** combined proof did not isolate project deletion, so the current-model project cascade remains **unverified**. |
| Delete or purge an account | On **2026-12-06**, Foundry agent deletion followed by Azure destruction/purge and two-read Azure absence succeeded. The CI identity then independently verified **zero active owned run-prefixed identities, zero active blueprints, and zero matching tombstones of either type**, in **1.021 seconds**. This verifies combined cleanup, not which individual operation removed the objects or any quota recovery. |
| Deployment stops before agent creation | On **2026-12-06 (MST)**, infrastructure provisioning succeeded, but image publishing failed before the global postdeploy hook. No `create_version` call ran. Cleanup attempted two unconditional agent deletes in **5.134 seconds**, reported `service`, and later verified zero active or restorable pairs in **1.485 seconds**. This is not evidence that account purge or asynchronous Foundry deletion removed pairs: this deployment never reached their creation. The failed deletes' exact HTTP status remains **unverified**, because the recording runner captured their stderr only in memory and the private job log retained the fixed category, not that stderr. |

Read-only checks on **2026-12-06**, using the operator's Azure CLI sign-in,
confirmed **48 active owned objects: 24 blueprints and 24 agent identities**.
After excluding the active branch run, **44 objects from 11 completed runs**
were eligible for planning: 22 of each type, all independently owner-verified.
Each of the 22 agent identities linked to an eligible blueprint; each blueprint
had one federated credential. No completed-run resource group or soft-deleted
Foundry account remained.

Paginated application and service-principal recycle-bin reads found **zero
completed-run blueprints or agent identities**. They also found 24 matching-name
`ManagedIdentity` service principals: these are a different object class, not
proof that the agent pairs were deleted, and are excluded from this cleanup.
The four active-run objects were excluded before individual object reads.
These counts are a dated observation, not an authorization list.

To establish the unverified lifecycle points, a later, operator-approved,
isolated branch run must privately inventory before agent creation, after the
first creation, after deleting an agent through Foundry, after project deletion,
and after account destruction/purge. Use separate disposable targets if one
deletion removes the next test's prerequisite. At each stage read both active
objects and their tombstones; distinguish a deleted agent version from deleting
the whole agent. Record counts and elapsed stages, not object identifiers.
Always perform Azure destruction even if any observation or Foundry deletion
fails. The design-only investigation dispatched no run and excluded active-run
objects before individual reads.

The approved one-time cleanup on **2026-12-06** subsequently soft-deleted
eligible agent identities and blueprints after individually rechecking their
runs as completed immediately before deletion. It verified their tombstones,
with no active owned objects remaining for those completed runs on two reads.
This refreshed batch included runs that had completed since the earlier design
inventory. One-time deletion counts are recorded only on the private tracker.

The first approved Foundry-first branch proof completed both agent-delete
requests in **7.464 seconds** and verified Azure absence. Independent operator
reads afterwards found **zero active owned run-prefixed objects and zero
matching tombstones**. However, the CI Graph phase failed with the fixed
`service` category before reporting counts; its precise cause remains
**unverified** because that record had no operation-level attribution and raw
private Graph/CLI errors were withheld. Early in-memory Graph token preparation
removes the late-audience-acquisition dependency; it does not prove that
dependency caused the earlier failure. The later **2026-12-06** branch proof
succeeded at automated CI-identity verification, with the timings and absence
observations in the lifecycle table. Individual cascades and quota attribution
remain unverified.

The partial-deployment follow-up compared the production cleanup and creation
paths with the green branch proof: there was no endpoint, agent-name or version
change. Whole-agent deletion uses the documented
[`DELETE /agents/{agent_name}`](https://learn.microsoft.com/rest/api/microsoft-foundry/aiproject#agents),
not version deletion. The deployment's first failure was a remote image-build
blob lookup, before either service image was deployed and before agent creation.
An absent-agent response is reproducible, but its expected status must not be
presented as the lost historical response. No retained request trace can establish
an isolated directory cascade from this run.

The same run's two failed diagnostic reads were the Logistics agent and Order
tools **console** streams; both exhausted their bounded reads without console
records. System events and model metrics were captured. Diagnostics now require
positive evidence of a console source: a discovered revision, its running replica,
and a running container with both `ready` and `started` true. Console reads target
that exact revision, replica and container. No source means a fixed explanation,
not a speculative streaming read; system events and model metrics remain required.
Image names, including provisioning placeholders, never decide applicability.
A placeholder with a ready running replica still requires console capture.
Malformed revision or replica discovery and every actual read failure remain red.
Private discovery metadata is never emitted.

Before any Foundry delete, cleanup now discovers the exact project under its
verified account, then lists agents through the documented current-model API.
Account, project and agent discovery validates raw responses against exact page
and item schemas, without projections that can drop malformed records. Non-JSON,
missing or mistyped fields, unknown shapes and inconsistent page bounds fail
closed. ARM continuations stay on the original HTTPS host and collection path;
agent continuations use validated cursors. Every continuation must be read and
validated before any agent delete, including pages after an empty ARM page.
Only the two fixed hook names that are actually present are deletion targets.
Missing projects and successful empty agent lists need no deletes; a partial
hook creates only the corresponding targets. Every list page uses the same
recording runner, remaining preparation deadline and bounded schema checks.
Pagination never resets the deadline or follows an unverified endpoint. Discovery,
schema and deletion errors remain red even if later Azure and Graph checks find
nothing. These reads share the existing preparation allowance; destruction's
cutoff and verification reserves are unchanged.

### Recommended method and permission boundary

**Approved method: bounded Foundry deletion first, Graph verification after
Azure destruction.** The Foundry attempt must not gate or skip `azd down`.
Its strict timeout is part of the existing destruction step, not an extension.
If branch evidence shows leftovers, use explicit Microsoft Graph soft deletion
after Azure destruction under the pre-approved fallback grants. A directory
permission preflight never gates destruction.

The CI read grants `AgentIdentity.Read.All` and `AgentIdentityBlueprint.Read.All`
were admin-consented and verified on **2026-12-06**. Routine verification uses
the [typed identity list](https://learn.microsoft.com/graph/api/agentidentity-list?view=graph-rest-1.0),
[typed blueprint list](https://learn.microsoft.com/graph/api/agentidentityblueprint-list?view=graph-rest-1.0)
and their typed owner relationships, so it does not require the fallback write
grant or generic directory-read permissions.

Use the stable Graph `v1.0` APIs. The following write permissions are
**conditionally pre-approved**, not granted or activated merely by this table:

| Operation | Proposed application permission and limit |
| --- | --- |
| Discover CI-owned applications/service principals and independently read their owners; delete an owned blueprint with `DELETE /applications/{object-id}` | `Application.ReadWrite.OwnedBy`. The [application delete API](https://learn.microsoft.com/graph/api/application-delete?view=graph-rest-1.0) explicitly supports blueprints. Writes are limited to objects owned by the caller, but this permission also permits creating apps, changing their credentials, and listing applications/service principals tenant-wide. |
| Read agent identity details and its tombstone | `AgentIdentity.Read.All`; read access is tenant-wide. |
| Delete an agent identity with `DELETE /servicePrincipals/{object-id}/microsoft.graph.agentIdentity` | `AgentIdentity.DeleteRestore.All`; deletion/restoration authority is tenant-wide, **not ownership-scoped**. Owner and run restrictions must be enforced by the cleanup code. |
| Read a selected blueprint's tombstone | `AgentIdentityBlueprint.Read.All`; read access is tenant-wide. |

The [ownedObjects](https://learn.microsoft.com/graph/api/serviceprincipal-list-ownedobjects?view=graph-rest-1.0)
and [service-principal owners](https://learn.microsoft.com/graph/api/serviceprincipal-list-owners?view=graph-rest-1.0)
permission tables include `Application.ReadWrite.OwnedBy`.
The [agentIdentity get](https://learn.microsoft.com/graph/api/agentidentity-get?view=graph-rest-1.0),
[agentIdentity delete](https://learn.microsoft.com/graph/api/agentidentity-delete?view=graph-rest-1.0)
and [deleted-item get](https://learn.microsoft.com/graph/api/directory-deleteditems-get?view=graph-rest-1.0)
references define the additional typed operations above. Prove the exact
combination with the CI identity on a branch; an operator-token read is not proof
that app-only authorization works.

There is no documented `AgentIdentity.DeleteRestore.OwnedBy` permission.
Do not infer that `Application.ReadWrite.OwnedBy` alone authorizes the specialized
agent-identity delete API. Its table also lists `AgentIdentity.CreateAsManager`,
but that permission is for acting **as the parent blueprint**, not for an
unrelated CI managed identity that owns the blueprint; do not grant it here.
The separate [typed blueprint delete API](https://learn.microsoft.com/graph/api/agentidentityblueprint-delete?view=graph-rest-1.0)
requires `AgentIdentityBlueprint.DeleteRestore.All`. The recommended generic
application route avoids that additional tenant-wide delete grant.

The [permissions reference](https://learn.microsoft.com/graph/permissions-reference)
requires **admin consent for every proposed application permission**. Read-only
checks initially found the roles available but no API app-role assignments on
the CI identity; the two read grants were subsequently made as recorded above.
Availability is not consent. The operator approved the exact fallback write
grants, including tenant-wide agent deletion, conditional on branch evidence
that Foundry deletion leaves objects. Azure Contributor and the
existing conditional Azure RBAC administrator assignment do not grant Graph
directory access. No new Azure or Entra directory role is proposed.
No automatic escalation to `Application.ReadWrite.All`, `Directory.ReadWrite.All`
or a directory administrator role is permitted.

### Quota and soft deletion

The [Entra service limits](https://learn.microsoft.com/entra/identity/users/directory-service-limits-restrictions)
explicitly include agent identity blueprints and agent identities in directory
limits. The non-admin **user** allowance is 250 resources, shared across resource
types; active and restorable soft-deleted objects count. The Agent ID rows also
describe per-blueprint limits. The
[Agent ID FAQ](https://learn.microsoft.com/entra/agent-id/faq)
exempts Microsoft-owned platforms such as Foundry from the non-Microsoft
platform's 250-identities-per-blueprint cap; that is not an exemption from all
directory quotas. Tenant-wide capacity limits apply separately.

**Unverified for this CI principal:** neither citation establishes how the
non-admin-user creation allowance is charged to a user-assigned managed identity
when Foundry creates objects on its behalf. Ownership alone is not creator
attribution: all 22 inspected completed-run agent identities had a creator app
different from the CI client. Do not claim that 48 owned objects mean 202 slots
remain, or predict a fixed number of deployments before exhaustion.
Resume this investigation with Microsoft confirmation of the accounting actor
and applicable service limit; do not create objects to exhaust a quota.

For the scoped completed-run agent objects, the observed occupancy is
**44 active + 0 restorable = 44**; this excludes the active run and all other
directory types, and is not the principal's complete quota usage. The 24
soft-deleted managed identities remain part of the wider directory inventory;
neither their name nor this query proves who is charged for them.
The approved one-time cleanup moved the selected objects from active to
restorable; it did not demonstrate any quota recovery. Report active and
restorable counts separately on future cleanup verification.

Both proposed delete operations have a documented **30-day recovery period**.
Soft deletion removes active leftovers but does **not** prove immediate quota
recovery. [Permanent deletion](https://learn.microsoft.com/graph/api/directory-deleteditems-delete?view=graph-rest-1.0)
requires broader type-specific write permissions for agent objects. The FAQ
also says blueprint-principal permanent deletion is blocked, despite the
generic API listing that type. Do not promise immediate capacity recovery or
grant purge permissions to CI. Operator decisions on retention, any exceptional
purge and capacity planning are separate from routine soft deletion.

### Selection, ordering and bounded failure

Routine CI directory-identity cleanup belongs in `scripts/ci-cleanup.py`, not the postdeploy hook:
it must cover deployment failure before either agent is configured, cancellation,
cleanup-only retries, earlier attempts, and `--before-deploy`.
The bounded stale Foundry-agent recovery above is separate: it uses the shared
ownership boundary but never performs directory-identity cleanup.

1. Make one best-effort, strictly bounded Foundry agent-deletion attempt before
   `azd down`, using only the verified run-owned project's agents. Failure,
   missing context or timeout never prevents Azure destruction. Keep all
   existing Azure discovery, provisioning-stop, `azd down --force --purge`,
   fallback group deletion, account purge and two-read Azure absence verification.
   Complete those attempts for **every** discovered environment before Graph work.
   Accumulate errors; an Azure error must not suppress the directory phase, and
   a directory error must never gate, skip or postpone Azure destruction.
2. Resolve and verify the CI managed identity from the trusted CI configuration.
   Under OIDC, verify the token's tenant and calling service-principal identity
   against that identity in memory. The operator's sign-in is permitted only
   for the separate one-time procedure; never silently substitute it in CI.
3. Paginate both typed active collections, then filter locally by exact object
   type and literal, case-sensitive prefix
   `ai-ci-<run-id>-`, where the run ID is the already validated decimal
   `GITHUB_RUN_ID`. Require a nonempty suffix. This boundary also covers older
   attempt-suffixed names; a different run's decimal prefix must not match.
   The delimiter-terminated environment `ci-<run-id>-run` produces account
   names beginning `ai-ci-<run-id>-run-`, which match this directory prefix;
   adjacent decimal run IDs do not. Foundry deletion still uses only the
   scheduler's exact discovered environments and verified account names.
   Independently read each candidate's typed owners and require the **same CI
   service principal**, not merely any owner. If the fallback is activated,
   also discover through that principal's `ownedObjects` under the approved
   owned-application permission, and repeat owner checks immediately before
   deletion.
4. For the conditional Graph fallback, delete selected child identities before
   their selected blueprints. Check
   their parent links against the selected blueprint set when available; reject
   conflicting links. Keep partial-run blueprints eligible even if no child
   exists. Enumerate unknown or additional related object types as a fixed
   unsupported-type failure, never expand deletion scope automatically.
5. Re-list both typed active object collections using the run prefix and owner
   checks. In the conditional fallback, also re-list `ownedObjects` and check
   originally selected objects directly so
   ownership changes or disappearing collection entries cannot masquerade as
   deletion. Require two complete consecutive reads showing no selected active
   objects. Read typed deleted collections and report run-prefix-matched
   restorable counts. Those name-based tombstone counts never authorize writes;
   the one-time procedure and fallback additionally verify selected tombstones
   directly by their privately retained keys. An initial empty inventory is valid only after
   both complete absence reads. A delete-time 404 is idempotent only after a
   fresh absence check; 401/403, malformed reads and timeouts are not absence.
6. Preserve any Azure failure and fail cleanup if directory authorization,
   deletion or verification fails, or a candidate remains active. Before deploy,
   any such failure blocks **new provisioning**, never the cleanup attempts.

Keep the existing **90-minute job, 60-minute destroy step, 17-minute pre-destroy
maximum and ten-minute job margin** unchanged. Reserve at most **120 seconds
total at the end of the destroy step** for all directory discovery, calls,
retry waits and verification, with a **20-second maximum per request**, clipped
to the remaining monotonic deadline. It shares the 60-minute allowance; it is
not an extra step or extra margin. The Foundry attempt has a separate maximum
of **20 seconds total across all environments**, including discovery and token
acquisition, within the same step. Each CLI subprocess has a timeout clipped
to that shared deadline. Best-effort Graph token preparation shares this same
20-second envelope while the runner's federated assertion is fresh; keep that
audience token only in memory across destruction. Preparation failure never gates
Foundry deletion or Azure destruction, and verification may attempt token
acquisition again afterwards. No Graph directory API read or write precedes Azure
destruction. It never waits for directory propagation or retries
before Azure destruction. After that bounded attempt, start destruction;
directory work may use only time left after all Azure destruction/verification attempts.
The recording command runner covers preparation, Foundry CLI calls and Graph
HTTP reads. Every error reaches the shared final error record and ends cleanup
red, even if later absence checks pass; recovery still continues. The Graph
adapter captures `curl` output, disables inherited configuration, sends its
bearer header through stdin, requires HTTPS and refuses redirects. Both its
whole-transfer timeout and the recording runner's process timeout are clipped
to the remaining request and phase deadlines, so streamed bytes cannot renew
the budget. Each pagination iteration also checks the absolute deadline.
Preparation divides its shared envelope fairly between token acquisition and
discovered environments; a slow target cannot consume another target's share.
Preserve the discovery cutoff, fair recovery visits and minute-54 recovery cutoff.
Within the existing five-minute final-verification reserve, Azure's two-read
verification ends by minute 57 and Graph uses at most the following two minutes;
neither consumes the minute-59 report-and-exit reserve.
If insufficient time remains, publish a fixed incomplete result and fail cleanup
rather than preempt Azure destruction or claim success. Every loop, pagination
chain and `Retry-After` must fit that deadline. Never poll for hours, add a
scheduled sweep, or postpone Azure destruction to collect directory evidence.

Do not rely on cascades. The
[deletion concept](https://learn.microsoft.com/entra/agent-id/concept-agent-identity-deletion)
and [delete/restore guide](https://learn.microsoft.com/entra/agent-id/howto-delete-agent-identity)
say related-object cleanup is unspecified, while the FAQ claims asynchronous
cascade cleanup. Treat this documentation disagreement as **unverified**.
Independently verify both selected types. Blueprint principals, agent users,
managed identities and unrelated applications are excluded from deletion;
finding an additional related object requires a reviewed contract extension.

### Protected data and permitted output

Directory object keys, client/tenant/subscription identifiers, ownership
relationships, resource names, federated-credential contents, tags, user names,
tokens and endpoints are protected. Producers include Azure identity resolution,
Graph token acquisition, every page/body/header/error, CLI stdout/stderr,
exceptions and subprocess timeouts, including inherited debug/verbose settings
and environment-controlled startup hooks. Invoke fixed commands with debug and
verbose output disabled, do not use shell tracing, and capture both streams.
No raw directory response reaches the existing redactor, a traceback, console,
job summary, artifact, commit or tracker comment. Retain private identifiers only
in process memory; no new manifest or raw diagnostic file is published.

Graph collection envelopes must have a typed `value` array and, when present,
a validated same-origin Graph pagination link. Normalize into an internal
allowlisted record: exact object type, object key, display name, owner keys,
optional parent key and optional deletion time. Discard unused source metadata,
credentials and tags. Reject missing/null required fields, duplicate JSON keys,
ambiguous types, unexpected shapes, Unicode/encoded lookalike names, invalid
pagination and partial reads; never normalize a name into deletion eligibility.
Request failures become fixed categories, not service-provided error messages.

Directory-operation reports in logs, summaries, PRs and comments use only the
same safe record: UTC timestamp, phase
(`azure`, `foundry`, `directory`, `verification`), outcome (`success`, `failed`, `incomplete`),
nonnegative integer counts by the two allowed object types and state
(`active`, `restorable`), elapsed seconds, and a fixed failure category
(`authorization`, `ownership`, `schema`, `timeout`, `remaining`, `unsupported`,
`service`). Failed verification additionally permits a fixed operation
(`token`, `active`, `owners`, `restorable`). No run IDs, object names, free text, URLs, response headers, arbitrary
error codes or tool excerpts enter that record. Useful evidence that must
survive is Azure-destruction outcome, Foundry agent-attempt count, each type's
remaining/restorable counts, verification completeness and bounded failure
reason; a Graph deletion phase must also report discovered/deleted counts.
This stricter directory boundary does not expand the three existing diagnostic
artifact schemas or change the existing Azure logging contract.

### One-time completed-run cleanup and proof

After separate authorization, use **the operator's Azure CLI sign-in**, not CI
OIDC or a new privileged CI grant, to refresh the inventory and propose a fixed
batch. Check every extracted run against this repository's completed Actions
runs; paginate run history and exclude active, queued, unknown or ambiguous runs.
The design's observed eligible batch was **22 blueprints and 22 agent identities**,
not all 48 then-owned objects. Under the subsequent approval, the refreshed
batch included only completed runs; its actual counts remain on the private tracker.
Active, queued and unconfirmed runs are always excluded; a state change must be
checked with `gh run view`, not inferred from an earlier inventory.

Before any authorized deletion, privately recheck CI ownership, prefix, type,
parent relationship, completed-run status and absence of run-owned Azure
resources. Freeze the in-memory batch for the operator's approval. If the
operator's current delegated token or directory role is insufficient, stop
with a fixed authorization failure: a fresh sign-in is not proof of delete
authority, and no consent or role elevation is implicit. Delete children before
blueprints, then apply the same two-read active-absence and tombstone accounting.
Do not touch the managed-identity tombstones or permanently delete anything.
Record UTC time, approved batch counts, actual delete counts, active/restorable
counts, method and verification result on the private tracker, without any
identifiers, names or endpoints. Completed one-time counts remain only on that tracker.

Implementation acceptance requires focused synthetic checks for wrong owner,
adjacent run prefixes, unknown type, malformed/paginated/partial responses,
ownership changes, late arrivals, 404 races, throttling, timeout and arbitrary
private tool errors. Verify with a later approved branch run that both agents'
pairs are discovered, removed from active collections and accounted for in
deleted items using **only the approved CI permissions**. Exercise cleanup-only,
all-jobs, failed-job, partial-deployment and cancellation paths. Inject a Graph
authorization failure and prove Azure destruction and verification still run,
the original failure survives, cleanup fails visibly, and every directory
operation stays inside its budget. Scan every allowed output for privacy.
The recording-runner invariants also cover Foundry and Graph adapters: fair
target visits, per-call remaining-time clamps, final-verification deadlines,
and red results after any error or remaining owned object. Include slowly
streamed bodies, slow pagination, a failed Foundry acknowledgement followed
by successful absence reads, and a silently undeleted identity. Mutations
removing clamps, shared error records or fair scheduling must fail these checks.
Keep the static external-call guard as the first line, but do not treat syntax
matching as proof that no indirect I/O occurred. The synthetic destruction and
diagnostic-module fixtures install a permanent deny-by-default runtime sandbox
before importing or exercising protected modules. Native audit events and
process-entry traps reject socket I/O, subprocess launches, OS system/exec/spawn
families, and ctypes loading; only the runner's fake adapters may return results.
There is no real-I/O escape for streaming fixtures: those use synthetic bytes
and elapsed clocks too. A sticky denial record fails the fixture even when
production code catches the exception. Commit indirect probes for cached aliases,
attribute/dictionary lookup, dynamic imports, helper modules and SDK clients;
each must fail at runtime regardless of static-guard acceptance.

**Approval and proof gate:** the operator approved the completed-run one-time
cleanup, read grants, Foundry-first branch proof and conditional Graph fallback
on 2026-12-06. Recheck completed-run states immediately before one-time deletion.
Before dispatching a proof, check the deploy workflow queue; if a run is pending,
stop without dispatching or creating a watcher. Mark the pull request ready only
after a green branch run verifies cleanup. Do not merge. Other directory writes,
permanent deletion, new roles and quota remediation remain outside this approval.

## Power Platform sign-in for GitHub Actions

Use the manual-only `Power Platform login` workflow after setup and merge.
Run it on `main`; it never runs for pull requests and does not change solutions.
Do not upload Power Platform diagnostics artifacts.

If the GitHub environment is absent, create `copilot-studio` and restrict its
deployment branches to `main`. Store the following non-credential settings as
environment secrets, not variables, for runner masking from the first log line:

| Environment secret | Value |
| --- | --- |
| `POWER_PLATFORM_APP_ID` | The dedicated Entra application's client identifier |
| `POWER_PLATFORM_TENANT_ID` | The replacement tenant's identifier |
| `POWER_PLATFORM_ENVIRONMENT_URL` | Its Default Dataverse environment address |

If settings exist as environment variables, copy each value directly into its
same-named environment secret without printing it, verify the secret write
succeeded, and delete the variable. Store the app identifier as a secret when
provisioning it. Never store a client secret, certificate or other credential.
This rule covers all Power Platform and Microsoft 365 runtime settings, never
variables. Before using an additional setting, explicitly add its non-credential
name to the allowlist and store it as an environment secret.

Before provisioning, confirm the operator's Azure CLI sign-in is for the intended
tenant and that a directory read succeeds. If sign-in requires interaction,
stop until the operator refreshes it, then repeat those checks.
If absent, create a dedicated single-tenant app, its service principal and one
GitHub federated credential scoped to this repository's `copilot-studio`
environment. Construct the subject from the repository's immutable-ID OIDC
`sub_claim_prefix` followed by `:environment:copilot-studio`, never a name-based
repository subject. Verify the prefix against the repository and owner IDs.
Use the GitHub Actions issuer and Azure AD token-exchange audience; grant no
Azure subscription role.

If absent, register the app as a Dataverse application user through the Web API
using the operator's Azure CLI token for the environment. Assign and verify its
sole predefined role, **System Customizer**: Microsoft Learn's *Export and import
agents using solutions* requires it, and *Secure your Copilot Studio projects* gives it
organization-wide agent and component access without conversation-transcript
access. Editors can publish agents; publishing is separate from solution import.
Do not grant System Administrator merely to make deployment work.

Use the reviewed wrapper for configuration checks, installation, authentication,
reachability, solution listing and cleanup. It rejects missing, empty or
whitespace-only settings before starting tools. It installs the exactly pinned
Power Platform CLI with the runner's .NET SDK, signs in with GitHub federation,
then verifies the current environment and solution-list access. No Power
Platform action runs; the only bootstrap action is SHA-pinned checkout.
An always-run wrapper step clears the CLI profile.

Expect only fixed labels, success/failure, exit codes and recognized error
categories in logs, including `authenticated` and `environment reachable`.
The wrapper captures both stdout and stderr privately in memory; no raw identity
result, solution inventory, unknown error text or diagnostic artifact is
published. If a command fails without a recognized category, use its step and
exit code to choose the next authorized operator check; do not enable raw
logging or upload captured output.

The checker applies this boundary to the entire job when any field references
an allowlisted secret, including references in later steps or inherited root
settings. Approved `uses:` entries are limited to checkout; every `run:` must
be one literal `python3 scripts/ci-private-command.py <operation>` command.
Supported operations are `check`, `install`, `authenticate`, `whoami`,
`solutions` and `clear`.
Job keys permit only `name`, `runs-on`, `environment`, `permissions`,
`timeout-minutes`, `if`, `needs`, `concurrency`, `steps` and `env`.
The only approved runner value is literal `ubuntu-latest`.
Step keys permit only `name`, `id`, `if`, `timeout-minutes`, `run`, `uses`,
`with` and `env`. Unknown keys fail closed: do not add job containers, services,
strategy, reusable-workflow forwarding or job defaults, or step shell/directory
overrides or continuation on error.
Workflow, job and step `env` mappings may contain only the allowlisted names,
each reading its same-named secret. Use block mappings; empty `{}` is harmless,
but nonempty flow mappings and dynamic mappings are forbidden.
Inherited workflow `defaults` may contain only `run`, whose only permitted fields
are `shell: bash` and a repository-root `working-directory` (`.` or
`${{ github.workspace }}`); use block mappings or empty `{}`.
Checkout inputs permit only `persist-credentials: false`; do not override
its repository, ref or path. Do not add startup-hook environment keys, chain
commands, interpolate commands, redirect output or forward settings to a
reusable workflow.

After setup and merge, dispatch the login workflow on `main` and verify successful
federation and solution listing. Verify export, import and agent publication
separately before claiming deployment readiness. Keep dated provisioning facts
and failures in issue comments, not this runbook.

## The Front Door's solution

### Boundary contract — approved with deltas on 2026-12-06

The operator approved the representation and rebinding principles below on
2026-12-06, with the snapshot-checks, quiet-job and ADR-status deltas recorded
here as the single source. On the same date, the operator confirmed verified
CI federation and authorized solution-authoring phase 2: custom-solution
membership, reference/variable configuration, a private export and Studio Preview checks.
Record bindings privately before changing them; if a demo check fails after
rebinding, restore the recorded bindings and stop. No Azure change or
published-channel reset is authorized.

Contract deltas approved on 2026-12-06 resolve the earlier design blockers:
use one PAC version everywhere, selecting the newest version that installs
correctly from the corporate feed on the operator's Mac. Install candidates
only in disposable project-local tool paths, never over the operator's global
installation. Pin the successful version in the CI wrapper too; do not install
SDKs or bypass the feed. Re-run the Power Platform login workflow on `main`
after that pin merges and record its result with the identity evidence.

Where native environment-variable support exists, retain it. Otherwise retain
an explicitly typed, reviewed materialization slot: deployment fills that field
from runtime-setting secrets before import. This includes the A2A card URL and
the URL nested in its serialized card. An endpoint-bearing field without a
supported variable reference or an approved slot fails the sanitizer. No
endpoint is committed, every back end receives its endpoint at deploy time,
and none is edited by hand. Deployment-secret allowlist changes remain owned
by the deploying-the-Front-Door contract, not the snapshot job.

The implementation and evidence below follow these deltas.
[ADR 0007](adr/0007-front-door-from-source.md) is Accepted after the complete
offline round trip below; target import and runtime acceptance are separate,
still **unverified** gates.

#### 1. Protected data and readers

The approved source snapshot is readable by repository collaborators and,
after a separate publication review, public-export readers. It contains only
portable definitions, reviewed fictional demo text and symbolic references.
Connection IDs, environment IDs and URLs, bot/component record IDs, generated
schema-name suffixes, custom-connector instance IDs, deployment endpoints,
authentication app/tenant/subscription IDs, owners and account details are
private runtime settings. None may appear in source, filenames, diffs, PR
bodies, comments, summaries, logs or uploads.

Only the authorized operator and the trusted runtime job may read real
bindings. Raw exports, unpacking inputs and materialized deployment settings
stay in access-restricted, run-local staging; never Git or artifacts. Delete
them on success and failure. Tool stdout/stderr stay in the shared quiet
wrapper's memory. Published status is fixed labels and allowlisted categories,
not captured output, parser exceptions or offending values.

#### 2. Producers and execution paths

The manually dispatched `front-door-snapshot.yml` workflow reads one existing custom
unmanaged solution, exports it without publishing, unpacks locally, sanitizes
into a separate clean tree, checks it, then opens or updates one snapshot PR.
It never imports, publishes, resets the Front Door or creates connections.
An unchanged snapshot is a no-op; retries reuse the same solution, logical
component identities and snapshot branch/PR.

Do not rely on push or PR events generated by `GITHUB_TOKEN` to start checks.
After pushing the sanitized branch and opening or updating its PR, explicitly
dispatch the checks workflow on that snapshot branch so checks attach to the
PR's head commit. The solution-authoring phase 2 must add `workflow_dispatch`
to the checks workflow and grant `actions: write` only to the snapshot job.
Verify the dispatched checks target the published PR head, not an earlier commit.

On 2026-12-06 at 21:29 UTC, the operator-authorized repository setting
`can_approve_pull_request_reviews` changed from `false` to `true`; a subsequent
API read confirmed it. Default workflow permissions remain `read`. On that
date, `main` had no branch protection requiring reviews, so this setting's
approval capability adds no meaningful risk. The snapshot never approves or
merges a pull request.

Inputs include the export archive and member paths, XML attributes and text,
embedded JSON/YAML, connector schemas/policies, dependency declarations,
generated settings and every tool's output. Treat all as untrusted. Inherited
workflow/job/step settings, startup hooks, checkout, CLI bootstrap, federation,
export/unpack/pack, sanitizer, checks, Git and PR operations are execution
paths inside the boundary, not exceptions to it. Extend the existing checker
and quiet wrapper's explicit operation/action/environment allowlists before
adding these paths. The wrapper's literal `snapshot` operation runs the private
transaction; `clear` removes authentication and private staging even on failure.
Git/PR publication receives only the validated clean tree and fixed metadata,
never raw tool output or runtime-setting substitutions.

Because the snapshot job references the `copilot-studio` secrets,
[ADR 0006](adr/0006-mask-runtime-settings-before-runner-logs.md) applies to the
whole job: `git`, `gh` and `pac` all run through the quiet wrapper. Keys,
`env:` names and actions stay within the checker's allowlists. Any required
checker/wrapper extension must ship in the same implementation PR, with
adversarial fixtures. The snapshot workflow uses only the existing
`POWER_PLATFORM_APP_ID`, `POWER_PLATFORM_TENANT_ID` and
`POWER_PLATFORM_ENVIRONMENT_URL` secrets in `copilot-studio`, not the proposed
deployment secrets below.

The snapshot workflow has one manually dispatched job on `ubuntu-latest`,
environment `copilot-studio`, a literal concurrency group and a bounded timeout.
It uses block mappings for job/step keys and environment settings; no shell
block scalar, matrix, reusable job, inherited startup hook or custom shell is
permitted. Steps are the approved checkout and literal wrapper operations
`check`, `install`, `authenticate`, `snapshot`, then `clear` under plain
`always()`. No `needs` ordering is involved. Only the `snapshot` step may map
`GITHUB_TOKEN` to `secrets.GITHUB_TOKEN`; the three runtime secrets retain their
existing same-name mappings. Repository permissions are `contents: write`,
`pull-requests: write`, `actions: write` and `id-token: write` on this job only.
The token's publication permission does not permit executing arbitrary commands
or publishing raw staging. Unknown environment mappings and wrapper operations
remain errors. Fixtures exercise these exact shapes before enabling them.

The setup generator in `scripts/postdeploy.py` remains the documented hand-build
fallback. Its two generated setup copies carry endpoints and deployment
details and are never snapshot inputs. Compare its
`FRONT_DOOR_INSTRUCTIONS`, tool descriptions and fixed inputs with the source
definition without publishing either generated copy.

#### 3. Permitted files, fields and representations

Use the XML solution layout selected by the pinned PAC unpacker, not an
automatic switch to a different source-control format. The first authorized
unmanaged export on 2026-12-06 produced 21 unpacked files with local PAC
1.49.4. Adding three definition-only environment variables produced 24 unpacked
files and 23 archive members. The complete member/field inventory was recorded
privately. The same export unpacks with the selected local/CI pin, PAC
`1.52.1`; its private materialization, pack, unpack and re-sanitization preserve
the exact manifest, complete source and all recovered bindings.
Angle-bracket names mean finite, reviewed logical names in a manifest, not
directory wildcards. No row permits every field of a file:

| Observed unpacked member | Portable content to retain | Private or environment-bound content |
| --- | --- | --- |
| `Other/Solution.xml` | Solution unique name/version, publisher prefix, root-component types and dependency graph | Publisher identity/contact fields; root/dependency component IDs and instance-qualified names |
| `Other/Customizations.xml` | Required schema/container metadata and the `connectionreferences/connectionreference` declarations | Reference logical names and display names contain generated identities; `connectorid` and `customconnectorid/connectorid` bind connector instances |
| `Assets/botcomponent_connectionreferenceset.xml` | Four component-to-reference graph edges and `iscustomizable` | Attributes `botcomponentid.schemaname` and `connectionreferenceid.connectionreferencelogicalname` contain private instance-qualified names |
| `bots/<agent>/bot.xml` | Display name, schema alias, lifecycle, authentication mode/trigger, language and runtime provider | The `schemaname` attribute carries the existing agent's instance identity |
| `bots/<agent>/configuration.json` | Exact reviewed instructions, model, recognizer, public channel kinds and configuration | No private channel identity appeared in this export; unknown channel fields fail. `publishOnImport` is `true` and must not be mistaken for a passive import |
| `botcomponents/<component>/botcomponent.xml` | Component type/name/description, state/status and parent graph edge | Component `schemaname` and `parentbotid` identity fields |
| `botcomponents/<component>/data` | YAML for `McpTool`, `AgentToAgentTool` and `ConnectorTool`, operations and fixed tool inputs | `connectionReference` and `connectorId` bindings |
| `Connectors/<connector>.xml` | Connector metadata and reviewed member references | Connector instance identities, generated names and connection parameters |
| `Connectors/<connector>_openapidefinition.json` | Operation/schema definitions, protocol metadata and authentication kind | `host`; A2A action `x-ms-a2a-card-endpoint`; the nested `url` in serialized `x-ms-a2a-card-json` |
| `Connectors/<connector>_policytemplateinstances.json` | Exact reviewed policy representation; both observed payloads are JSON `null` | No future policy payload is admitted without review |
| `Connectors/<connector>_iconblob.Png` | The byte-identical reviewed green globe/person icon | No arbitrary binary or metadata allowance |
| `environmentvariabledefinitions/<variable>/environmentvariabledefinition.xml` | The three exact definition schemas, text type and reviewed labels | No definition record IDs, `defaultvalue`, current-value files or `value` contents |

`solutions/front-door/manifest.json` is the implemented exact publication
allowlist; `solutions/front-door/source` is its canonical portable tree.
It retains three connection references, two native custom connectors, all four
tool components, the bot and three variable definitions. Definition-only
solution membership excludes the current values, which remain in the demo
environment. No default/current value is admitted: adding one is an unknown
field/file and fails, rather than silently deleting unexpected data.
The layout of `environmentvariablevalues.json` remains **unverified** and is
not admitted. Icon bytes were inspected visually and admitted exactly; no
arbitrary image or metadata passthrough exists.

For each exact file, the manifest must enumerate every permitted element,
attribute, JSON/YAML key, scalar type, cardinality and nested discriminator.
Classify each leaf as a reviewed literal/enum, logical reference, typed runtime
slot, or an explicitly removable export-only field. Free text is not a general
allowance: instructions/descriptions must match reviewed portable content;
changed text needs review before promotion. Permit the public connector type
`shared_azureagentservice`, operations `InvokeAgent` and `InvokeServer`, the
fixed API version `2025-11-15-preview`, `agent_reference`, and agent-name strings
`customer-care-agent`/`supply-chain-agent` only in their declared fields.
Custom connector IDs are not public connector types.

Approved on 2026-12-06: source holds logical aliases only, including component
aliases and the `fd_` variable/reference names below. Real component identities
and bindings live only in private runtime-setting secrets and are materialized
at deploy time. The first authorized export sets the exact reviewed manifest.
An unverified representation is never admitted speculatively. Unverified target
import/runtime behavior remains a deployment gate, not evidence supplied by an
offline snapshot. A missing mapping fails; it never creates a replacement identity.

Approved portable variable schema names are `fd_OrderToolsMcpUrl`,
`fd_LogisticsAgentCardUrl` and `fd_FoundryProjectEndpoint`; source holds
definitions and typed references, never real defaults/current values.
Approved connection-reference aliases are `fd_Foundry`, `fd_OrderTools` and
`fd_Logistics`: the two Foundry tools share one reference. Whether native
MCP/A2A exposes all three references and consumes these variables is
**unverified** for endpoint-variable consumption, but all three references
are confirmed in the exact export, including the shared Foundry reference.
Existing native variable references are retained if present in the reviewed
schema. This export contains none: endpoint consumers use approved typed slots
with URL/host/origin projections. An endpoint stored only inside a connection
is not proof that the tool supports environment-variable substitution.

#### 4. Normalization and failure behaviour

Validate archive paths before extraction: reject traversal, absolute paths,
links, duplicates, case collisions, unexpected binaries/nested archives and
size/depth-limit violations. Parse XML without DTDs/entities/external access;
reject duplicate JSON/YAML keys, unsupported tags, ambiguous scalar types and
unknown encodings. Decode only explicitly declared embedded JSON/YAML once,
then validate its complete schema. Do not search-and-replace opaque strings,
recursively guess encodings, or use sensitive-pattern matching as the sanitizer.

Every JSON/YAML literal declares its exact scalar type in the manifest; slots
and derived fields explicitly declare strings. The reviewed YAML payloads
contain string scalars only, including their declared JSON-encoded inputs.
Those embedded JSON trees declare their own scalar types, including booleans
and nulls. Capture admits the exact native block layout with positively admitted
string tokens, or JSON-compatible YAML flow documents. Ambiguous bare scalars
and explicit YAML tags fail; quoting makes those same characters literal strings.
Source and materialized YAML explicitly double-quote every string value and key.
Escaped Unicode line separators cannot become YAML line folding. Before
publication, compare parsed trees by **type and value**, including every declared
embedded JSON tree; boolean/integer and integer/number equality is insufficient.

Approved on 2026-12-06: every internal snapshot stage reports only a fixed
stage/status and, on failure, an allowlisted category. The shared finite protocol
includes export, unpack, sanitization, materialization, checks, Git/PR operations
and cleanup. The quiet wrapper admits the entire bounded ASCII/LF protocol,
including stage pairing, terminal cleanup and exit-result agreement, before
publishing any of it. Unknown or mixed output is discarded whole; malformed
output cannot turn a failed transaction into success. No source name, value,
path, count, exception message or tool-output line enters a stage record.

Construct a new output from approved fields only. Replace known private
identity fields and identity-bearing path segments with stable symbolic aliases;
preserve every graph edge through the same map. Represent endpoint consumers as
typed references to the three variable definitions. Omit only explicitly
classified export-only fields, connection bindings and current/default values.
Do not delete an opaque component to make scanning pass.

The approved representation is intentionally **not directly PAC-packable** when
GUID fields contain aliases. A reviewed materializer must restore exact typed
IDs before packing; identity-bearing schema names and connector references
need the same complete mapping. Mapping keys are portable aliases; values are
private. No real ID or ID-derived hash is committed. This reversible
representation passed the complete offline PAC `1.52.1` round trip. Import
compatibility remains **unverified** and must be proved in a separately authorized
isolated target. Do not weaken privacy or silently fork the published agent's identity.

Canonicalize only known unordered collections, field formatting and line
endings. Preserve semantic order and expressions. Unknown files, namespaces,
attributes, keys, payload kinds, literals, unresolved references, absent
required components or unsupported runtime substitutions fail the entire
snapshot. A CLI success code alone is insufficient. No partial tree, raw
fallback, incomplete scan result or failure diff reaches a PR. Stage/publish
atomically only after all checks; final Git paths must equal the manifest.

#### 5. What must survive for deployment from source

Retain the complete dependency closure, solution/publisher logical identity,
bot/component aliases and graph, required configuration, instructions, model,
authentication/access mode, tool names/descriptions, operation schemas and
fixed inputs. Preserve three distinct paths: the Foundry connector for Customer
Care agent and Supply Chain agent, MCP for Order tools, A2A for Logistics agent.
Keep agent version unset for runtime List Agents resolution under
[ADR 0005](adr/0005-foundry-agent-service-connector.md).

Deployment must materialize only from reviewed source plus runtime-setting
secrets, not a retained export or a read-back of the hand-built source agent.
Keep stable alias-to-target identities across attempts and source revisions;
require a complete, operator-approved mapping for existing targets. Never
generate a replacement agent identity to evade a missing mapping.

Approved in principle on 2026-12-06: rebinding uses a deployment settings file
generated privately at deploy time. The deployment workflow generates the
documented settings JSON privately:
`ConnectionReferences` entries have `LogicalName`, `ConnectionId` and
`ConnectorId`; `EnvironmentVariables` entries have `SchemaName` and `Value`.
Resolve each alias to an existing authorized target connection, and each
variable to that deployment's endpoint. Supply this file to solution import
with `--settings-file`; never commit it. The target environment and OIDC
identity come from the existing runtime-setting secrets.

Proposed additional non-credential environment secrets are
`POWER_PLATFORM_CONNECTION_BINDINGS`, `POWER_PLATFORM_COMPONENT_IDENTITIES`,
`ORDER_TOOLS_MCP_URL`, `LOGISTICS_AGENT_CARD_URL` and `FOUNDRY_PROJECT_ENDPOINT`.
The first two are exact-schema alias maps, including custom connector/schema
identities where required. These five names belong to the deploying-the-Front-Door
contract and its checker-allowlist extension, not the snapshot workflow.
They are **not currently allowlisted**: review and extend the checker/wrapper
before deployment use. Validate completeness,
target ownership/access and approved HTTPS endpoint shape privately; missing,
extra, mismatched or empty entries fail before import. Authentication stays
OIDC-only. Connection creation, consent and connection-level endpoint
configuration remain explicit prerequisites, not tasks performed by supplying
an environment variable. Custom connectors, if needed, must be deployed before
the references/agent solution; that dependency order must be proved.

#### 6. Exclusions and evidence limits

No raw ZIP, PAC log, deployment-settings file, generated setup, transcript,
authentication cache, private identity map or diagnostics upload is approved.
No installable artifact is required for a snapshot. Later local packing for
verification does not authorize artifact publication. Channels, sharing,
consent and organizational app approval are separate deployment/acceptance
steps; import success is not published-surface success.

Read-only inspection on 2026-12-06 used only the approved replacement-tenant
authoring bridge: list, definition and summary reads succeeded. The definition
exposes instructions, model `Auto`, integrated authentication, Order tools and
two Foundry connector tools sharing a reference. Summary reports four tools,
but the definition exposes three and reports one preserved component.
The first authorized export resolves the preserved component: its YAML kind is
`AgentToAgentTool`, its operation is `InvokeA2A`, and the reference-set asset
retains its connection edge. The native connector carries the card endpoint and
serialized card JSON, including the service URL. None may be dropped.
The Microsoft Copilot harness agent successfully joined and exported from the
custom solution. The later offline round trip establishes complete source and
binding preservation, not import compatibility, which remains **unverified**.

On 2026-12-06, the authenticated `caldova` PAC profile was available. A custom
publisher with prefix `fd` and the unmanaged solution `FrontDoor` were created.
The existing Front Door was added with required dependencies, preserving its
identity. PAC resolved the bot component type by name; passing its discovered
numeric type was rejected by the installed version. Its export and unpack
succeeded. Private before/after API reads confirmed all four tool definitions
and all three existing reference bindings unchanged. No reference rebinding,
import, agent publication or Azure change occurred. Subsequently, the three
endpoint-variable definitions were created in the solution and current values
were created outside it. Existing connections/tools were not rebound.

Studio Preview answered one read-only question per back end after solution
membership: Customer Care agent returned the credit-policy conditions, Supply
Chain agent returned stock/substitute SKUs and quantities, Order tools returned
order history, and Logistics agent returned the delivery window/route without
adding items. These checks establish unchanged bindings still work; they are
not post-rebinding evidence. The same four read-only questions passed again
after variable creation: policy conditions, stock/substitute quantities, ten
order-history lines and the delivery window/route with no add-ons. A browser assertion timed out because message
virtualization changed the number of copy controls; reading the completed
conversation confirmed the Order tools answer, rather than a back-end failure.

**Resolved gates, remaining verification and resume steps**

- **One pinned toolchain:** the corporate feed's stable `2.x` candidates, from
  `2.16.1` down through `2.0.1`, did not install. The newest stable candidate
  that installed and ran `pac help` was `1.52.1`; it is now pinned identically
  in CI and the manifest. No SDK, alternate feed or global tool was installed.
  The operator's global `1.49.4` was untouched. Relocated local copies of
  `1.52.1`, `1.51.1`, `1.50.1` and `1.49.4` timed out during authenticated
  Dataverse reads; the existing global profile still read successfully.
  No cause is asserted. The authorized Dataverse export API supplied the
  private server export; isolated PAC `1.52.1` unpack/pack/unpack completed.
- **Complete offline proof:** all 24 unpacked members and all 23 archive
  members survive materialization, packing and unpacking with `1.52.1`.
  Re-sanitized source bytes and the complete private identity/endpoint map
  match exactly. A second complete pinned pack/unpack with independent
  synthetic target identities/endpoints preserves the same source and the
  new bindings. Focused tests preserve graph edges and reject
  missing/extra/mismatched bindings.
  Raw exports and materialized inputs are not the deployment source.
- **Endpoint parameterization:** native A2A card fields are unsupported by
  Microsoft's documented variable mechanism; approved typed materialization
  resolves that source-representation blocker, including the embedded card
  JSON. Native MCP/A2A variable consumption, connection-level Foundry endpoint
  configuration in a different target and actual import remain **unverified**.
  The three definitions alone do not prove any native consumer binding.
  Resume those checks with the separately authorized deployment target and
  its complete runtime settings; do not experiment with the working demo.
- **Main-only runtime proof:** the `copilot-studio` environment permits only
  `main`. Login using `1.52.1` passed on main on 2026-12-06, with fixed-only
  private-command output, successful cleanup and no artifacts. The first
  snapshot failed before publication. A private read-only server export
  reproduced missing namespace admission on connector/customization XML;
  the reviewed root declarations are now explicit. An approved source-only
  metadata drift then produced one restoration PR and automatically dispatched
  passing checks on its exact head. The outer transaction nevertheless failed
  its immediate run-appearance check; the identical query later matched that
  green run. The initial response was not retained, so delayed visibility is
  inferred rather than directly captured. A fully successful publishing
  transaction and no-op after restoration remain **unverified**. Resume by
  dispatching `front-door-snapshot.yml` on `main` after review and merge of
  the correction/restoration. Do not bypass the environment policy or merge
  automatically.

The private transaction enforces the exact archive and source manifests,
compares a fresh offline round trip, stages only the source subtree, runs the
repository checker and scans the complete candidate commit before pushing.
It uses the stable `automation/front-door-snapshot` branch without force-push,
reuses its one open PR and explicitly dispatches `checks.yml`; a returned run
must identify that exact full head and branch, with `status: completed` and
`conclusion: success`. Request and validate those fields explicitly; an earlier
projection that returned only head/event could not distinguish failed checks.
Dispatch happens once. The existing bounded loop retries only valid empty lists
or known active states with an empty/null conclusion, every two seconds against
the same 60-second monotonic deadline,
with at most 31 reads. In-flight tool calls retain their bounded timeouts and
cannot extend the outer transaction timeout. Every read rechecks the full branch SHA,
including after a matching result. A nonempty unexpected schema, event or head
fails immediately. Completed failure, cancellation, skip, timeout, action-required
and neutral outcomes fail immediately with fixed categories. Unknown or
inconsistent state/type pairs fail with `state`; active runs past the bound
report `timeout`. There is no second polling loop or another dispatch.
Unknown branch changes fail closed. Every
subprocess stays behind the quiet wrapper, and private staging is removed on
success/failure and again by unconditional authentication cleanup.
The committed synthetic transaction tests inject export, unpack, pack,
sanitizer, repository-check, public-scan and PR failures and prove no premature
publication, retry without duplicate PRs, no-op behavior and exact-head checks.
Projection-aware fixtures return only the fields requested by the real CLI
command. They cover every non-success outcome, active-state expiry, completion
inside the existing bound, wrong-branch success and unknown state/type pairs.

Review regressions also exercise the complete synthetic solution, not only
isolated fragments. XML admission audits lexical events before tree conversion:
only reviewed root namespace/prefix pairs, declarations, elements, attributes
and text are admitted. Other markup, including CDATA, is not silently discarded.
The pinned unpacker's `xsi` prefix is explicitly admitted at the reviewed
solution, customization and connector XML roots; the canonical serializer's
`ns0` prefix is admitted for the solution XML only. Other prefixes, rebound
URIs and nested declarations still fail. A native-export regression covers
every newly admitted root, rather than weakening namespace checks globally.
JSON keys remain exact and
duplicate-free; YAML uses declared LF/CRLF lines, not Unicode separator folding.
Identity validation runs before materialization and after capture: the complete
exact alias map is injective across component types under case-insensitive
identity comparison, including API-name projections and reserved variable schema
names. Repeated occurrences retain their declared type and canonical spelling;
variable declarations are unique and match their approved schema names/paths.
All eight earlier regression tests failed by assertion when the production source
hunks were reverted, and pass with these guards. This verifies the existing
contract; it changes no approved boundary or deployment authorization.

Scalar regressions additionally cover all four YAML files, all five JSON files
and all thirteen declared embedded JSON payloads. An independent Ruby/Psych
parser checks the implicit-scalar matrix, exact string values and double-quoted
YAML scalar styles; wrong-type probes include boolean/integer and integer/number
equality traps. Reverting the scalar-admission, quoting and parsed-type comparison
hunks makes all six new sanitizer/transaction tests fail by assertion, without
fixture errors. PAC `1.52.1` again preserves all 24 unpacked / 23 archive members,
parsed types, source bytes and complete bindings with retained and independent
synthetic maps. These are offline checks only; every runtime/import gate above
remains **unverified**.

The corrective local probe installed PAC `1.52.1` in a disposable tool path and
selected the approved existing profile. Its authenticated export timed out
after 180 seconds, unlike the CI transaction's 30-second failure; no cause for
that Mac/runner difference is asserted. An alternate authorized read-only
Dataverse export, unpacked with the pinned CLI, reproduces namespace rejection.
Adding only the exact reviewed declarations preserves source/bindings and makes
the production transaction complete its private pack/unpack, checks and no-op.
The portable baseline already matches the checked-in source; this no-op is
not proof that a first real snapshot PR was created. CI-identity/runner behavior
and PR publication remain live acceptance gates.

#### 7. Verification recipe

1. After approval, privately inspect an authorized full unmanaged export using
   the pinned CI PAC version. Inventory every archive member, parsed field and
   dependency, including the preserved component. Confirm the harness supports
   this route. Review the exact manifest before enabling publication.
2. Commit focused sanitizer fixtures: a complete synthetic portable graph and
   adversarial unknown files/fields/namespaces, identity-bearing filenames,
   nested JSON/YAML, encoded values, duplicate keys, links/traversal, malformed
   payloads and an unknown future component kind. Each rejection must publish
   no source, value or raw error. Test wrapper failures and inherited-setting
   bypasses; observe fixed statuses only.
3. Use independent synthetic sentinel bindings/IDs/endpoints in every classified
   location. Assert the exact expected sanitized tree and graph, no sentinels
   in any Git/PR/log/artifact output, sanitizer idempotence and identical bytes
   on unchanged repeat exports. Inject export, unpack, sanitize, check and PR
   failures: no incomplete publication and no duplicate PR.
   Verify a `GITHUB_TOKEN`-created or updated snapshot PR receives explicitly
   dispatched checks on its exact head, with `actions: write` only on the
   snapshot job. Verify the dated repository-setting change and exercise the
   quiet-wrapper/checker extensions with their committed fixtures.
4. Materialize with a different synthetic identity/binding map, pack, unpack
   and compare the semantic graph, instructions, tool inputs and variable
   consumers. Check all declared components actually have source; the
   packager can omit a missing component while returning success.
   Prove an empty/extra/mismatched map fails closed.
5. In a separately authorized isolated target, deploy from a clean checkout
   plus target runtime secrets only. Verify each reference and endpoint binds
   to that target, repeat without duplicate components, and prove all three
   integration paths. Native A2A and connector parameterization require actual
   evidence, not inference from a successful pack. This phase runs no import,
   publication or runtime acceptance.
6. On the exact candidate commit run
   `python3.12 .github/scripts/check-repo.py` and scan its `git archive` export
   with the strict local public-export scanner and local name configuration,
   without `--allow-missing-name-config`. CI skips only the unavailable name
   rule. Review the exact changed source/diff independently; repeat strict
   scanning after any source change, before pushing and before publication.

References: Microsoft's [agent solution export/import guide](https://learn.microsoft.com/en-us/microsoft-copilot-studio/authoring-solutions-import-export),
[deployment settings schema](https://learn.microsoft.com/en-us/power-platform/alm/conn-ref-env-variables-build-tools),
[PAC solution commands](https://learn.microsoft.com/en-us/power-platform/developer/cli/reference/solution)
and [packager layout and missing-component warnings](https://learn.microsoft.com/en-us/power-platform/alm/solution-packager-tool).

## Deploying the Front Door

### Boundary contract — approved with deltas on 2026-12-06

The operator approved this contract with deltas on 2026-12-06. Provision the
sandbox and implement validators, checker/wrapper extensions, offline packaging
and recovery fixtures now. The operator separately authorized the one-time
sandbox bootstrap on 2026-12-06. That bootstrap and snapshot acceptance are
complete. The operator authorized sandbox CI-identity proofs only after review
and merge of the manual deployment workflow. No demo
environment or demo Front Door change is authorized by this phase.
The portable source, exact manifest and materializer described in
[the solution contract](#the-front-doors-solution) are the inputs; an export of
the working demo is not the deployment source.

#### 1. Target and approval gates

**Decision: a separate Power Platform sandbox is needed for pre-merge proofs.**
The operator approved that environment on 2026-12-06, conditional on this design
confirming the need. Its provisioning and the CI isolation details below are
approved; the dated implementation record below distinguishes created
resources from outstanding runtime proofs.
The eventual release target is the existing demo Front
Door, not a replacement agent. **Deployment starts by manual dispatch only**,
as approved on 2026-12-06. No push, pull-request, schedule, workflow-call or
workflow-run trigger is permitted. Automatic deployment requires a later
decision after release acceptance is live. The default target is
`copilot-studio-test`; this implementation exposes only that sandbox.
Demo promotion
requires that exact revision's successful test evidence and the operator's
explicit release approval recorded in the deployment issue before dispatch.
This workflow cannot select the demo. Do not silently redirect the existing
demo settings to test, relax the main-only policy, or enable automatic demo
publication on merge.

`front-door-deploy.yml` has one `workflow_dispatch` entry point and one literal
`copilot-studio-test` job. Its default operation is `deploy`; `publish` and
`recover` require separate dispatches. There is no demo input or demo job.
Dispatch inputs are exactly:

- `operation`: `deploy`, `publish` or `recover`.
- `source_revision`: empty for the dispatch commit, otherwise a full lowercase
  source commit SHA in this repository. Only data is read from that commit;
  its scripts are never executed.
- `baseline_revision`: a full known-good source SHA from the operator-held
  release record. Recovery restores this revision, not the failed candidate.
- `settings_confirmed`: explicit confirmation that the baseline record uses
  the current sandbox mappings, connections and endpoints. Default `false`
  fails before mutation. If settings changed, restore/review them privately
  first; no public settings history or guessed rollback values are used.
- `recovery_confirmed`: default `false`; recovery requires `true`, attesting
  that the previous server operation is terminal and its published state was
  inspected. A command timeout alone cannot supply this confirmation.

Automatic events, tags, non-approved branches, unknown input keys and GitHub
run reruns fail closed. Following any ambiguous result, inspect server state
and issue a fresh manual dispatch only when safe; never blindly rerun a job.
The initial, already-approved unpublished sandbox bootstrap can serve as the
first proof's draft baseline. It is not a published rollback baseline for
promotion.

A sandbox costs capacity, connection setup and another approval boundary. It is
necessary because an unmanaged import can change draft components and connector
definitions before a later step fails; publication can also be implicit.
Neither source checking nor successful offline packing proves safe import or
Microsoft Copilot harness publication. Testing those operations on the demo would
put its working draft, shared connectors and published channels at risk.
Isolation is Power Platform isolation, not a new Azure deployment.

The approved provisioning boundary comprises the following:

1. A persistent **Sandbox** Power Platform environment with a Dataverse database,
   in the replacement tenant and a region that supports this same Microsoft
   Copilot harness. Enable the required Copilot Studio capacity/licensing and
   restrict access to the operator and test makers. Confirm the same applicable
   connector/DLP and authentication policies. Do not copy the demo environment,
   its transcripts, connections or channel registrations. Capacity, entitlement
   and harness availability are **unverified** prerequisites.
2. A dedicated test-only Entra app/service principal with no Azure roles and no
   demo Dataverse access, registered as a sandbox application user with **System
   Customizer only**. This prevents a branch's test token from authorizing demo
   writes. Do not register the demo CI app in the sandbox. Give the human connection
   owner the required authoring and back-end access. No System Administrator
   escalation is part of this design.
3. The two native custom connectors, imported from a reviewed connector-only
   bootstrap package derived from the exact source dependency graph, **before**
   creating their connections or importing the references/agent. The bootstrap
   must have an explicit member allowlist and no bot/publication payload.
   Prove this split and dependency order in test; the current full manifest is
   not itself a connector-only package.    The agent creates the three connections through the approved browser session
   under the operator's sign-in, including a new, interactive Foundry Entra ID
   User Login connection in test. In-person consent remains the operator's
   responsibility. A demo connection is not portable across environments.
4. An explicitly approved, one-time test identity bootstrap and complete target
   identity map. Allocate and record stable target aliases privately; never
   invent identities during a retry or on a missing lookup. Initial creation
   is limited to this authorized sandbox bootstrap; subsequent deployment
   reconciles those exact objects. Whether the platform accepts the mapped
   schema/connector identities on first import is **unverified**.
5. A separate GitHub environment, `copilot-studio-test`, restricted to `main`
   and `issue-*` branches,
   with the three existing authentication/target setting names and the five
   deployment setting names below as environment secrets. Its environment URL
   points only to the sandbox and its app identifier selects the test-only app.
   An operator adds that app's federated credential using the repository's
   verified immutable-ID subject prefix and
   `:environment:copilot-studio-test`. Keep the existing `copilot-studio`
   environment, its main-only restriction, federation and demo URL unchanged.
   No branch-run approval gate is required: environment protection rules are
   unavailable for this private repository, and the test identity cannot write
   to the demo. No arbitrary branch or pull-request access is admitted.
6. Create the Foundry, MCP and A2A connections in the sandbox through the approved
   replacement-tenant browser session under the operator's sign-in. Record any
   in-person consent as an operator prerequisite, not a bypass.

The test identity, federation and branch-policy setup above are approved.
The sandbox is now configured separately from the main-only demo environment.
Do not use the demo for destructive substitute proofs or change its settings
to impersonate test.

Test connections may use the existing Azure back ends for read-only checks;
this is not isolation from writes through those connections. Do not run order
changes or resets there without separate authorization. No new Azure resources,
back-end provisioning or destruction are needed. Sandbox retention/removal is
an operator lifecycle action, not an unconditional environment-deletion job.

#### 2. Protected data, producers and readers

Public-export readers may see reviewed portable source and this runbook.
Repository collaborators may see the PR, run metadata and fixed stage outcomes,
but no private runtime payload. Only authorized environment-secret maintainers,
the executing runner process and the operator's private verification session
may handle resolved identities, endpoints, settings or response bodies.

Producers are the clean reviewed checkout and manifest, eight explicit
environment-secret inputs, GitHub's OIDC exchange, PAC/tool bootstrap,
materializer/settings generator, pack/unpack, target preflight reads, asynchronous
import and publish results, rollback reads/writes and operator surface checks.
Also cover inherited runner/shell/Git configuration, tool installation output,
authentication caches, exception text, cancellation, recovery and cleanup paths.
Do not pass any producer's raw output to a log, summary, artifact or PR.

All tools, including local Python orchestration, PAC, `dotnet`, Git and any
GitHub reads, run behind `scripts/ci-private-command.py`. Extend its finite
operation/status protocols before use. The implemented deployment operations
are offline `deployment-check` and `deployment-pack` only; no import or publish
operation is implemented. Capture both child streams privately, admit the complete
bounded stage protocol, and discard unknown or mixed output whole. Exceptions
must not print tracebacks. Keep dependency sources configured when isolating
HOME/tool profiles; on the operator's Mac use corporate feeds only.
Reuse the operator's single stable PAC 1.52.1 installation for local reads and
replay. Install that pin once at the operator-approved tool location if absent;
never relocate/copy the binary or install another disposable instance. New
binaries can trigger a keychain password prompt. Stop and report any such prompt;
do not try another path. This newer operator rule supersedes the earlier
disposable-path installation guidance for local deployment verification.

Permitted persistent outputs are reviewed source and fixed stage/result labels
with numeric exits and allowlisted categories. A PR may record its source
revision, test stages and an operator-approved release decision, never identities,
tool messages, prompts' response text or private evidence locations. Useful
failure stages must distinguish preflight, materialization, pack, import,
verification, publish, recovery and cleanup without revealing tool output.
No diagnostics artifact, installable package upload or generated setup file is
authorized. Packed solutions, settings, baseline captures and auth caches remain
private transient inputs, removed under `always()` on success and failure.
Cancellation/runner loss requires fresh ownership/state verification and
cleanup before a retry; deletion is not evidence that recovery succeeded.

#### 3. Materialization and exact input schemas

The existing three secrets select OIDC app, tenant and explicit target URL.
They remain `POWER_PLATFORM_APP_ID`, `POWER_PLATFORM_TENANT_ID` and
`POWER_PLATFORM_ENVIRONMENT_URL`; they are not credentials. The five additional
non-credential secrets have these exact roles:

| Secret | Exact meaning and permitted consumers |
| --- | --- |
| `POWER_PLATFORM_COMPONENT_IDENTITIES` | A duplicate-free JSON object with exactly the `identity.*` keys returned by the reviewed manifest's `binding_schema`; canonical string values restore typed identities, identity-bearing paths and derived member references. No endpoint or connection value belongs here. |
| `POWER_PLATFORM_CONNECTION_BINDINGS` | A duplicate-free JSON object with exactly `fd_Foundry`, `fd_OrderTools`, `fd_Logistics`; each value has exactly `ConnectionId` and `ConnectorId`, both nonempty strings identifying an existing connection and its expected connector in this target. |
| `ORDER_TOOLS_MCP_URL` | Canonical HTTPS URL with path `/mcp`; fills `endpoint.fd_OrderToolsMcpUrl`, its reviewed connector-host projection, and variable `fd_OrderToolsMcpUrl`. |
| `LOGISTICS_AGENT_CARD_URL` | Canonical HTTPS URL with path `/.well-known/agent-card.json`; fills `endpoint.fd_LogisticsAgentCardUrl`, connector host, A2A card endpoint and embedded card service-origin projections, and variable `fd_LogisticsAgentCardUrl`. |
| `FOUNDRY_PROJECT_ENDPOINT` | Canonical HTTPS Foundry project endpoint; sets `fd_FoundryProjectEndpoint` and must match the existing Foundry connection's project configuration. It is not currently an endpoint slot in the materializer. |

The current identity key set comprises `identity.bot`, the four
`identity.component.*` tool aliases, `identity.reference.fd_Foundry`,
`identity.reference.fd_Logistics`, `identity.reference.fd_OrderTools`,
`identity.reference.fd_Foundry.display`,
`identity.reference.fd_Logistics.display`, and, for each of `logistics` and
`order-tools`, `identity.connector.<alias>` plus its `.guid`, `.display` and
`.api` keys. These are eighteen exact keys, not a wildcard input schema.
Validate against the manifest-derived registry, not a permissive prefix check.
Require its GUID/logical/API types, canonical spelling, complete mappings and
case-insensitive global injectivity, including reserved variable schema names.
Repeated graph edges resolve identically. Target reads must establish ownership,
the intended harness/agent and actual connector/API correspondence, not merely
syntactic validity. A missing map never triggers a demo replacement.

Privately generate one deployment settings JSON object with exactly
`ConnectionReferences` and `EnvironmentVariables`. The former has exactly three
entries: `LogicalName` is the mapped reference identity, `ConnectionId` comes
from its connection binding and `ConnectorId` must match both that binding and
the mapped/native connector. The two Foundry tools share `fd_Foundry`, whose
connector is `shared_azureagentservice`; MCP and A2A keep distinct native
connectors. The latter has exactly three entries, each with `SchemaName` equal
to its `fd_` definition and `Value` from the corresponding endpoint secret.
Pass the private settings path to `pac solution import --settings-file`.
Never treat a successful settings-file generator as binding verification.

Accept JSON only as UTF-8 with exact object/array/scalar types and bounded sizes;
reject duplicate/unknown keys, missing entries, nulls and whitespace-only values.
Do not trim values into validity or recursively decode guessed encodings.
Endpoint validation admits only approved HTTPS host/path shapes, no userinfo,
query, fragment or explicit port; verify the approved deployment's stable app
hosts/project path privately, not an arbitrary syntactically valid host.
Use the existing materializer's URL/host/origin projections and explicitly
declared embedded JSON parsing. Do not perform global string replacement.
Validate the complete materialized graph, pack with PAC **1.52.1**, unpack and
compare parsed types/values, members and bindings before any import.
Deployment source-control entity XML must begin with its entity element:
omit only the canonical generator's XML declaration for bot, bot-component,
environment-variable and component-reference asset members. Keep declarations
on the solution, customizations and connector documents. This representation
change preserves the exact parsed graph; it is not permission to change source
admission, namespaces, other declarations or literal values. The sandbox
importer rejected declaration-bearing entity members with a wrong-child-node
error; the same package and identities imported after this narrow correction.

Deployment also projects the four tool-data members to native block YAML.
Although portable JSON-form YAML preserves their parsed values, the sandbox
does not register tools from that representation. A format-only repair made
the four tools visible and usable. Construct only the finite reviewed tool
grammar, quote scalar strings, require its exact manifest layout and compare
every parsed field before packing. Unknown layouts fail closed; portable source
admission and semantic values are unchanged.

The current source has no native endpoint-variable consumers. Definition values
alone therefore do not configure MCP/A2A or the Foundry connection. Preserve the
approved typed slots for native fields. The human Foundry connection owner must
create/re-authenticate the non-shareable User Login connection and configure its
project endpoint; CI only binds it. Validate reference-owner access under the
app identity in test: **unverified**, and a possible deployment blocker.
If that access or connection endpoint cannot be verified, stop; do not create a
service-principal/API-key connection, change connection ownership, or claim that
the settings JSON solved it. The implementation must add this owner/expiry
responsibility to the README's hand-build guidance.

**Checker extension, before any new secret use:** add only the five literal
names to `MASKED_RUNTIME_SETTINGS` in `.github/scripts/workflow_rules.py` and
the ADR 0006 allowlist documentation. Extend wrapper required-setting sets
per operation so snapshot/login do not start requiring deployment settings.
Allow only explicit block `env` mappings, each reading its same-named
`secrets.<NAME>`; no `vars`, bracket access, serialization, secret inheritance
or inputs containing secret expressions. Keep all existing job/step/action
allowlists, checkout restrictions and inherited-default checks.

Before coding a checker extension, record its YAML assumptions: `jobs` is a
mapping, `steps` is a sequence, `env` is an explicit mapping, `needs` is an
order-independent scalar/list dependency set, and conditions and block-scalar
`run` values must be parsed as structure, not searched as free text. New wrapper
operations are single literal commands. Only checkout with its full action pin
is a bootstrap action; tools and cleanup stay wrapped. Mutation jobs get only
`contents: read` and `id-token: write`; checking needs no identity permission.
Add committed positive and adversarial checker/wrapper fixtures for every name,
unknown future settings/keys/actions, inherited hooks, folded/multiline commands,
unknown output and failure/cancellation cleanup before admitting the extension.

The live wrapper admits only `deployment-deploy`, `deployment-publish` and
`deployment-recover`. Their step-local `GITHUB_TOKEN` reads source/baseline
commits with `contents: read`; it cannot publish source, artifacts or PRs.
All eight runtime settings remain same-named environment secrets. The runner
packs and round-trips both source and baseline before mutation and rejects
changed identity schemas or member sets that would need destructive recovery.
It serializes the whole job under the fixed sandbox lock without cancellation.

Private readback uses GitHub federation for the explicit Dataverse resource.
The signed assertion must identify the sandbox environment and the same
repository, dispatch ref and SHA. Microsoft Entra validates that assertion
when exchanging it for the target token. The Dataverse application user must
match the configured app and have System Customizer as its sole assigned role.
There is no human-auth fallback or privilege escalation.

The only non-CLI POST is the Entra token exchange. Dataverse requests are
read-only, at the validated target's `api/data/v9.2` endpoint: `WhoAmI`, the
application user/roles, bot publication marker, connection references and
environment-variable definitions/current values. Select explicit fields;
admit bounded collection envelopes with known OData metadata and exact selected
row fields, canonical record IDs and matching bindings/values. Unknown schemas,
paging or redirects fail closed. HTTP bodies, tokens, exports and errors remain
private and are never forwarded to logs or artifacts.

Before normal import, compare the current draft and settings with the recorded
baseline. Before publication, require the exact intended draft and bindings.
After import/recovery, require an unchanged publication marker and the exact
intended graph/settings; after explicit publication require a changed, nonempty
marker and the same exact graph/settings. A publication timestamp is not proof
of a source-version binding or a working answer. Those remain the independent
release-record and fresh-conversation checks below.

Server readback has its own narrow, private comparison; it does not relax
snapshot/source admission or the offline PAC round trip. A current sandbox
exports established these bounded native readback differences:

- The four component-to-reference asset edges can be reordered. Require an
  exact permutation of the complete expected edges, including every identity
  and value; duplicates, omissions and changes fail.
- The two native connector XML files can fill an empty `iconbrandcolor` with
  the observed platform default, RGB `(0, 126, 229)`. Admit that value only
  when the reviewed source field is empty; all other fields remain exact.
- Those connectors' policy files can represent the reviewed JSON `null` as
  an empty array. No nonempty or unknown policy payload is admitted.
- Separate publication changes native `publishOnImport` to boolean `true`.
  Admit only this exact value difference before a transaction when a publication
  marker already exists, or after a successful separate publish with a changed
  marker. Compare every remaining configuration field exactly. After import or
  recovery, require the package's boolean `false` without this normalization.
  Import inputs always retain `false`; an exported published configuration is
  never replacement deployment source.

Validate lexical structure before these comparisons. Every other member,
field, namespace, scalar type/value, instruction, endpoint and graph edge
must still match the intended reviewed source and actual mappings.
The deployment package retains the source representations except for the
explicit entity-XML and native tool-YAML projections above.

#### 4. Publishing proof and the import/publication boundary

Sandbox CI diagnosis on 2026-12-06 verified that the separate PAC publish command
can succeed under the test app with System Customizer only. Native readback
confirmed a changed publication marker and terminal synchronized success.
The first corrected command exposed the published-configuration readback
difference above; complete transaction verification and forced partial-failure
recovery still require their own successful proofs. Successful federation,
solution listing, export and offline round trips alone do not prove publication.
Microsoft's
[PAC publish reference](https://learn.microsoft.com/en-us/power-platform/developer/cli/reference/copilot#pac-copilot-publish)
documents `pac copilot publish --bot` with optional `--environment`, but does
not establish support for this harness/app/role combination or the pinned
version. The [solution import guide](https://learn.microsoft.com/en-us/microsoft-copilot-studio/authoring-solutions-import-export)
requires System Customizer and currently scopes its guidance to the standard
harness; it is not permission evidence for this harness's publish operation.

Resolve the exact mapped schema name to one native bot record before publication
and pass that record's validated GUID to PAC. Require the same record afterwards.
Sandbox operator diagnosis on 2026-12-06 found that the schema-name selector
reported target-not-found, while the GUID selector initiated publication.
The pinned macOS CLI then failed parsing the platform's publication-status response even
though independent native readback recorded terminal success. A nonzero CLI
exit therefore remains a blocked, potentially completed publication: inspect
native state before recovery or retry. This is not evidence of missing app
privileges or unsupported app-only publication. Do not ignore the exit or add
a permissive status fallback. The CI runner subsequently completed the same
GUID-selected command successfully; no app privilege grant was needed.

**Known hazard:** the reviewed `configuration.json` has `publishOnImport: true`.
The current materializer preserves that literal. It is unsafe to import that
package while claiming that publication is a later gate. Contract
delta, approved on 2026-12-06: the deployment projection's **only semantic
value change** is that reviewed field to boolean `false` before packing;
the entity-XML representation rule above adds no value override. Snapshot
source admission remains exact. Use a separate exact deployment schema/comparison for this one
intentional difference, not a general literal override or sanitizer relaxation.
Whether this harness honors the flag is **unverified**. Do not import into the
demo until sandbox observation proves that a valid import and a failed import
leave the prior published revision unchanged. Avoid any publish-on-import,
publish-all or activation switch that could bypass this gate.

After approval and sandbox bootstrap, first verify pinned CLI help privately,
then import a known-good baseline with auto-publish disabled. Under GitHub OIDC
and the app's sole System Customizer role, explicitly publish the mapped test
bot with the explicit test environment. Confirm terminal success, published
version/state, and a fresh presenter-only published conversation. Import a
reviewed, harmless draft-only change, prove the published baseline remains
unchanged, then publish that exact draft under the same identity and verify
the new revision. Repeat with the broken-settings case below.
Run the branch proof with the sandbox-only app. Its sole predefined role matches
the demo app's. Do not register the demo app in test or create a proof environment
for it. The first authorized deployment on main is the exact-demo-app proof,
guarded by the validated rollback contract below. Its result remains
**unverified** until that run; same-role sandbox evidence establishes the
publishing mechanism, not the exact demo principal's result.

If the command is absent, unsupported, denied, ambiguous or changes the wrong
version, stop the release before demo import/publication. Record the date,
source revision, fixed stage/category/exit, harness, PAC pin, app-role assertion,
unchanged-target check, blocker and resume action in the private issue.
Unsupported publication resumes only after a supported platform/tool path is
approved and proved in test; authorization failures need an operator decision,
not automatic privilege escalation. Do not substitute human publication,
`pac solution publish` or an unreviewed API. An equivalent API requires its own
approved exact request/response boundary and the same app-identity proof.

#### 5. Re-runs, failure handling and rollback

Serialize every deployment/recovery per logical target with
`cancel-in-progress: false`; attempts never affect solution, bot, reference,
connector, connection or environment identity. Coordinate the demo lock with
snapshot reads and operator authoring before mutation. Verify the source
revision is still the approved revision before promotion; do not deploy an
older queued run over a newer release. Dispatch has no arbitrary target URL,
bot ID or free-form tool-command input. No automatic path selection exists;
no Power Platform job runs on `pull_request`.

Before mutation, require an operator-held release record: the last known-good
**published** reviewed source revision, target mapping/settings version,
connection owner/configuration and observed published state. Draft export alone
is not a published rollback baseline. Refuse demo promotion when baseline or
recovery access is missing, published state is ambiguous, or there is unrelated
unreviewed draft drift. Privately validate and pack the recovery revision before
changing anything. Never retain a raw demo export as future deployment source.

Recovery is a separate manual `recover` dispatch, not an automatic failure
handler. It revalidates and imports the recorded baseline with auto-publish
disabled and verifies the restored graph/settings and unchanged publication
marker. It does not publish. If the recovery table calls for republishing the
baseline, inspect the restored draft, then separately dispatch `publish` with
`source_revision` set to that baseline. Pending/unknown server operations,
unreviewed settings changes or failed recovery checks need the operator;
cleanup still runs and the run stays failed. Never delete or recreate mapped
objects to make a recovery pass.

| Failure point | Required behavior |
| --- | --- |
| Preflight, mapping, settings or pack failure | No import and no publication. Clean private staging and fail. |
| Import failure, partial import or timeout | Never advance to publish. Read the operation's terminal state privately; a timeout is not proof of failure or atomic rollback. Verify the prior published state, then reconcile draft/connectors/references/variable values from the known-good revision and settings only after the operation is terminal. |
| Post-import validation failure | Leave publication gated; restore the known-good draft and bindings with auto-publish disabled. Verify the previously published revision still answers. |
| Publish failure or timeout | Read published state before any retry. If the intended revision is already live, verify it; otherwise recover the prior known-good revision and explicitly republish only after validation. If state is unknown, stop for the operator rather than blindly retrying. |
| Recovery or cleanup failure | Keep the run failed, stop further promotion and report a fixed recovery/cleanup category. Record the blocked operation and authorized resume action; do not claim rollback succeeded. |

An unmanaged solution import is not a transaction across connectors, connections,
agent drafts and published channels. Reimporting old source does not necessarily
remove newly added components or undo connection-level changes. No solution
uninstall, broad customization publish, connection deletion or environment
restore is automatic rollback. Prove bounded prior-revision recovery and
new-component handling in the sandbox before demo use; any destructive recovery
needs separate operator approval. If that proof fails, demo deployment remains
blocked. A successful rerun must resolve to the same semantic graph, identities,
bindings and intended published revision without duplicate components or
connections. Skip publication only when that exact version is already verified;
do not use an attempt number or CLI exit alone as a version check.

#### 6. Demo protection and verification recipe

This design phase runs none of the runtime checks below. Existing snapshot
evidence proves offline source/binding preservation, not import, rebinding or
publication. Read-only GitHub inspection on 2026-12-06 confirms that
`copilot-studio` permits only `main` and has only the three original setting
names; the five proposed secrets are not yet provisioned or allowlisted.

1. **Before merge, after implementation approval:** run the repository checker,
   strict local committed-archive export scan and focused adversarial tests.
   Run exact candidate materialization/settings/packing/status-admission code
   locally with PAC 1.52.1 and real, current, privately supplied target inputs.
   Exercise all actual nested fields through unpack/compare, not just fixtures;
   print stage labels only. The operator may supply an authorized read-only
   target capture, but it is verification input, never replacement source.
   If a real target input is unavailable, record that blocker; do not call
   synthetic bindings a real-input replay. On this Mac preserve corporate feeds.
2. **Workflow registration, then sandbox proof:** review and merge the
   manual-only deployment workflow before its first dispatch. The operator
   explicitly requires that order for this implementation. Until that merge,
   offline/read-only replay can proceed, but CI mutation proof is blocked.
   Never dispatch a branch against the main-only demo environment,
   loosen its policy or use Azure `ci` to bypass it. No Power Platform job uses
   `pull_request`; branch proof is approved manual dispatch only.
3. **Sandbox runtime proof, after the workflow merge:** verify
   test federation, role, target ownership, complete runtime settings and native
   connector-first bootstrap. Prove the app publishing and no-auto-publish
   boundary first. Run valid import, exact graph/reference/endpoint readback,
   explicit publish and fresh-conversation checks. All three paths must work:
   shared Foundry connector, Order tools MCP and Logistics A2A. Setting variable
   values is not proof that any consumer uses them. After merge, repeat on main
   before demo promotion. The first separately authorized main deployment,
   guarded by rollback, supplies the exact demo app's proof; no demo app is
   registered in the sandbox. A merged workflow is eligible for proof, not
   already proven.
4. **Negative and repeat tests, sandbox only:** malformed/missing settings must
   fail local preflight; separately bypass only that test preflight in a
   reviewed test harness to submit an invalid connection binding to the real
   importer. Prove import fails, publish is never called and the prior published
   version and answer remain unchanged. An unexpected successful import fails
   acceptance. Inject partial/timeout/post-import/publish failures and demonstrate
   the recovery table. Repeat the identical revision/settings and prove no
   duplicate objects or unintended publication. Test rollback to the prior
   revision and verify both draft/bindings and published behavior.
5. **Before demo promotion:** operator approves the exact tested revision and
   a demo maintenance window, confirms no concurrent authoring, validates the
   known-good published baseline and recovery access, and captures read-only
   answers for all four back ends. Recheck all three references and the Foundry
   connection owner/project/API-version settings; two Foundry tools still use
   ADR 0005, version unset, not the Activity path. No back-end reset is performed
   by deployment.
6. **After demo import/publish:** privately confirm the intended published state,
   unchanged stable demo identity, four tools, three references and actual target
   endpoint bindings. In a fresh Studio Preview conversation, README prompt 1
   must identify Customer Care agent, retrieve the credit-policy conditions
   through the Foundry connector and return the expected credit request
   eligibility conditions and exclusions.
   Re-run the four read-only back-end questions to cover the other paths.
   Preview alone does not prove the published version: the operator must also
   verify a fresh presenter conversation on the already-approved published
   surface and confirm no unexpected Connection Required card.
7. **Separate full surface acceptance:** coordinate any Teams/Microsoft 365
   checks with the surface owner; do not alter installation, channel sharing
   or organization approval. Use only the replacement tenant's approved session
   and bridge, never the original session. Microsoft 365 Copilot five-prompt
   runs occur only 00:00–18:00 America/Chicago, with the README reset before each
   authorized surface run. Those resets and write prompts are separately
   authorized acceptance actions, not deployment behavior. An unavailable
   window or consent is a blocker with a scheduled human resume action, not a
   watcher. Record stage outcomes only, without transcripts/screenshots/raw logs.

The Foundry connection's human owner must recreate or reauthenticate it if it
expires, privately update the affected target's binding secret if its identity
changes, and repeat preflight and acceptance before deployment resumes.
Import/publish success cannot override a failed demo check. Stop promotion,
apply only the proved recovery path and report whether the prior published
answer was actually restored.

#### 7. Parallel work and blocker records

**Approved to start now:** the following implementation work does not
depend on remaining snapshot-PR acceptance: exact secret/settings validation,
the deployment-only no-auto-publish projection, offline pack/compare,
checker/wrapper/status extensions with adversarial tests, dependency-package
design, deterministic rerun/recovery tests, and a manual-only workflow
plus connection-owner runbook. All still require real-input replay before merge
where they add or tighten a data/execution filter. They may be prepared in
parallel with remaining snapshot acceptance. Sandbox provisioning and the
separately authorized one-time operator bootstrap are complete. Snapshot
acceptance is complete. Sandbox CI-deployment proofs await operator review
and merge of the manual workflow.

The sandbox's complete target identities and connections are now read back.
Remaining runtime proofs include CI-app access to the non-shareable Foundry
connection; pinned CLI/harness app publishing; no-auto-publish behavior for an
existing published revision; CI-identity import, rebinding and recovery; and
post-deploy published answers. Each is **unverified**
unless the verification above supplies evidence. Record the blocked stage,
dated evidence, required external decision/capability, and the precise resume
action. Do not infer platform support from documentation for a different harness.
Implementation is approved; resume sandbox runtime proofs only after the
operator merges the manual workflow, on the corresponding authorized target
and approved revision;
demo-capable identities remain main-only.
Do not poll, schedule or create a watcher for any gate.

#### 8. Implementation and provisioning record — 2026-12-06

The sandbox environment and Dataverse database are ready. The isolated test
application/service principal, immutable-subject federation and sandbox
application user are provisioned; the user's sole assigned role was read back
as System Customizer. The GitHub test environment has exactly the approved
`main` and `issue-*` branch policies and the three authentication/target
secrets. No demo app registration, demo setting change, approval protection
rule or agent publication was performed.

The sandbox access group is created, attached and read back on the sandbox.
The operator authorized automating the first-use Power Apps consent later on
2026-12-06. That consent is complete. The sandbox Foundry User Login connection
was created with the existing project endpoint and the already-signed-in
operator; its Connected status persisted after a sandbox-page reload. No
credentials or MFA were requested or entered.

The operator then authorized the reviewed sandbox bootstrap. The two native
custom connectors were imported first from an exact connector-only projection:
ten unpacked members and nine archive members, with no bot, tool-component,
connection-reference or publication payload. Their hosts were read back as the
existing Azure back ends. The MCP and A2A connections were then created through
the approved browser session; all three connections report Connected, without
credential or MFA entry. No back-end write operation or conversation was run.

The target agent was imported from the complete reviewed source with both
publication flags false. The private readback confirms an unpublished agent,
four tool components, three real connection bindings and three current
environment-variable values. All eighteen identity values now come from the
actual target graph. The five materialization environment secrets are populated
with those validated mappings and current endpoints; the test environment has
exactly the eight allowlisted setting names.

The independent implementation provides exact eight-setting validation,
deployment settings generation, the one-boolean no-auto-publish projection,
private offline PAC pack/unpack/comparison and cleanup, finite ordered status
admission, and recovery decision fixtures. The checker retains its existing
quiet-job boundary and adds only the five exact names and two literal offline
operations. Snapshot/login retain their original required settings. Local Mac
operations reuse the single pinned PAC installation instead of creating a new
keychain identity. Local cleanup preserves the operator's keychain sign-ins;
runner cleanup still clears its transient authentication profiles.

Pinned PAC replay of the current checked-in source with synthetic target
bindings passed preflight, materialization, pack, roundtrip and cleanup.
An earlier deliberate source-drift revision was rejected at materialization;
the independently merged source restoration now passes. These are source/tool
proofs, **not** successful real-target binding replay. PAC orders the two
connector root declarations by their mapped names; fixtures preserve that order.
The exact comparison rejects a reordered or otherwise changed graph rather
than normalizing arbitrary input into validity.
An earlier exact wrapper replay also accepted the real sandbox app, tenant and
target URL through those stages, with explicitly synthetic unresolved bindings
and endpoints. That partial replay was not complete target evidence.

After the bootstrap and independent target readback, both exact wrapper
operations ran with all eight current real sandbox settings and no synthetic
substitutes: **preflight: success; materialize: success; pack: success;
roundtrip: success; cleanup: success**. Private staging was removed. This
satisfies the new filters' real-input replay requirement for the tested code,
not the separate CI-app import/publication acceptance.

The bootstrap used the documented Dataverse import actions under the
operator's existing sign-in.
Before the entity-XML correction, the asynchronous import reached terminal
failure with a source-control XML wrong-child-node error and no agent created.
The corrected package imported successfully with the same object identities.

The offline implementation merged first. At that stage, the separate manual
workflow still awaited operator review and merge. Its next step was to verify
CI-identity connection access and execute the publishing/no-auto-publish,
failure/re-run/recovery and published-answer acceptance recipe above in the
sandbox only.
Publication under the CI app, existing-published-revision protection,
connection access/expiry, partial-failure recovery and published answers remained
unverified by that offline phase; operator bootstrap and recovery fixtures do
not prove them. The later authorized runtime evidence follows below.
The synthetic transaction fixture retains distinct candidate, baseline and stale
source content. After partial import or publish failures, it checks exact
baseline draft/settings restoration, repeat recovery without publication, and
separate baseline publication after a failed publish.

The manual workflow's read-only response filters were replayed privately on
current sandbox records: **publication marker / reference bindings / variable
values / application-user roles / human-identity rejection / native source
graph comparison: success**.
Real readback exposed the system user's additional native `ownerid` field.
The request now explicitly selects it and requires it to equal the selected
user identity; the focused regression rejects unknown fields instead of
weakening row admission generally. These operator-authorized GETs prove input
compatibility, not CI-app access. The exact native-source comparison additionally
exercised the three bounded server equivalences above; source/snapshot and
offline comparison remain unchanged. No workflow dispatch, import, publication,
recovery mutation or answer conversation ran in this workflow implementation
phase; those proofs followed the operator's merge.

##### Sandbox diagnostic proofs — 2026-12-06

After the manual workflow merged, authorized sandbox CI runs proved import
without publication and an identical re-import. Separate publication initially
failed because PAC's schema-name lookup did not find the mapped agent.
Selecting its validated native record GUID fixed the CI command. Full
transaction verification then exposed the native published-flag difference;
the bounded readback rule above now passes real published input and rejects
the same override in an unpublished comparison.

Under the test app's sole System Customizer role, the corrected separate
publication passed **preflight / materialize / pack / roundtrip / target /
publish / verify / cleanup**. Native inspection confirmed terminal synchronized
publication. No privilege grant or interactive CI fallback was needed.
The pinned macOS CLI has a separate status-response parsing defect; its
nonzero exit can follow successful server publication and must not trigger a
blind retry. The pinned CI runner completes the command successfully.

The original sandbox answer failures were native tool-registration failures:
JSON-form tool data did not register the four tools. A representation-only
native YAML repair restored them. Actual read-only sandbox draft Preview
checks passed for **Customer Care agent / Supply Chain agent / Order tools /
Logistics agent**. These results do not prove a published channel or connection
expiry behavior, and do not authorize any channel change.

An isolated, non-merge proof branch imported a harmless description-only
candidate, then deliberately failed verification after the real import
succeeded. Private native comparison confirmed that the distinct candidate
had reached the draft while the known-good published marker stayed unchanged.
A separate CI recovery passed all stages and restored the exact baseline
graph/settings; an independent comparison rejected the failed candidate.
This proves recovery from a post-import transaction failure against an
unchanged published baseline, not a fault inside the native importer or a
partially completed publication. Those cases and published-surface acceptance
retain their separate verification requirements. No demo change occurred.

## The Microsoft 365 app package

### Boundary contract — approved deltas on 2026-12-06

On 2026-12-06, the operator approved the Agentic Mesh package field mapping and
starting offline validator tooling and synthetic fixtures. A later decision
that day superseded seven-day artifact retention: **no public ZIP and no package
artifact; publish validation stages only**. The presenter downloads the package
privately from Studio when needed. The future public destination is
`bradcstevens/copilot-agentic-mesh-demo`; page paths below are proposed.
Live acquisition, deployment and publication remain separately gated on Front
Door deployment readiness, public-repository readiness and operator approval.
This work does not drive the Front Door, publish, install or change settings.
The separately authorized read-only download/replay is recorded below.
Statements marked **unverified** are closed gates, not permissive defaults.

#### Package and public identity

The input is the ZIP generated for the **already-published Front Door** by
Copilot Studio's **Teams and Microsoft 365 Copilot** channel, through
**Build → Teams + Microsoft 365 → App manifest → Download .zip** in the current
Studio harness. The classic documented route is **Availability options →
Download .zip**. The agent-level **Download** exports a definition, not this
package. The input is not the Power Platform
solution ZIP, the portable solution manifest, a Foundry package, or a newly
created bot. Microsoft's [channel documentation](https://learn.microsoft.com/en-us/microsoft-copilot-studio/publication-add-bot-to-microsoft-teams#download-the-teams-app-manifest-for-an-agent-advanced)
documents that interactive download. An app-identity download route, its
permissions and its exact response are **unverified**; no undocumented endpoint
or browser-session credential may substitute for it.

Acquisition must bind the bytes to the intended published agent and release,
using independently obtained published-channel metadata. The expected bot
registration identity is not inferred from the downloaded manifest itself.
Independent private channel evidence matches the replayed bot identity.
The complete mapping of package app, custom-engine, builder-agent and
Dataverse bot record identities remains **unverified**. App-package version
and solution version are distinct; equality is not assumed. Missing authoritative
identity or release evidence blocks complete validation; upload is never permitted.

[ADR 0003's presentation identity](adr/0003-public-demo-identity.md#presentation-identity---updated-2026-12-06)
is canonical. The operator approved these package-specific fields on
2026-12-06; this is not evidence that the live package already matches:

| Manifest field | Approved exact permitted value |
| --- | --- |
| `name.short` | `Agentic Mesh` |
| `name.full` | `Agentic Mesh` |
| `description.short` | `One conversation. Connected agents. Visibility and control.` |
| `description.full` | `A Microsoft platform demo for multi-agent orchestration, interoperability, and governance. Agentic Mesh demonstrates how a primary agent in Microsoft 365 Copilot can coordinate specialized agents and business tools across Copilot Studio/Power Platform, Microsoft Foundry, and external ecosystems. It combines Microsoft Agent Framework where appropriate with MCP and A2A integration patterns. The evolving demo goes beyond connecting agents to show how organizations can evaluate quality, trace execution, observe behavior, manage identities, and govern their agent ecosystem through Microsoft Foundry and Microsoft Agent 365—with extension paths to agents hosted on AWS, Google Cloud, and other platforms.` |
| `developer.name` | `Agentic Mesh` |

The full description is the operator's subtitle, one space, then the reusable
description verbatim. It fits the manifest's full-description limit; the tagline
fits its short-description limit. Do not truncate either or substitute the
subtitle for the tagline.

On 2026-12-06 the operator selected
`https://github.com/bradcstevens/copilot-agentic-mesh-demo` as the public URL
base. Propose these exact suffixes:

| Manifest field | Suffix appended to the approved repository root |
| --- | --- |
| `developer.websiteUrl` | `/blob/main/README.md` |
| `developer.privacyUrl` | `/blob/main/docs/ci.md#package-privacy-notice` |
| `developer.termsOfUseUrl` | `/blob/main/docs/ci.md#package-use-terms` |

The validator pins this exact root and these paths; it never learns the root
from the downloaded manifest. Public accessibility is **unverified** until
the new repository exists and its public pages have been checked. Paths need
operator review; the old source repository is not an allowed substitute.

Review **every identity surface**, not merely the short app name:

| Surface, when present in the selected schema | Admission rule |
| --- | --- |
| Names, descriptions, developer name; localized overrides; titles/descriptions in any supporting agent file | Exact approved public literals only. Localization and supporting files are initially excluded, rather than admitted as unrestricted strings. |
| `developer.websiteUrl`, `developer.privacyUrl`, `developer.termsOfUseUrl`; any public help/site references | Exact repository-relative URL mapping above. Public availability and policy-page suitability remain **unverified**; placeholders or guessed addresses cannot pass. Project/repository references must use the ADR's public project identity. Only the approved future-public URL base is permitted, not arbitrary private source links. |
| Top-level `id`, every `bots[].botId`, `webApplicationInfo.id` and `.resource`, and identity/reference fields in `copilotAgents` if present | Typed, field-specific equality with independent published-channel metadata. These identities are different roles, not interchangeable GUIDs. Exact fields and cross-field mapping are **unverified** until private inspection. Permit only those required to install this package. |
| `validDomains`, scopes, permissions, authorization declarations and channel/capability flags | A finite reviewed value set for this exact Front Door channel configuration; no arbitrary host, endpoint or requested privilege. The private native replay freezes observed values; approval of a distribution profile remains **unverified**. |
| Icons, icon paths and embedded image metadata | Exact reviewed assets and paths with the public identity; image text/metadata is part of review, not an identifier exception. |

Any other identity-bearing or user-visible field needs explicit classification
before admission. A schema-valid string or GUID alone proves neither identity
nor permission to publish it. A mismatch fails; validation never renames or
repairs the downloaded package.

#### Protected data, producers and execution paths

Only the authorized operator and trusted run may read acquisition inputs,
published-channel metadata, raw ZIP bytes, rejected content and tool output.
Authentication app/tenant IDs, environment/connection identifiers and endpoints
remain private runtime settings. Apply
[ADR 0006](adr/0006-mask-runtime-settings-before-runner-logs.md): same-named,
explicitly allowlisted environment secrets, OIDC authentication, and
`scripts/ci-private-command.py` for every tool in the quiet job.
Additional setting names, wrapper operations and actions need reviewed
checker/wrapper allowlist extensions before use.

Producers include checkout and dependency bootstrap, inherited runner settings,
federation, published-channel metadata reads, download responses/redirects,
ZIP headers and members, JSON/schema parsers, icons, artifact transport and
operator attestations. Treat their output and failures as untrusted. Pin the
toolchain and schema locally; disable remote schema/reference resolution.
Inherited environments, startup hooks, action inputs and tool stderr are
inside the boundary, not exceptions to it.

The future workflow is manually dispatched, never a Power Platform or
Microsoft 365 `pull_request` job. It uses the approved quiet-job shape:
literal runner, bounded timeout, stable concurrency group, explicit minimal
permissions, approved checkout without persisted credentials and literal
wrapper operations. Grant `id-token: write` only for federation. State the
exact YAML keys, conditions and any `needs` ordering with adversarial checker
fixtures before implementing that workflow.

Acquisition uses authentication; **validation uses no secrets**. Map runtime
secrets only to acquisition/authentication steps, not the validation step or
job-wide environment. The validator runs offline with a fresh allowlisted
environment and no tokens, secret-context references or authentication calls.
Pass the independently captured expected identity/release through a private
run-local handoff, not command-line arguments, logs, workflow outputs or an
uploaded settings file. That non-credential comparison input is still protected
data. Remove authentication state when acquisition ends; clear all private
staging on success, failure and cancellation through unconditional cleanup.
No Azure resources are needed.

#### Validation without package publication

Microsoft's [app manifest reference](https://learn.microsoft.com/en-us/microsoftteams/platform/resources/schema/manifest-schema)
defines a ZIP with a JSON app manifest, icons and, for some capabilities,
supporting files. It does not establish this Front Door's exact package shape.
The actual `manifestVersion`, matching official versioned schema and complete
member/field inventory for a future approved distribution profile are
**unverified**. Private replay observed a four-member native `1.24` shape;
that observation is not permission to publish its builder metadata.
Review a finite package profile before CI wiring:

1. Require one root `manifest.json` and exactly the color/outline PNG members
   referenced by its `icons` fields. Freeze their exact filenames, bytes,
   dimensions and metadata after visual review. Admit no directory wildcard
   or optional extra file. A supporting agent/localization file is excluded
   until its exact path, schema, fields, references and public text are reviewed.
   The separate private-native profile admits `packageMetadata.json` only for
   inspection; its builder/owner/environment fields never leave private staging.
2. Pin one official schema matching the observed `manifestVersion`, with all
   referenced schemas pinned for offline validation. Compare `$schema`, if
   present, with that exact approved URI; never fetch a supplied URI or select
   a newer schema automatically. Upstream schema validation is necessary but
   not sufficient: the package profile closes every object and nested field,
   with explicit types, cardinalities, enums and identity checks.
3. Bound compressed/expanded sizes, member count, per-member sizes and
   decompression before parsing. Concrete bounds are part of the reviewed
   profile; production coverage of the selected bounds remains **unverified**
   after a single sample. Admit only
   canonical relative ZIP paths and the selected ZIP representation, with
   unique members and no case/Unicode aliases, links, traversal or trailing
   payload. Read bounded members directly rather than extracting arbitrary
   paths. Unknown ZIP features, encodings and future files fail closed.
4. Decode the manifest as strict UTF-8 JSON with duplicate-key rejection and
   exact scalar types. Require canonical paths and approved Unicode text;
   never trim, case-fold, decode repeatedly or normalize an unknown value
   into an accepted one. Decode an identifier only by its declared type,
   require its approved canonical representation, and compare within its
   declared identity role. Unknown fields, malformed values and unsupported
   representations reject the whole package.
5. Apply all approved identity literals, independent bot/app/release equality
   checks, capability restrictions and exact icon checks. Complete every
   stage before recording validation success. Missing independent app/release
   evidence remains **unverified**, not an inferred match. Neither a partial
   check nor a tool's successful exit authorizes distribution.

Every filter is an allowlist from its first implementation. Unknown future
content fails the whole validation; it is not silently stripped.

#### Publication, useful output and human steps

**No Microsoft 365 package artifact is permitted.** The operator's later
2026-12-06 no-ZIP decision supersedes the earlier seven-day artifact plan.
CI publishes only fixed validation-stage results. The presenter performs a
private Studio download when needed; no catalog write, deployment or installation
is implied. A public repository's artifacts are available to signed-in GitHub
readers and are not private storage.

The original ZIP remains the protected **installable packages** data kind,
not diagnostics, source or sanitized evidence. Native builder metadata includes
owner/environment identifiers; its presence is not authorized by the exception
for identities required to install an app. Redaction/repacking is not a workaround.
Never commit the live package, raw manifest, expected-identity handoff or
rejected files. Never send them through `scripts/ci-artifacts.py`, which
currently accepts only Azure diagnostics with run-owned inventory.

There is no package-upload path, raw-download artifact, diagnostics artifact,
retention period or publication candidate. Validate bounded original bytes in
private staging and delete all private acquisition/comparison material on
success, failure or cancellation. Bind stage evidence to trusted GitHub source
and run/attempt provenance, never Microsoft identifiers or package digests.
The release-acceptance handoff must consume stage evidence rather than a ZIP;
end-to-end handoff wiring remains **unverified**.

Re-runs target the same
published agent/version, with no bot creation, import, republish or automatic
upgrade. If that release cannot be obtained, fail rather than substitute the
latest package. No bot creation, import or publication is authorized.

Useful logs/summaries contain only fixed stage/status labels and allowlisted
failure categories: acquisition, schema, contents, identity, icons, upload,
cleanup and human-step status. No parser exceptions, offending values, member
names, tool streams, counts or free-text operator input reach them.

| Operation | Access boundary and workflow record |
| --- | --- |
| Download from the published Studio channel | Interactive download is documented; app-only download is **unverified**. If unsupported, fail acquisition with a fixed blocked category and record `package-download: human-required`. An operator's separately approved private download/replay does not prove app-only CI acquisition. |
| Upload to the organization's Teams app catalog | **Delegated/operator-only.** [Microsoft Graph catalog publication](https://learn.microsoft.com/en-us/graph/api/teamsapp-publish?view=graph-rest-1.0) lists application permissions as unsupported. Record `catalog-upload: human-required`; this workflow performs no catalog write. |
| Microsoft 365 Copilot deployment, acquisition or installation | **Delegated/operator-only for this contract.** Record `copilot-deployment: human-required`. The [package publication reference](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/api/admin-settings/package/copilotpackagepublishresult-publish) requires delegated context for installation and warns that proposed beta application support is not deployed backend evidence. Do not equate metadata read access with deployment access. |
| Consent, audience selection and surface acceptance | Explicit operator approval and separately authorized human execution. Record each as `human-required`, later `human-completed` only after a private attestation bound to the exact release. A green validation run is not deployment or surface-acceptance evidence. |

Human steps are fixed checklist entries in the workflow summary, not automated
approvals, user-token secrets, device-code sessions or retries awaiting a person.
Pending human work leaves release acceptance incomplete. This phase performs
none of those steps and changes no platform or repository setting.

#### Verification recipe and resume gates

1. **Approve:** the identity mapping, no-package-artifact policy and repository
   URL base above are approved on 2026-12-06. Review the proposed page paths and
   intended release; live work waits for deployment/publication readiness
   and explicit operator approval. Offline tooling may proceed now. Privately verify
   download support and the authoritative channel-identity mapping; an
   unsupported app-identity download is a blocker with a documented permission
   result and resume action, not permission to change authentication.
2. **Offline proof:** commit a fully synthetic accepted package and focused
   rejected variants: wrong name/description, mismatched bot/app/release,
   missing/wrong icons, extra files/fields, duplicate keys/members, path
   aliases/traversal, malformed/oversized ZIP/JSON, encoded private sentinels
   and an unknown future capability. Independently define expected outcomes.
   Inject failure at every stage and replacement between acquisition/validation;
   prove zero package uploads and no private sentinel in logs or summaries.
   Check secret-free validation and inherited-setting/wrapper bypass rejection.
3. **Real-input replay before merge:** after explicit read authorization and
   private sample availability, use the exact candidate validator and pinned
   toolchain on one real current package and independent published metadata.
   Exercise the no-publication policy. Record stage labels only
   in the PR; retain no raw package, identity or parser output there. A synthetic
   pass is not this evidence. Schema/profile adjustments require fresh replay.
4. **Live proof, later:** after deployment readiness and operator authorization,
   verify a publish run yields only validation-stage evidence, inspect the
   package privately, and prove a retry stays bound to the same agent/release.
   This remains **unverified**. Surface testing belongs to separately approved
   acceptance: only the authorized replacement-tenant browser session, the
   [README reset](../README.md#before-presenting-reset-rehearse-present-replay)
   before each surface run, and Microsoft 365 prompts only from 00:00 to 18:00
   `America/Chicago`. Leave the original tenant session untouched.
5. **Source publication:** run the repository checker and strict local export
   scan on the exact candidate commit using local naming configuration, with
   no missing-name override; the reviewer and operator repeat the strict scan.
   Synthetic fixtures contain no operational identities. CI's source scan may
   skip only the unavailable private name rule.

**Parallel work authorized on 2026-12-06:** validator/profile tooling, synthetic fixtures,
offline schema pinning and quiet-wrapper/checker/publication-gate tests can be
built without a successful Front Door deployment. Exact schema/member inventory,
end-to-end acquisition and complete release mapping remain gated on authorized
metadata access; publish-trigger wiring and live stage-evidence proof additionally
need deployment readiness. No pending gate authorizes a watcher or a Front Door
change. For each blocker, record evidence and the concrete resume action, then
stop that path.

#### Offline tooling started on 2026-12-06

`scripts/m365-package.py` implements the independent bounded-content and
identity-replay seam using Python 3.12's standard library. The committed
[synthetic fixture](../.github/fixtures/m365-package/README.md) represents a
complete documented Teams manifest shape with independently authored expected
public text. Tests materialize random synthetic identities and PNGs in memory.
This synthetic `1.17` profile is **not** a downloaded/current Front Door package
or official JSON Schema validation, and never selects the native schema.
Distribution-profile approval remains **unverified** despite the separate
private native replay below.

The closed synthetic profile admits exactly `manifest.json`, `color.png` and
`outline.png`, fixed 1980 ZIP timestamps, stored or raw-deflated content with no
extra headers/comments, and exact manifest fields, scalar types and list
cardinalities. Bounds are 2 MiB per archive, 64 KiB for the manifest and 256 KiB
per icon. Icons are exact privately supplied reviewed bytes; this synthetic
profile accepts only metadata-free 192/32-pixel RGBA PNGs with one IDAT stream.
The tests' transparent images are test assets, not proposed production branding.
These are conservative **test-profile** bounds and representations, not
confirmation of the unverified live-profile bounds above.

The offline API takes package bytes, independent app/bot/version expectations,
the trusted repository root and exact icon bytes. The CLI accepts only a bounded
UTF-8 JSON envelope on stdin with keys `package`, `expected`, `icons` and
`repository_root`. `package` and each of the two icon values use strict base64;
`expected` has exactly `app_id`, `bot_id` and `version`. No runtime setting or
package content belongs in arguments or the environment. It prints only fixed
stage labels. A rejection exits 1; an accepted synthetic replay exits **3** with
`package publication: disabled-policy`. It never emits a candidate file or
uploads anything. No workflow, secret access, schema download or live-service
call is added. Successful validation does not change the no-package-artifact
decision.

`validate_native_replay` is a separate **private-inspection-only** API, not an
automatic profile fallback. Its `1.24` manifest and builder metadata fixtures
are independently authored synthetic replacements for the observed structure;
none of their identities or assets came from the live package. It admits exactly
the three package members plus `packageMetadata.json`, finite observed
capabilities, closed nested key sets and typed canonical private identifiers.
Builder schema names are bounded two-component identifiers, not public text or
verified agent mappings. DOS ZIP timestamps must be valid and equal across
members; only the observed creator/attributes are admitted. Metadata is bounded
to 64 KiB, under the same 2 MiB archive limit.

Native icons admit exactly IHDR/sRGB/gAMA/pHYs/IDAT/IEND with the observed
standard metadata, bounded 8-bit RGBA dimensions and standard row filters,
then require exact privately reviewed bytes. Schema validation is a trusted,
offline caller callback: the package cannot supply code, choose a schema or
enable network resolution. The callback must use the official versioned
`1.24` Draft 4 schema with remote retrieval disabled. Synthetic native tests
exercise callback invocation/failure and closed-profile rejection; they do not
pretend their test callback is official schema validation. Identity mismatch
does not skip schema, contents or icons. The API never emits a package.

Run `python3.12 .github/scripts/check-ci-m365-package.py` for the focused suite.
The existing checker self-tests discover it automatically. Adversarial tests
include hidden compressed payloads, metadata/unknown future fields, incorrect
identity and release, wrong/missing icons, type confusion and private-sentinel
output checks. Stored/deflated and compact/pretty/escaped JSON cases exercise
the documented **real-shaped but wholly synthetic** input. They do not satisfy
the exact-code-path real-current-input replay gate by themselves.

The regression suite now includes otherwise-valid duplicate-name manifests
with an earlier private sentinel and a later approved value, both literal and
escaped-key forms. Run
`python3.12 .github/scripts/check-ci-m365-package-mutations.py` for the committed
guard-removal proof: baseline success is required, then each `require` predicate
and explicit rejection raise is individually removed in an isolated project-local
copy and must cause a test assertion failure or test error. The current proof
kills all 40 explicit rejection mutations. ZIP range bounds are co-located
before member access; one shared bounded inflater validates stream termination
for both ZIP and PNG data. No bound or stream check was relaxed.

**Real-input replay, 2026-12-06:** an earlier classic-Studio attempt was blocked
by its Bing-terms acknowledgment and remained **unverified**. After the operator
authorized only that acknowledgment, resumption found it absent; no
acknowledgment, credentials or MFA were submitted. Studio's existing channel
download produced the current ZIP read-only. No Save, Publish, Submit, install
or settings operation was performed.

The exact candidate native API passed official schema, closed contents and
icons; public identity mismatched as expected while the live app retains the
old identity. Independent prior channel evidence supplied the expected bot
identity, not the downloaded manifest. Full app/release/custom-engine/builder
mapping remains **unverified**. Replay used Python `3.12.16`, jsonschema
`4.26.0`, referencing `0.37.0`, jsonschema-specifications `2025.9.1`,
rpds-py `0.30.0` and attrs `26.1.0`, with the official `1.24` Draft 4 schema,
internal references only and a registry that rejects remote retrieval.
Only stage labels enter review evidence. The ZIP, automatic download copies
and extracted replay assets are deleted after replay; nothing is an artifact.
CI acquisition, production wiring, URL availability and distribution-profile
approval remain **unverified**.

#### Package privacy notice

Offline package validation makes no service calls and publishes no package
contents or operational identities. A later authorized workflow publishes
validation stages only and retains no app package artifact. The presenter
downloads any needed package privately from Studio. Raw/rejected packages,
builder metadata and private comparison inputs are not artifacts. Operating
the agent uses Microsoft 365, Power Platform
and configured back ends under their operators' policies; this validation notice
does not replace those policies or establish their data-handling behavior.

#### Package use terms

Agentic Mesh is demonstration software, not a production-readiness or
availability guarantee. Use requires authorization for the selected tenant,
services and back ends and remains subject to their applicable terms.
This notice grants no additional software rights or service access. Package
validation alone grants no permission to install or publish the app.

## Release acceptance

### Boundary contract — approved with deltas on 2026-12-06

The operator approved the decisions in this section on 2026-12-06. The later
same-day cutover decision retains the existing private source and its history;
it supersedes the earlier in-place public-flip assumption, not the acceptance
criteria. A fresh, audited, unrelated repository becomes the
[new primary](adr/0003-public-demo-identity.md#planned-primary-repository).
Only the operator switches that new primary to public after the separately
approved audit, configuration and verification. Public visibility there enables
the required environment protection rules on this account's plan. Live acceptance
is blocked until that publication prerequisite, deployment and package handoffs
are complete. No existing approval or verification gate is relaxed.

The operator authorized the independent evidence format, synthetic fixtures
and an inert workflow skeleton in the same change. No environment creation,
repository settings/visibility change, permission grant, installation, Front
Door change or live acceptance run is authorized. Creating `acceptance` is an
operator-visible settings change and still needs separate approval.

#### 1. Release, trigger and approval boundary

A release is one published Front Door version and its already-validated
Microsoft 365/Teams package, bound to one source commit and publication run.
It is not every commit, an ephemeral Azure deployment, a GitHub Release object
or a fresh export. The source-deployment pipeline's successful publish and
package validation lead to this gate, whether publication began with a
qualifying push to `main` or a manual dispatch on `main`. No pull-request,
branch or tag run may release. A failed publish or package validation never
reaches approval. Retrying acceptance consumes the same package; it does not
repeat publishing.

The presenter approves **acceptance of that already-published release for
presentation**, not permission to publish it. Publication precedes package
download, so this gate cannot prevent an earlier publish from becoming visible.
If approval before publication is required, the pipeline needs a different,
separately approved contract.

The intended order is:

```text
publish -> validate package -> pre-checks and procedure summary
  -> presenter resets and tests each surface -> protected acceptance review
  -> validate the presenter's result record -> Teams installation/check
  -> release accepted
```

Serialize the entire publish-through-acceptance transaction for the shared
target, using the stable concurrency group `front-door-release` and
`cancel-in-progress: false`.
An acceptance-only retry must acquire the same lock and verify that the
published target still matches; a newer publication invalidates old results.
The deployment and package workflows must expose this binding before wiring
the gate. A successful unrelated Azure smoke run is not release evidence.

#### 2. Protected data, producers and readers

After the approved new-primary cutover and its operator-controlled visibility
switch, the public can read that repository's workflow logs, summaries,
package-validation stages and deployment reviews. The retained private source
and its history are not published. Outputs are publication surfaces, not private
operational storage. Before that switch, authorized repository readers can read
them; the same safe-output boundary applies now.
The package's required identity fields remain governed by
[the package contract](#the-microsoft-365-app-package); never copy them into
acceptance records. Only the authorized presenter and trusted, quiet runtime
operations read account details, real target bindings and conversations.
GitHub itself retains the reviewing GitHub actor and review time as audit
metadata; no Microsoft account identity is added to that record. The release
audit must record **who approved, when, and which GitHub run was approved**,
including its attempt and `acceptance` environment. Do not copy arbitrary
actor profile fields, email addresses or Microsoft identity data.
Render those audit fields only from verified GitHub review/run metadata,
never from a comment's claim about its author. A missing actor, approval time,
run or attempt association fails acceptance. This audit attributes the shared
GitHub account; it cannot establish whether the presenter or an agent drove it.

Private data includes presenter/account IDs, Teams catalog and installation
IDs, authentication app/tenant IDs, Power Platform environment IDs/URLs,
connections, endpoints, Graph responses, conversations and Connection Required
card contents. Protect settings before runner startup under
[ADR 0006](adr/0006-mask-runtime-settings-before-runner-logs.md): explicitly
allowlisted environment secrets, never `vars.`, with OIDC authentication only.
New Microsoft 365 setting names require a reviewed checker/wrapper allowlist
extension; none are authorized by this document. The approval-only job needs
no Microsoft settings or identity token. Azure sign-in identifiers are `ci`
environment secrets in separate Azure jobs under
[ADR 0008](adr/0008-public-ci-output-boundary.md), not variables.

Producers and execution paths include upstream publish/package/check results,
artifact selection/download, GitHub run metadata and review-history responses,
the presenter's result comment, clock conversion, Graph lookup/install output,
authentication/bootstrap and all inherited workflow/job/step settings.
Untrusted package metadata, action inputs, shell startup hooks, expression
rendering and subprocess errors are inside the boundary, not exceptions.
Microsoft 365 tools and review-record parsing/rendering use the shared quiet
wrapper; extend its finite operations and checker schemas before enabling
them. Capture both tool streams privately in memory; no raw output, exception,
debug trace, shell interpolation or diagnostic upload is an allowed shortcut.
Use pinned actions, explicit least-privilege job permissions and literal
wrapper commands. Grant `id-token: write` only to a job that authenticates;
read-only evidence jobs need no mutation permissions.

#### 3. Evidence visible before approval

Before the native review, the run summary must show fixed pre-check statuses,
the source commit and originating GitHub run/attempt, and a link to the exact
package-validation run from that release. These GitHub provenance fields
are permitted; Microsoft identities, package manifest IDs and derived identity
hashes are not. Resolve provenance from trusted run metadata, not arbitrary
URLs or supplied package names. Require:

- Repository checks succeeded for the candidate commit.
- Publication succeeded for the intended version; privately verify the target
  is still that version.
- The package producer succeeded and validated manifest schema, public
  name/descriptions, bot equality and icons. Consume its existing stage evidence,
  never a package artifact or second unchecked download/export or upload.
- Manual catalog approval, selected-user Copilot availability and access to
  the exact release on both published surfaces are confirmed. An existing
  personal installation is a precondition for testing, not something silently
  created while preparing evidence.

The summary links the [five prompts](../README.md#five-prompts) and
[reset procedure](../README.md#before-presenting-reset-rehearse-present-replay).
The presenter performs that reset, then runs `azd hooks run postdeploy` and
requires every mandatory check to pass **before each surface run**. This is
an explicitly authorized human action, not an acceptance-workflow operation.
Use a fresh conversation with the correct Front Door, send prompts 1–5
verbatim, once each, in order, and inspect each completed answer before sending
the next. Reset again between Microsoft 365 Copilot and Teams. Both runs must
start and finish in **00:00 inclusive to 18:00 exclusive America/Chicago**,
on the same Central calendar day as acceptance. Convert using the named time
zone, including daylight saving; do not hardcode a UTC offset.
Preview replay is optional supplementary evidence, never a substitute for
either published surface.

Evaluate business content and authored handling-agent/tool attribution, silent
tools with no interim prose, at most three sentences for each non-email reply,
and the complete email under 120 words with its required `Front Door:` label.
Check all credit-policy conditions/exclusions, credit request and SKU IDs,
requested/added quantities and delivery details privately against the README
and synthetic data. Publish none of the observed values or answer text.
An automatic chat header is not authored attribution.

Before clicking **Approve and deploy**, the presenter fills and reviews the
ten prompt results in the deployment-review comment. Its permitted format is
one literal ASCII JSON object, at most 4 KiB, with exactly:

- `schema`: the literal `1`.
- `attempt`: this GitHub run's positive integer attempt number.
- `m365` and `teams`: objects, each containing exactly `started_at` and
  `finished_at` (UTC `YYYY-MM-DDTHH:MM:SSZ` strings), `reset` and
  `prechecks` (each `pass` or `fail`), and `prompts` (exactly five ordered
  objects). Every prompt object contains only `result` (`pass` or `fail`)
  and `connection_required` (a JSON boolean).

JSON whitespace is permitted, but BOMs, escapes and non-ASCII input are not:
none of the allowed values needs an encoded representation. Canonical output
is compact ASCII JSON with sorted keys. Prompt position supplies its number.
The review's own GitHub run/environment
supplies release association; the comment accepts no free-text identifier,
URL, note, screenshot or transcript. `connection_required: true` records any
card observed, even if subsequently completed by the presenter. A resolved
card need not fail the prompt; an unresolved card means `fail`. Do not erase
first-use evidence. Missing/not-run results cannot be represented as passes.
Show failed or not-run cells honestly in the procedure template and reject,
rather than inventing a complete success record.

The presenter must inspect the comment for private content before submitting:
GitHub stores it immediately. A later verifier cannot retract a leaked value
or make the original review private. Rejected comments are never copied into
another output; validation is not a sanitizer for the native review itself.

GitHub's review comment is optional and is **not** a required evidence form.
The presenter sees and checks the completed record in that comment before
approving; the pre-review summary contains the procedure and unfilled matrix,
not fabricated automated prompt results. After native approval, a read-only
verifier must retrieve that presenter's review for this environment and
attempt, validate the entire comment and provenance, and only then render
the canonical result matrix in the summary or permit further operations.
Approval with an empty, malformed, stale, incomplete or failing record does
not accept the release. Review-history/attempt association and wrapper support
are **unverified** implementation prerequisites, not existing capabilities.
The independent offline validator checks only the bounded record against
caller-supplied attempt/publication/current-time context. It does not retrieve
a review, authenticate the presenter, approve anything or establish provenance.

#### 4. Exact environment policy

Approved on 2026-12-06, to configure in the new primary only after its approved
audit/verification and operator-controlled public visibility switch, with separate
approval for environment creation:

| Setting | Required value |
| --- | --- |
| Required reviewers | Exactly the presenter/operator's individual GitHub user; no team or alternate reviewer |
| Prevent self-review | **Off** (`prevent_self_review: false`), deliberately permitting the sole presenter to approve a run they initiated |
| Administrator bypass | Disabled (`can_admins_bypass: false`) |
| Deployment branch policy | Selected branches/tags; one **branch** rule exactly `main`, no tag rule; not “protected branches only” |
| Wait timer/custom rules | None; do not add a delay or an external watcher |
| Environment secrets/variables | None for the approval-only job |

**Agent rule, approved on 2026-12-06:** agents never approve deployments, never
dispatch acceptance, and never call the pending-deployments API. This includes
using the presenter's token, CLI, browser or another execution path. The
presenter alone performs acceptance and runs the prompts under their delegated
Microsoft 365 session.

Agents currently act through the presenter's GitHub account and token, so
GitHub cannot distinguish an agent from the human presenter. The operator chose
public repository protection plus this agent rule and the release audit,
not a separate agent identity or a replacement dispatch-only gate. This is a
procedural integrity limit, not technical presenter/agent separation.

This is personal acceptance, not two-person separation of duties. Turning
self-review prevention on would block the sole reviewer on presenter-initiated
runs; that alternative requires approval of a distinct initiating actor and a
contract revision, not an undocumented workaround. The repository owner can
still edit settings or workflow code; this gate is not protection against the
owner deliberately changing it.

Read-only inspection on 2026-12-06 found no `acceptance` environment, confirmed
the presenter's repository administrator access, and confirmed the source
repository was private. Those are historical observations, not proof of the new
primary's settings. Account-plan information was unavailable. GitHub documents
required reviewers for Free, Pro and Team plans as public-repository-only; support
for the required protection on the retained private source remains **unverified**
and is not the chosen implementation path. The approved resolution is an audited
snapshot in a fresh unrelated primary, followed by the operator switching that
new repository to public; the existing source stays private. Actual new-primary
public visibility, reviewer protection and policy readback still need verification
before enabling the gate. Do not create an unprotected environment or
substitute a comment-only gate.

#### 5. Normalization, outcomes and retries

Parse the complete bounded comment as strict JSON. Reject duplicate/unknown
keys, wrong types (including booleans as integers), extra text, unsupported
encodings, invalid clocks, reversed/overlapping surface intervals and timestamps
outside the permitted window/day, after the current time or preceding
publication. Require both reset/precheck
passes and all ten prompt passes. Reconstruct only the allowed ASCII fields
and fixed labels; never echo rejected input or recursively decode arbitrary
text. Verify package provenance, current publication and reviewer identity
privately. Unknown input/API shapes, missing evidence or inaccessible settings
fail closed with a fixed stage/status and allowlisted category.

- **Approve:** native approval only releases the verifier. Release success
  requires its valid record and successful permitted Teams operation. No
  caller may treat the environment's approval alone as final acceptance.
- **Reject:** GitHub fails the workflow. No installation or other pipeline
  mutation follows. This does not undo the preceding publication, the human
  reset, credit requests or add-ons; do not republish or roll back automatically.
- **Timeout/cancellation:** no acceptance and no later mutation. GitHub's
  documented native environment-approval limit is 30 days, within the 35-day
  run limit. A job `timeout-minutes` is not a shorter approval deadline.
  Stale/day-expired evidence still fails verification even if GitHub later
  allows approval. Stop and report a missed test window; resume with explicit
  authorization and fresh same-day resets/results, not a timer or polling job.
- **Retry:** keep the release/package, presenter and protected environment
  stable. Require a fresh review/result record for the new attempt; never
  reuse an earlier approval or silently reset/replay prompts. A changed
  publication requires a new release. Check before any permitted installation
  and reuse an existing exact installation; no duplicate app or bot.

Only the bounded, normalized statuses and result matrix survive. No source
snapshot, raw package re-upload, diagnostics artifact, conversation, card,
screenshot, setup file, identity inventory or new Azure resource is produced.

#### 6. Microsoft 365 boundary and parallel work

Catalog submission/approval remains a human delegated-admin step:
[Graph catalog publication](https://learn.microsoft.com/en-us/graph/api/teamsapp-publish?view=graph-rest-1.0)
does not support application permissions. Selected-user Copilot availability
also stays manual; the specific applicable delegated-only API is
**unverified**, so no unattended substitute is authorized. The acceptance
prompts and Connection Required cards need the signed-in presenter on each
surface. Document these manual steps in the README during implementation,
without changing the Front Door or its ownership in this design phase.

Graph documents application permissions for
[listing](https://learn.microsoft.com/en-us/graph/api/userteamwork-list-installedapps?view=graph-rest-1.0)
and [installing](https://learn.microsoft.com/en-us/graph/api/userteamwork-post-installedapps?view=graph-rest-1.0)
a personal Teams app. A separate CI app must not assume
`TeamsAppInstallation.ReadWriteSelfForUser.All` applies: it requires the
manifest's `webApplicationInfo.id` to match the token app. The candidate
permission for a separate installer is
`TeamsAppInstallation.ReadWriteForUser.All`, which covers list/install and
needs explicit least-privilege review and admin consent. Its reach is broader
than one presenter; constrain the wrapper to the approved presenter and app.
Actual app-identity capability, identity alignment and tenant policy remain
**unverified**. Grant nothing now. After separate approval, use the operator's
existing sign-in for consent; stop if interactive sign-in is needed. After
acceptance, the OIDC job may check/reuse or install only this release's existing
catalog app for the presenter, never submit it, grant new consent dynamically,
change availability or create another app. A failed/unsupported operation
keeps release acceptance incomplete and needs a blocker/resume report.

The evidence format, synthetic result-schema fixtures, failure tests and inert
gate-workflow skeleton do not depend on deployment, package implementation or
the public-repository cleanup. The operator authorized these parallel parts on
2026-12-06. Environment creation still needs its separate settings approval,
completed cleanup and verified public visibility/protection support.
Keep the skeleton inert: every job has a literal false condition, no job
references an environment, and there are no runtime settings, Microsoft access,
uploads or live dispatch. Agents must not dispatch even this skeleton.
Synthetic tests and format validation make no success claim for a real release.
Wiring a real gate and installation needs verified publication, the validated
same-release package handoff, the shared concurrency/provenance contract,
Graph authorization and explicit implementation approval.

#### 7. Verification recipe and remaining gates

1. Apply the approved self-review policy, agent prohibition and audit schema.
   Complete the separate audited-snapshot cutover to the fresh unrelated primary,
   let the operator switch that repository to public, then separately authorize
   environment creation and any Graph permission/admin-consent change.
   Read back the exact policy above;
   verify a non-reviewer cannot approve and branches/tags other than `main`
   cannot enter. **Unverified:** private-repository reviewer entitlement.
   Do not rely on that unsupported path: resume only after the operator's
   approved public-visibility prerequisite, not by creating an environment as
   an experiment. The audit must expose approving actor, time, run and attempt;
   it cannot prove the shared account was driven by the human.
2. Before implementation, prove review-history APIs expose the correct review,
   comment, environment and retry association using synthetic non-private
   records. If they cannot distinguish attempts, stop and revise the evidence
   transport before enabling the gate. Test empty/duplicate/extra fields,
   wrong types, encoded/unknown future input, wrong reviewer/package/run,
   stale approval, clock/day/DST boundaries and failed/not-run prompts.
   Every rejection must publish only fixed failure labels and no supplied text.
3. Use synthetic sentinels for every private setting, tool stream and inherited
   startup path. Exercise checker/wrapper allowlists and failure cleanup;
   confirm no sentinel in logs, summaries, records or artifacts. Replay the
   exact parser/wrapper path privately against one authorized real review and
   Graph response before enabling it; do not infer real compatibility from
   fixtures. This design performs no such live test.
4. With authorized settings and synthetic evidence only, prove a run pauses,
   an empty-comment approval fails before mutation, a valid approval continues,
   rejection fails without a later mutation, and cancellation/timeout never
   succeeds. Test the timeout outcome with an injected clock, not a waiting
   run. Retry must demand fresh evidence and never duplicate an installation.
   Inspect native policy and audit metadata independently of wrapper output.
5. After deployment/package blockers are resolved, separately authorize one
   real release rehearsal. Confirm the exact package/version, do the README
   reset and required checks before each surface, and record ten prompt results
   and card booleans during the allowed Central window. An earlier manual run
   is not evidence for this package. Historical hand-run evidence showed both
   accumulated add-ons without resets and later sentence/attribution failures;
   functional tool success alone is not a prompt pass. Do not waive those
   criteria or use Preview to fill an unrun Teams cell.
6. Run `python3.12 .github/scripts/check-repo.py` and the strict local
   public-export scan on the exact candidate archive, with local name
   configuration and without `--allow-missing-name-config`, before pushing.
   Reviewer and operator repeat the strict scan before publication.

The deployment and validated-package handoffs are not implemented in their
sections above; live integration is **blocked** until those producers prove
their outputs and the approved new-primary audit/verification and its operator
visibility switch complete. The retained private source is not flipped.
Resume by supplying verified same-release handoffs and public-repository
protection, then authorize environment creation, live implementation and its
rehearsal. Independent offline work is already authorized.
No live gate, result parser, protection rule, Graph permission or acceptance
outcome is claimed verified by this design.

#### Independent implementation started

`scripts/ci-release-evidence.py` implements the offline record boundary:
bounded stdin, exact fields/types, duplicate/encoding rejection, all-ten-results
and reset/precheck requirements, attempt equality, same-day Central windows,
non-overlapping surface runs and compact canonical output. Its three CLI
arguments are the expected attempt, publication timestamp and current
timestamp, all supplied by the caller. It prints only validated evidence or a
fixed failure category. This is format validation, not a live approval verifier;
no tool, token, GitHub API or Microsoft session is used. A future live adapter
must establish trusted context and stay behind the shared quiet wrapper.

Run the committed synthetic fixture and adversarial checks with
`python3.12 .github/scripts/check-ci-release-acceptance.py`.
The existing checker-self-test runner also discovers this suite. Tests cover
unknown/duplicate fields, malformed and encoded text, size bounds, type traps,
failed/incomplete runs, stale attempts, midnight/18:00 boundaries and both
daylight-saving transitions. Rejected CLI input never reaches either output
stream. The exact real-review path remains **unverified** until separately
authorized review evidence and its adapter exist.

`.github/workflows/release-acceptance.yml` is an inert structural skeleton.
Its `prepare-evidence`, `presenter-review` and `verify-and-finish` jobs each use
literal `${{ false }}` guards, empty permissions and an `exit 1` placeholder
behind that guard. The latter two have literal `needs` dependencies in that
order. There are no environments, settings, actions, uploads, command blocks or
Microsoft calls. Committed checks prove that safety shape; the workflow has
not been dispatched. Removing false guards is not authorized by this phase.

GitHub evidence:
[environment rules and plan restrictions](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments),
[approval/rejection and self-review](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/review-deployments),
[approval/run limits](https://docs.github.com/en/actions/reference/limits).

## Workflow convention checks

Run `python3.12 .github/scripts/check-repo.py` before committing a workflow.
Stage new workflow files first: the checker reads tracked working-tree files
and the index, not untracked files.

For `.github/workflows/*.yml` and `*.yaml`, the checker requires:

- Remote `uses:` references pinned to full 40-character commit SHAs; version
  comments are allowed, and local `./` actions are exempt.
- An explicit workflow-level or job-level `permissions:` declaration.
- Secret reads only through literal dot access to `secrets.GITHUB_TOKEN` or the
  non-credential runtime-setting allowlist in
  [ADR 0006](adr/0006-mask-runtime-settings-before-runner-logs.md). Literal text
  and expression string literals do not read secrets; expressions inside shell
  comments still do. Bracket access, context serialization and reusable
  workflow `secrets: inherit` are forbidden.
- A step running literal `azd down --force --purge` or invoking
  `scripts/ci-cleanup.py` when the workflow runs `azd up`, `azd provision` or
  `azd deploy`. The latter qualifies only when that snapshot of the script
  contains a subprocess call with literal `azd`, `down`, `--force` and
  `--purge` arguments. Missing or changed script content fails the workflow,
  including independent working-tree and index snapshots.

Each deploying job needs its own cleanup coverage. A cleanup step in the same
job must follow its last deployment step; cleanup in the deployment step does
not qualify. A separate cleanup job must directly or transitively `needs` the
deploying job. Shared cleanup covers multiple deploying jobs only when it
depends on all of them. Earlier, unrelated or parallel cleanup does not qualify.
Job dependencies can use literal scalar, flow-list or block-list syntax;
unknown dependencies and cycles fail explicitly.

Use block-style job and step collections, including indented or zero-indent
step lists. Plain, quoted, literal and folded scalar values are supported.
Structural flow collections, anchors, aliases, tags and duplicate keys fail
explicitly rather than hiding workflow fields.

Shell checks distinguish command positions from quoted arguments, comments and
here-document text. A here-document fed to a shell is executable; a `cat`
here-document is not. Checks recognize environment assignments, ordinary command
wrappers, condition-test commands, quoted executable names, inline shell commands
and command substitutions. Unresolved executable or azd-subcommand expansions
conservatively require cleanup rather than silently bypassing the rule.

The effective cleanup condition must be exactly `always()` or `${{ always() }}`.
Even `always() && true`, disjunctions and double negation do not qualify.
Both enclosing job and step conditions apply, and neither may use
`continue-on-error` unless it is statically false. Cleanup in the deployment job
needs its own step-level guard: a job guard does not override implicit step
`success()`. A separate cleanup job also needs its own plain
job guard. Its unguarded cleanup step qualifies only as the first step; after
setup steps, it needs its own guard.

These are deterministic syntax checks, not a general YAML, expression or shell
interpreter. Apart from static verification of `scripts/ci-cleanup.py`, they do
not follow external scripts or reusable workflows, prove that shell control flow
reaches cleanup, or prove that cleanup targets the run's environment.
Reviewers must check those details, version comments, least-privilege permissions
per job, sign-in-only `id-token: write`, and the absence of `pull_request`
triggers on Azure-touching workflows. Resource-creating workflows must finish
with `azd down --force --purge` for their run's environment under `always()`.
