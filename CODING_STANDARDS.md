# Coding standards

Implementers and reviewers apply the decisions below.
Review the judgement calls here; run `python3.12 .github/scripts/check-repo.py`
for mechanical checks before committing. `.githooks/pre-commit` runs the same check.

- Use [glossary names](GLOSSARY.md) in everything a person or the Front Door
  sees, including prompts, tool descriptions, setup instructions and replies.
  Code identifiers keep the azd service names.
- Never commit private identifiers. Describe tenants, subscriptions, accounts,
  environments and deployments by role, or use explicit placeholders such as
  `<tenant-id>`. The checker enforces detectable identifier and hostname patterns.
- Review every workflow's outputs against the
  [data and lifecycle contracts](docs/ci.md#data-and-lifecycle-contracts).
- Non-Azure checks publish only fixed stage outcomes and allowlisted
  category/path/line findings. New diagnostic paths need publication review;
  other paths use a fixed redacted label. Run builds, compilation and self-tests
  through the quiet check boundary, including failure paths. Never publish raw
  assertion details, exception text, tool streams, diffs, input records or
  deployment-bound packages. Child environments cannot inherit runner summary
  or output-file channels. Bootstrap uses the reviewed quiet literal, not
  checkout/setup actions whose output includes paths.
- Make filters that protect data or execution, including redaction, log quieting
  and workflow checker rules, allowlists: recognize permitted input and reject
  or redact everything else whole. Never enumerate forbidden forms. Test with
  adversarial input and an unknown future form.
- Preserve the distinct integration paths in
  [ADR 0001](docs/adr/0001-one-integration-path-per-back-end.md);
  do not consolidate the back ends onto one path.
- Use Entra ID only, as specified by
  [ADR 0002](docs/adr/0002-entra-id-for-every-call.md).
  Review credential flow as well as the tokens the checker can detect.
- Build endpoint URLs from the stable app FQDN, never `CONTAINER_APP_HOSTNAME`.
- Keep replies short and readable at a glance. Each reply identifies the handling
  agent or tool; the Front Door identifies itself when it answers directly.
- Store story dates as day offsets. Resolve them in `America/Chicago` at server
  startup; avoid calendar dates that expire between demos.
- Validate application behavior through postdeploy smoke checks, without a local
  application harness or unit suite. Validate checker changes with synthetic
  probes in an isolated scratch worktree.
- Use exact dependency pins. Local installs use your configured package index;
  a missing pin is a blocker, not permission to change sources or versions.
  Remote ACR builds use their build environment's default package index.
  The checker enforces sibling locks, direct-pin agreement, and constrained installs.
- When adding files to an image, keep `.dockerignore` in step; the checker enforces it.
- Pin remote GitHub Actions to full commit SHAs with version comments, declare
  permissions explicitly, and permit secret access only through
  `secrets.GITHUB_TOKEN` or the explicit non-credential runtime-setting allowlist
  in [ADR 0006](docs/adr/0006-mask-runtime-settings-before-runner-logs.md).
  Never use dynamic secret access or inherit secrets into a reusable workflow.
  Power Platform and Microsoft 365 commands use `scripts/ci-private-command.py`;
  Azure commands use `scripts/ci-azure-command.py` under
  [ADR 0008](docs/adr/0008-public-ci-output-boundary.md).
  neither tool-output stream reaches logs or artifacts. Jobs referencing the
  runtime-setting allowlist permit only approved actions and literal wrapper
  invocations, with fixed status lines and allowlisted failure categories.
  Azure paths require quiet execution even without a secret reference. Only
  diagnostic stages may defer their failure to the final cleanup report;
  destruction must never continue on error.
  Deployments need cleanup under plain
  `always()` (or `${{ always() }}`), without conditions or `continue-on-error`
  that can skip cleanup or hide failure. Cleanup is `azd down --force --purge`
  or `scripts/ci-cleanup.py` with its statically verified azd call.
  Each deploying job needs cleanup after its last deployment step, or in a
  cleanup job that directly or transitively `needs` it. Shared cleanup must
  depend on every deploying job it covers.
  Reviewers still own least-privilege permissions per job, `id-token: write` only
  where a job signs in, and no Azure-touching workflow on `pull_request`.
- A change that adds or moves image files, or changes requirements or a Dockerfile,
  needs a no-push image build per the [README recipe](README.md#verify-an-image-without-deploying)
  before merge. Record the result in the PR body. Reviewers report source review
  separately from build and deployment readiness; do not call a change deployable
  without that evidence. State the cause of a build or deployment failure only
  with its evidence: the failed operation (`scripts/deploy-failures.py` prints
  these), build log or smoke-check output. Without that evidence, say where the
  cause came from ("the implementer's report attributes this to …").
  Likewise, when a report or review says a requested step was skipped or changed
  because something was prohibited or failed, quote the instruction with its source,
  or the failed command with its error.

The checker covers customer naming, private identifiers and deployment hostnames,
requirement pins, Dockerfile index overrides, Dockerfile sources excluded by `.dockerignore`
and API-key auth markers, plus workflow action pins, permission declarations,
secret references and guarded azd cleanup. It reads
tracked working-tree text and the index, never untracked files, except the generated,
gitignored `COPILOT_STUDIO_SETUP.md` when present. That local setup may contain its
own endpoints, but not private GUIDs or account addresses. GUID exceptions cover
only the public built-in Foundry User and Monitoring Metrics Publisher roles
in their exact reviewed Bicep declarations and checker constants.
Private forbidden-name material is local Git configuration,
never tracked; absence prints a notice and skips only that naming rule.
Stage intended paths explicitly before checking new files. Passing the checker
does not replace review or an independent sensitive-content scan before publication.

## Contributing workflow

This is the canonical Git workflow for contributors and agents. Use trunk-based
development: keep `main` deployable and changes small; aim to merge short-lived
branches within 1-3 days. Prefer feature flags to long-lived development branches.

1. **Start from current main in isolation.** Fetch immediately before branching.
   Choose a unique, nonexistent sibling path and a short descriptive branch:
   `feature/<description>`, `fix/<description>`, `chore/<description>` or
   `refactor/<description>`. For example, from the clone root:

   ```sh
   git fetch origin main
   git worktree add -b chore/update-guide ../demo-update-guide origin/main
   cd ../demo-update-guide
   git status --porcelain=v1
   ```

   Replace the example names for each task. Never reuse another agent's worktree,
   switch its branch, or edit, stash or discard its work. A dirty primary checkout
   stays untouched. Do not copy private environment state into tracked files.

2. **Implement one concern at a time.** Make small, atomic, independently verified
   commits. Use `<type>: <short description>` with `feat`, `fix`, `refactor`,
   `test`, `docs` or `chore`; explain the reason in the body when it is not obvious.
   Keep refactors and formatting separate from behavior changes. Follow the
   dependency/index rules above, including organization-approved package feeds;
   a missing pin is a blocker, not permission to change feeds or versions.

3. **Inspect, stage explicitly, scan and check before each commit.** Review
   `git status --porcelain=v1` and `git diff`, then use `git add -- <intended-paths>`
   rather than staging everything. Review `git diff --cached` and run:

   ```sh
   git diff --cached --check
   python3.12 .github/scripts/check-repo.py
   ```

   Independently inspect staged content and paths for private names, identifiers,
   endpoints, credentials and generated setup/environment files. Passing a pattern
   checker is not a sensitive-content review. Run the checks appropriate to the
   change under the existing rules above; image changes need the README no-push
   builds, and application behavior needs postdeploy smoke evidence, not a local
   application harness. Record commands, tested commits, results and any gaps.
   Commit only the reviewed paths, then check status again.

4. **Review and verify pinned inputs before merging.** Open a pull request when
   publishing the branch is authorized. Pin the full feature-head and target-main
   commit IDs in the review and verification record. Review source separately from
   build/deployment readiness, and verify the exact merge candidate with required
   checks. If either input changes, refresh the review and affected verification;
   a previous green run is not evidence for a new candidate. For an external
   blocker, record the blocker, evidence and exact resume step; do other work or
   stop, never create a watcher.

5. **Preserve history and clean up only after merge.** Merge GitHub pull requests
   with `gh pr merge <number> --merge --match-head-commit <reviewed-head>`,
   only when both reviewed inputs still match and required checks pass. Use the
   pull-request path, not a direct push to `main`, squash or rebase merging.
   The head-match flag does not pin the base; recheck target-main and refresh
   verification if it advances. Do not bypass repository protections or
   force-push shared history. Record the resulting merge commit.
   After the authorized merge reaches `origin/main`, fetch it and confirm
   `git merge-base --is-ancestor <reviewed-head> origin/main` succeeds. Check the
   task worktree has no staged, unstaged or untracked work; preserve any required
   ignored environment/setup state privately before removal. From outside that
   worktree, use `git worktree remove <task-path>`, then `git branch -d <task-branch>`.
   Delete a remote task branch only after verifying the merge and confirming no
   active dependent pull request, worktree or task still needs it. Keep remote
   deletion separate from merge; omit `--delete-branch` from the merge command.
   Never force removal/deletion or remove another agent's worktree. If merge or
   cleanup is blocked, leave the branch and worktree intact and report why.

6. **Version consumer releases, not every commit.** When issuing a consumer
   release, use `MAJOR.MINOR.PATCH`: breaking contract changes increment major,
   backward-compatible additions minor, and compatible fixes patch. Curate a
   changelog with the change, grouped by consumer impact (Added, Changed, Fixed,
   Deprecated, Removed, Security), with migration notes for breaking changes.
   After required acceptance, create an immutable annotated `vMAJOR.MINOR.PATCH`
   tag on the verified release commit; keep artifact version, tag and changelog
   consistent. Publishing a tag or release requires authorization.

Git history policy does not rewrite historical wiki records or authorize a naming
cutover; preserve operational identities under [ADR 0003](docs/adr/0003-public-demo-identity.md).
It also does not replace [CI data/lifecycle contracts](docs/ci.md#data-and-lifecycle-contracts)
or [release acceptance](docs/ci.md#release-acceptance): a Git tag is not Front Door
publication or presentation acceptance. Environment changes, deployments, source
publication and repository settings still require their existing authorizations.
