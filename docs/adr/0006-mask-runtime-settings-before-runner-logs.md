# Mask runtime settings before runner logs

Status: Azure exemption superseded 2026-12-06 by
[ADR 0008](0008-public-ci-output-boundary.md).

This decision covers only Power Platform and Microsoft 365 runtime settings
and jobs.

GitHub Actions prints rendered step environments, inputs and scripts before
executing `add-mask`, so variables cannot be masked in time. Store all Power
Platform and Microsoft 365 runtime settings as allowlisted environment secrets,
never variables, so the runner masks them from its first log line.
Authentication remains OIDC-only and no credential is stored.

The checker's explicit non-credential allowlist contains
`POWER_PLATFORM_APP_ID`, `POWER_PLATFORM_TENANT_ID` and
`POWER_PLATFORM_ENVIRONMENT_URL`, plus the deployment-only
`POWER_PLATFORM_CONNECTION_BINDINGS`, `POWER_PLATFORM_COMPONENT_IDENTITIES`,
`ORDER_TOOLS_MCP_URL`, `LOGISTICS_AGENT_CARD_URL` and `FOUNDRY_PROJECT_ENDPOINT`.
The deployment boundary defines their exact schemas; login and snapshot
operations still require only their original settings.
Apart from `GITHUB_TOKEN`, no other secret name
is permitted; only literal dot access is allowed, never secret inheritance,
bracket access or serialization of the secrets context.
Before using any additional runtime setting in scope, explicitly add its
non-credential name to the allowlist and store it as an environment secret.

Masks cover only values known before publication, not identifiers returned by
tools. Power Platform and Microsoft 365 commands therefore use
`scripts/ci-private-command.py`: stdout and stderr stay in memory, never logs or
artifacts. Publish only fixed label/status/exit-code lines and, on recognized
failure, an allowlisted error category; discard all unrecognized output.
Approved on 2026-12-06: each internal snapshot stage also reports its fixed
stage/status and an allowlisted failure category. Admit that finite protocol
as a whole before publication; never forward raw child output, names, values,
paths or identifying counts.
Jobs referencing runtime-setting secrets allow only explicitly approved
bootstrap actions and literal wrapper invocations, not raw tool commands.
Workflow, job and step environments permit only same-named allowlisted secret
mappings. Entire job and step key sets are allowlisted; unknown keys fail closed.
Quiet jobs use only literal `ubuntu-latest` runners, with no job defaults,
containers, services or strategy. Steps cannot override the shell or working
directory, or continue on error. Inherited workflow defaults permit only literal
Bash and the repository-root working directory; checkout inputs permit only
`persist-credentials: false`. This boundary prevents startup hooks from running
before the wrapper.

The Azure CI identity's tenant, subscription and client IDs remain `ci`
environment variables. Azure run logs inherently contain identifiers because
azd prints subscription and resource IDs; those logs stay private to this
repository. The redacting artifact publisher, not the quiet-tool wrapper, is
the publication boundary for Azure runs.
