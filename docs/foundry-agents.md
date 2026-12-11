# Agentic Mesh Foundry agents

This runbook covers the current Foundry back ends and their deployment smoke
checks. Foundry evaluations and the broader observability, traceability and
governance demonstrations are planned in the [phase 2 roadmap](roadmap.md),
not implemented by the postdeploy hook.

## Opt-in native monitoring

The infrastructure includes opt-in server-side tracing for the Customer Care
agent and Supply Chain agent. Template preparation is not live acceptance:
provider validation, connection readback and observed telemetry are separate gates.
`enableFoundryMonitoring` defaults to `false`; azd reads its value from the private
`ENABLE_FOUNDRY_MONITORING` setting. Normal provisioning does not enable collection.

When explicitly enabled, `infra/resources.bicep` calls `infra/monitoring.bicep`.
The same resource-group module can be previewed and deployed independently,
without provisioning the rest of the demo or running hooks. It references the
existing workspace, Foundry account and project. Its only resource changes are:

- One workspace-based Application Insights component with local authentication
  disabled, using the existing workspace without changing its policies.
- Monitoring Metrics Publisher for only the project's managed identity, scoped
  to that component. No viewer grant is created.
- One project connection with category `AppInsights`, authentication
  `ProjectManagedIdentity`, and the full runtime connection string only in
  `metadata.ApplicationInsightsConnectionString`. Its `target` is the Application
  Insights component's ARM resource ID; metadata also supplies `ApiType: Azure`
  and that same component ID as `ResourceId`. No connection string is output.

The connection is an ARM JSON child module because the published Bicep
authentication discriminator omits the documented project-identity value.
It preserves the [documented Entra connection contract][trace-auth], rather than
substituting another authentication type or suppressing a compiler diagnostic.
API `2025-06-01` also has a [documented project-identity REST example][project-mi].
The connection uses the component resource ID as both `target` and
`metadata.ResourceId`, with `metadata.ApiType` set to `Azure`.
Provider validation must accept this exact body before apply. A rejected contract
is a blocker, not permission to use key authentication.

### Monitoring-only preview and authorization

Use the module directly for an already provisioned demo. Do not use `azd up`,
full provisioning, `azd deploy`, or `azd hooks run postdeploy` for this operation.
The hook below creates versions and stores and changes protocols.

Before any Azure call, confirm the approved resource group, workspace, project
and current project identity privately. Confirm there is no existing component
at the planned name and no `AppInsights` connection. An existing connection
requires explicit reconciliation; Foundry allows only one per project. This
module creates a component, rather than adopting an externally owned component.

Prepare a private ARM parameter file with these keys:

| Parameter | Private value |
| --- | --- |
| `environmentName` | Existing azd environment name |
| `location` | Approved Application Insights location |
| `foundryAccountName` | Existing Foundry account name |
| `foundryProjectName` | Existing Foundry project name |
| `workspaceName` | Existing workspace name in the same resource group |
| `tags` (optional) | Reviewed ownership tags; defaults retain azd ownership and `SecurityControl` |

With separate Azure authorization, run the following shape only inside approved
private capture of **both** output streams:

```sh
az deployment group what-if \
  --resource-group "<resource-group>" \
  --template-file infra/monitoring.bicep \
  --parameters "@<private-monitoring-parameters.json>" \
  --mode Incremental \
  --validation-level Provider \
  --result-format FullResourcePayloads \
  --no-pretty-print
```

Keep incremental mode for both preview and any later approved apply.
What-if makes Azure calls and checks provider permissions; local compilation
does not replace it. Review the nested deployment expansion: only the component,
its scoped publisher assignment and the project connection may be added.
Existing unrelated resources omitted from this incremental template may appear
as ignored; that does not require changing them. Stop on unrelated changes,
provider rejection, or any required change that is ignored, short-circuited or
not expanded. Validate and preview a required child independently if necessary.
No application, model, agent, version, protocol, connection reference or viewer
permission may change. Apply the exact reviewed module and private parameters
only after the preview passes and deployment is separately authorized.

Provider validation and what-if cannot detect every missing property required
by the actual connection PUT. Successful previews do not prove that the
connection was created: require successful apply and connection readback before
submitting telemetry samples.

If a partial apply created the intended component and publisher assignment but
not the connection, recover only the connection. Regenerate the exact ARM child
from the corrected module and separately validate and preview
`infra/monitoring-connection.json` at the same resource-group scope. Its private
parameters are `foundryAccountName`, `foundryProjectName`,
`applicationInsightsResourceId` and secure `applicationInsightsConnectionString`.
Confirm the component ID and runtime connection string privately against the
existing approved component; do not copy synthetic validation values into apply.
Require only the missing connection create before a separately authorized
connection-only apply. Do not redeploy the component, publisher assignment or
the rest of the demo as a recovery shortcut.

### Capture, samples and evidence limits

