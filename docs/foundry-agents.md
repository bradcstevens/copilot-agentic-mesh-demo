# Agentic Mesh Foundry agents

This runbook covers the current Foundry back ends and their deployment smoke
checks. Foundry evaluations and the broader observability, traceability and
governance demonstrations are planned in the [phase 2 roadmap](roadmap.md),
not implemented by the postdeploy hook.

`azd up` runs `scripts/postdeploy.py` after deploying the containers. To repeat
only the hook against the selected azd environment, run:

```sh
azd hooks run postdeploy
```

The hook uploads documents to fresh, separate vector stores, waits for ingestion,
creates new agent versions, enables and reads back the Activity protocol, writes
the gitignored `COPILOT_STUDIO_SETUP.md`, then runs the Activity callback check
and all four back-end smoke checks.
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
`https://api.powerplatform.com/`. Any 2xx passes: it proves callback acceptance,
not asynchronous reply delivery or a working Copilot Studio connection. A 403
`Activity serviceUrl is not allowed` fails immediately, names both Foundry agents
and `AZURE_LOCATION`, and reports that eastus2 is the only region verified on
2026-12-04. This check creates no extra agents and does not require Copilot Studio.
Only connection failures, timeouts, HTTP 408, 429 and 5xx use the existing retry
budget; other non-2xx Activity responses stop immediately.

Operations retry for up to five minutes by default, including role-assignment
propagation and file ingestion. Exhausted retries name the failing agent and
exit non-zero. Authentication failures stop immediately. The hook's `--timeout`
argument changes the per-operation retry budget for troubleshooting.

The generated steps publish through **Teams and Microsoft 365 Copilot**, with
availability in both **Teams** and **Microsoft 365 Copilot** in your demo tenant.
Complete every **Connection Required** card in both published surfaces.

[activity]: https://learn.microsoft.com/microsoft-copilot-studio/agents-experience/add-agent-foundry#enable-the-activity-protocol-with-a-rest-api-call
