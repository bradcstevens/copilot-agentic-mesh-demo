# Public Azure CI output boundary

Status: accepted, 2026-12-06. Supersedes ADR 0006's Azure exemption.

Treat every Azure CI log, annotation and summary as public. Ephemeral resources
have no exception. Store the Azure client, tenant and subscription identifiers
as allowlisted `ci` environment secrets so runner headers mask them immediately.
Authentication remains OIDC-only; these settings are not credentials.

Roll out the settings in this order: add the secrets while retaining the legacy
variables; merge the secret-reading workflows; prove the secrets path with a
green deploy/destroy run on main; remove the legacy variables only after
separate, explicit operator authorization. A branch run is not the main proof.
The secrets are present, but the legacy variables have been restored and remain
required by main until the workflows merge; their removal is not complete.
Follow the [identity-setting rollout](../ci.md#identity-setting-rollout-add-then-remove).

Masking cannot protect identifiers returned by tools. Azure installation,
OIDC authentication, deployment, smoke checks, diagnostic collection and
destruction therefore use literal `scripts/ci-azure-command.py` operations.
Both child streams go to restricted ephemeral files, never public logs.
Publish only fixed operation/status/exit-code lines and allowlisted categories.
Diagnostic artifacts pass through the existing fail-closed redacting publisher;
upload output is captured too. Bounded failure stderr is private capture only.
Clear private staging and authentication under `always()`.

The workflow checker extends the quiet-job allowlists to Azure execution paths,
even without secret references. Reject unreviewed execution settings, actions,
commands and environment keys. Preserve unconditional destruction, the recording
runner, exact ownership selectors, deadlines and the sticky failure result.
Power Platform and Microsoft 365 protections in ADR 0006 remain in force.