Connecting Application Insights enables project-wide trace collection, including
other traffic in the project. Traces can contain prompts, replies, retrieval
content, tool arguments and results. Approve readers, retention and ingestion
cost before enabling it. Existing project access alone does not establish
telemetry read access; verify the operator's Application Insights and workspace
permissions without granting new access. See [trace data handling][trace-data].

After connection and role propagation, three bounded, sequential Responses calls
can reuse one approved synthetic question each for credit eligibility, inventory
and substitution, and incomplete claims. Resolve and pin existing versions
privately; do not create or update agents, knowledge, protocols or evaluations.
These calls preserve business state but incur model/telemetry cost and can store
responses. Never invoke the hook to obtain samples.

In Foundry, open **Build > Agents > selected agent > Monitor** and **Traces**.
Verify recent runs, latency, token usage and the corresponding traces after
ingestion. Core project monitoring metrics can exist without Application
Insights; trace/error views require connected telemetry. Policy ineligibility is
a business result, not an operational failure. Earlier evaluation results do not
prove that trace or monitoring charts are populated.

Server-side traces need no MCP or A2A code instrumentation for the two Foundry
prompt agents. They do not establish end-to-end Front Door, Order tools or
Logistics agent correlation. See [tracing setup][trace-setup].
Keep response identifiers, trace payloads, endpoints and screenshots private.
Public evidence consists only of approved stage outcomes, not raw telemetry.

Turning the opt-in flag off omits the module from future incremental deployments;
it does not remove an existing connection or stop collection. Disconnecting
requires separate authorization, and stored traces retain their configured
retention. The new component belongs to the azd environment's resource group
and follows its teardown lifecycle; externally owned resources must not be
placed in a resource group that azd destroys.

## Agent setup and deployment smoke checks

`azd up` runs `scripts/postdeploy.py` after deploying the containers. To repeat
only the hook against the selected azd environment, run:

```sh
azd hooks run postdeploy
```

The hook uploads documents to fresh, separate vector stores, waits for ingestion,
creates new agent versions, enables and reads back the Activity protocol, writes
the gitignored `.azure/<AZURE_ENV_NAME>/copilot-studio-setup.md`, then runs the
Activity callback check and all four back-end smoke checks.
It does not delete old stores or versions.

| Agent ID in Copilot Studio | Display name | File-search documents |
| --- | --- | --- |
| `customer-care-agent` | Customer Care agent | `data/credit-policy.md` |
| `supply-chain-agent` | Supply Chain agent | `data/catalog.md`, `data/houston-stock.md` |

Both use the environment's one model deployment and `DefaultAzureCredential`.
Foundry has no native display-name field: the hook records the label in agent
metadata and the setup file. Paste that label into Copilot Studio's **Name** field.
Use the agent name string above as **Agent ID**, never a UUID or version ID.
Copilot Studio selects the latest version; smoke checks explicitly reference the
version created by the current hook run.

Activity setup follows the [documented PATCH][activity], retaining `responses`
and Entra alongside `activity` and BotServiceRbac. A rejected PATCH falls back to
the SDK's `update_details` with the same body. Neither rejection nor a missing
protocol on readback is treated as success.

The Activity smoke check sends one Entra-authenticated message to the Customer
Care agent's Activity route with the synthetic Power Platform callback
`https://api.powerplatform.com/`. HTTP 202 passes: it proves callback acceptance,
not asynchronous reply delivery or a working Copilot Studio connection. Other
HTTP responses, including a 403 `Activity serviceUrl is not allowed`, produce
a warning without retrying and do not block the connector path in
[ADR 0005](adr/0005-foundry-agent-service-connector.md). Connection failures and
timeouts use the existing retry budget; exhausted request failures also produce
a warning. Authentication errors while acquiring the Entra ID token still fail
deployment. This check creates no extra agents and does not require Copilot Studio.

Operations retry for up to five minutes by default, including role-assignment
propagation and file ingestion. Exhausted retries name the failing agent and
exit non-zero. Authentication failures stop immediately. The hook's `--timeout`
argument changes the per-operation retry budget for troubleshooting.

The generated steps publish through **Teams and Microsoft 365 Copilot**, with
availability in both **Teams** and **Microsoft 365 Copilot** in your demo tenant.
Complete every **Connection Required** card in both published surfaces.

[activity]: https://learn.microsoft.com/microsoft-copilot-studio/agents-experience/add-agent-foundry#enable-the-activity-protocol-with-a-rest-api-call
[trace-auth]: https://learn.microsoft.com/azure/foundry/observability/how-to/trace-ingestion-entra-authentication
[project-mi]: https://learn.microsoft.com/azure/foundry/agents/how-to/tools/openapi#create-a-project-managed-identity-connection
[trace-data]: https://learn.microsoft.com/azure/foundry/observability/concepts/trace-data
[trace-setup]: https://learn.microsoft.com/azure/foundry/observability/how-to/trace-agent-setup
