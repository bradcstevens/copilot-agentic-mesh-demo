# Checker regression fixtures

Azure quiet-job fixtures cover literal operations, secret settings, inherited
hooks, renamed execution paths, unknown future forms and deferred diagnostic
failures. Legacy lifecycle fixtures now reject raw Azure execution separately;
their `forbidden_diagnostics` retain the original successful cleanup proof.
The export corpus permits only the quiet uploader's explicitly named public
action source pin in its reviewed helper, not arbitrary digest constants.
It also tests the Monitoring Metrics Publisher role's exact reviewed Bicep
declaration and checker constant, rejecting alternate paths, altered declarations,
unknown roles and appended text. The public-role placeholder resolves from the
checker's canonical constant only inside scratch inputs.

Run `python3.12 .github/scripts/check-checkers.py` from the repository root.
Python's standard library and Git are the only requirements. No workflow,
fixture shell command, Azure CLI or fixture cleanup helper is executed.
The existing CI suites substitute synthetic Azure command boundaries.

Each JSON array contains named cases with an independent expected CLI `exit`
(zero means accept, one means reject). Rejections also require a diagnostic
category, so an unrelated failure cannot satisfy the case. The runner compares
every case with the current checker, reports mismatches and exits nonzero.
Malformed or empty corpora fail rather than silently skipping their inputs.
The runner registers each required corpus and its minimum count explicitly in
`REQUIRED_CORPORA`, including the producer-inventory, public-output, deployment
and snapshot corpora, plus 177 public-primary export fixtures and the 27 Azure
quiet-workflow fixtures. Azure execution
overrides even a stale legacy exemption without needing a secret reference.
Deleting, renaming or substantially shrinking a corpus fails before
execution; new corpora must register a minimum count. Workflow rejection
expectations require a complete category such as `[workflow-cleanup]`, with an
optional `[index]` prefix; partial category prefixes are rejected.
Suite discovery recursively covers both `check-ci-*.py` and `check-front-door-*.py`.
It must equal the reviewed suite registry exactly; an unknown suite is an error,
not an optional extra. Reviewed paths survive inventory diagnostics; unreviewed
names are redacted, never copied into public logs.

`files` maps scratch-relative paths to UTF-8 input text; null means absent.
For repository cases, these inputs are staged in an isolated Git repository.
After the checker sources are staged once, each case stages only the workflow
directory, synthetic workflow registry and fixture scripts directory, including
deletions. Generated checker files cannot enter the index or make outcomes depend
on the checkout path embedded in Python bytecode.
Optional `working_files` overwrite them after staging, testing the working tree
and index independently without changing the caller's index.
Each corpus has an explicit synthetic job-class context. Legacy Azure
structure/action/export controls use `azure-exempt`; quiet corpora use
`quiet-check` or `quiet-wrapper`. The runner supplies a scratch workflow registry
for those contexts, including export controls. An optional `workflow_registry`
object overrides the complete synthetic registry to test mixed classes, missing
or stale registrations, and unknown job classes. It never changes the live
repository's registry.
For export cases, optional `prefix_bytes` add literal bytes before each file.
Every export runs twice: strict mode with synthetic naming configuration, and
CI mode without naming configuration. Strict mode does not read or change the
operator's naming configuration.

Digest, GUID, account-address and hostname inputs use explicit synthetic
placeholders. The runner expands `<hex-N>` and `<upper-hex-N>` to repeated fake
hex digits, and expands `<synthetic-guid>`, `<synthetic-email>` and
`<synthetic-host>` only inside the scratch copy. This keeps fixture digests
outside real workflows from accidentally depending on the action-pin exemption.
Issue-number placeholders expand to the synthetic numbers 58 and 59 only in
scratch inputs, so negative-reference tests do not embed private references
in the exported corpus; HTML character-reference inputs remain literal.
Public-primary cases explicitly select their scanner profile. They cover public
agent guidance and issue references, unreviewed repositories, missing links,
encoded references, traversal, documentation hosts, internal paths, absent private
configuration and scanner self-scanning in both
profiles. `include_scanner` copies the current scanner into the synthetic export;
`missing_name_config` requires strict rejection rather than the public CI override.
The synthetic private-repository placeholder expands only inside scratch input.
Raw-content, API, unknown future entry points, JSON/HTML/percent representations,
exact-page/query/anchor boundaries and decoding nonconvergence are rejected.
Convergent approved URLs and a fixed point reached in the fourth round pass.
The host-span probes include all four review backslash cases, mixed and repeated
separators, case changes, embedded host tokens, userinfo, literal and encoded
spacing, controls and framing. Decoding cannot discard a reference suffix.
Approved separator/host-case variants and ordinary Markdown framing still pass.
The host-control matrix ports thirty review cases: five namespaces, each split
by literal TAB/CR/LF or JSON/percent/HTML-encoded TAB. Further probes cover
prefix splits, CRLF and approved URLs, plus raw and decoded character hygiene,
including bidi, zero-width, soft-hyphen, fullwidth and ideographic-dot forms.
Both archive profiles reject reconstructed hosts. Forbidden payload characters
are constructed only in scratch inputs.
Both profiles apply those same character and reference checks to exported paths,
including encoded hosts, invisible characters and allowed-path controls.
The deliberately over-budget HTML character-reference fixture is constructed
only in scratch input, not exempted from the public scanner.
Scratch directories are unique children of the checkout and are removed on exit.
Fixtures are never stored in the live workflows directory.

