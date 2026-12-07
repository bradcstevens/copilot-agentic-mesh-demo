# Synthetic Microsoft 365 package replay

`manifest.json` is a synthetic, complete Teams manifest-shaped fixture, not a
download from a tenant. Its shape follows Microsoft's
[manifest reference](https://learn.microsoft.com/en-us/microsoftteams/platform/resources/schema/manifest-schema)
and [Studio ZIP download description](https://learn.microsoft.com/en-us/microsoft-copilot-studio/publication-add-bot-to-microsoft-teams#download-the-teams-app-manifest-for-an-agent-advanced).
The selected version, capabilities, member names and ZIP metadata are test
choices, not evidence about the current Front Door package or its schema.

The test runner replaces the two symbolic identity slots with freshly generated
UUIDs and generates transparent PNGs in memory. Public-identity URLs pin the
approved future public repository and remain unverified until its pages exist.
No live package, identity, endpoint or icon is stored here.

`native-manifest.json` and `native-metadata.json` independently encode the
observed four-member Studio `1.24` structure using wholly synthetic identities,
old-name stand-ins and `example.invalid` URLs. The runner generates every
identity and both icons, including standard PNG metadata and filtered rows.
Native ZIPs have synthetic equal DOS timestamps and the observed representation.
These fixtures test a separate private-inspection API, never a distribution
profile. Its metadata includes protected builder/owner/environment fields;
successful inspection is not permission to publish them.

Run `python3.12 .github/scripts/check-ci-m365-package.py`. The existing checker
self-test runner also discovers this suite. Tests cover a complete documented
shape, stored/deflated ZIPs and JSON representations, identity mismatches,
unknown future structures, duplicate/aliased paths and JSON keys, ZIP metadata
and size limits, compressed trailing payloads, malformed/unreviewed icons and
quiet CLI failures. Native probes cover schema-callback failure, unknown nested
fields, future capabilities, malformed private identifiers, ZIP timestamps,
standard PNG metadata/filters and identity mismatches without skipped stages.
The callback in fixture tests is not official schema validation. The separate
private real-input replay uses the pinned official schema and an offline
validator with remote resolution disabled.

Run `python3.12 .github/scripts/check-ci-m365-package-mutations.py` to remove
each `require` predicate and each explicit `PackageRejected` raise, one at a
time, from an isolated project-local copy. The unmodified suite must pass;
every syntactically valid mutant must then cause a test failure or test error.
Mutant imports alone do not count as a killed mutation. Copies are removed
after the run, including failed runs. The standard self-test runner discovers
both suites.

Duplicate-key probes are complete otherwise-valid manifests with an earlier
private-sentinel `name`, then the approved `name`; an escaped-key equivalent
exercises JSON key decoding. These detect last-value-wins parsing instead of
also failing an unrelated profile check. Other guard probes likewise isolate
the violated property or assert its required fixed failure category.

The validator is deliberately offline-only. Even a successful replay returns
the fixed `publication: disabled-policy` stage and CLI exit status 3, not an
upload candidate. The approved policy forbids package artifacts; only stage
results may be published. Official schema pinning and fresh real-current-input
replay remain required for profile changes under the
[package contract](../../../docs/ci.md#the-microsoft-365-app-package).
