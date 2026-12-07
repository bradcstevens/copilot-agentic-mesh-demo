# Deploy the Front Door from source control

**Status: Accepted — 2026-12-06.**

CI deploys the Front Door from reviewed, portable solution source so its
instructions, tools and dependencies change through pull requests rather than
unrecorded edits. This supersedes
[ADR 0001](0001-one-integration-path-per-back-end.md) only where it says the
Front Door is built by hand; azd still deploys the back ends, and the three
integration paths remain distinct.

Keep the hand build from the generated setup file documented as the fallback.
Runtime bindings and identities stay private, not in source. Implementation
follows the approved [snapshot boundary contract](../ci.md#the-front-doors-solution).
Use environment variables where the platform supports them; elsewhere retain
reviewed typed placeholders, including native A2A card fields, and materialize
them from runtime-setting secrets before import. Never commit endpoints or edit
them by hand. Every connection keeps a connection reference. A field without a
supported variable reference or a materialization slot fails the sanitizer.

Use the same pinned PAC version locally and in CI: the newest version the
corporate feed installs correctly on the operator's Mac. PAC `1.52.1` preserved
all 24 unpacked members, the exact archive manifest, portable source and private
bindings through materialization, pack, unpack and re-sanitization.
This offline proof accepts the source-control decision, not a deployment claim:
target import, endpoint rebinding and published-surface acceptance remain
unverified. The snapshot workflow exports only; deployment is a separate workflow.