## Provenance and policy

The workflow corpus preserves the recovered 263 workflow cases and two
working-tree/index cases, including all 118 numbered review-ledger cases and
27 cleanup-ordering cases. It adds the earlier prose review's literal examples
and controls, seven additional ordering cases, and independent action-pin
snapshot checks. The original first review's individual scratch files were not
retained; its published failure classes are reconstructed rather than claimed
as a byte-identical recovery.

Runtime-setting cases permit only the three explicit non-credential Power
Platform secret names through dot access in same-named environment mappings.
Arbitrary action inputs and direct interpolation into script blocks reject under the quiet
output policy. Other names, context serialization, bracket access and
inheritance remain forbidden. The token's bracket-access case now rejects
under this explicit policy change.

Private-output cases enforce the entire-job boundary, including root-inherited
and later-step references. Only the reviewed quiet bootstrap and canonical
single-wrapper commands are accepted. Raw identity or installer actions,
third-party and local actions, reusable forwarding, command chaining,
substitution, extra arguments, redirection and shell/directory overrides reject
with `[workflow-output]`. The wrapper suite exercises real synthetic child
processes, never Power Platform, to verify both output streams stay private.
The mixed Azure/Power Platform case explicitly registers both jobs as quiet and
rejects Azure `ci` variables, login actions and direct Azure commands,
even when another job in the same workflow references a protected secret.
Former controls that admitted unclassified credential-free raw jobs now reject.
Producer-inventory cases port the alternate-filename raw-compilation probe and
cover complete workflow/job agreement, unknown classes, inert-job activation
and reusable check-call confinement.

Quiet-execution-setting cases enforce allowlists rather than a list of known
hooks. Workflow, job and step environments accept only same-named allowlisted
secret mappings. Unknown keys, variable/literal sources, nonempty flow mappings
and expression-generated mappings reject. Inherited workflow defaults permit only
block-style `run` mappings with approved Bash/root-directory fields; empty workflow
maps are harmless. Job defaults and step shell/directory overrides now reject,
including previously approved literal values. Checkout inputs permit only
`persist-credentials: false`.
Synthetic startup hooks, unknown future settings and checkout overrides must
fail without executing them. Existing negative command/action cases use valid
environment mappings so an unrelated environment rejection cannot hide a gap.

Quiet-key-allowlist cases enforce complete job/step key sets and literal runner
values. Independent cases cover container environments, container option-based
environments, services, matrix environment payloads, job-level reusable calls,
unknown future job/step keys, continuation on error and formerly approved
overrides. Approved metadata and inherited workflow-default controls still pass;
action inputs require the corresponding approved action.

Reusable-workflow cases preserve the final review's boundary: a caller alone
does not reveal deployment commands, but the committed called workflow is
checked independently and cannot omit cleanup.

Numbered cases 87, 90 and 93 intentionally reject compound or double-negated
guards under the subsequently agreed exact `always()` policy. Dynamic command
cases retain their rejection expectation: current rules fail closed on those
unsupported shell forms. Flow workflow structures, anchors and aliases likewise
expect rejection, not interpretation as supported YAML. The compatibility
inputs preserve restricted versus plain cleanup guards and statically verified
helper variants; action digests are replaced with synthetic placeholders.

The export corpus preserves the ten recovered pin-boundary cases and
reconstructs the export review classes: real versus scalar/input/comment pins,
literal and folded blocks, flow mappings, zero-indent step lists, quoted and
continued scalars, digest location, credentials and private artifacts.
UTF-8 BOM and CRLF controls remain valid; malformed UTF-8 and NUL-prefixed
workflow files must fail structure validation. Binary and invalid-UTF-8 inputs
still cannot hide a contiguous digest outside an eligible step key.

The runner also executes every committed `check-ci-*.py` suite, including the
required redaction, diagnostics and re-run checks. The redaction suite already
generates synthetic encodings, inventory names and fail-closed cases across all
three artifact publishers; it remains the single source of those cases.
Its four over-budget address placeholders expand to the original adversarial
bytes at runtime. Keeping unsettled encodings out of exported fixture source
does not exempt fixtures or change those decoder rejection cases.

Add a named fixture with a separately justified expected outcome whenever a
checker regression is found. Change an expectation only for an explicit policy
change, never simply because the current checker disagrees.
