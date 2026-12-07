Deprecated on 2026-12-05 by the operator's decision: the native Front Door is the only path.

# Keep a separate Front Door fallback for Foundry Activity failures

On 2026-12-05, the Foundry Activity path in eastus2 returned 403
`Activity serviceUrl is not allowed`, while Responses calls still answered.
The operator approved preparing a fallback if no region works by 07:00 MST.
This is a dated observation, not a confirmed published platform incident.

The native Front Door remains the primary design in [ADR 0001](0001-one-integration-path-per-back-end.md).
Keep it and its connections unchanged. Use **Front Door (fallback)** only with
operator approval when the native Customer Care agent and Supply Chain agent
connections fail with that 403. Return to the native Front Door after its real
Copilot Studio and published-channel calls pass again.

Front Door (fallback) uses the Customer Care agent and Supply Chain agent tools:
exactly two tools at `/foundry/mcp` on the existing Order tools app. Each tool
passes the sales rep's question to its agent through Responses and returns a
labelled answer. The app uses its managed identity with the Foundry User role
scoped to the project, consistent with [ADR 0002](0002-entra-id-for-every-call.md).
No new dependency or credential is required.

The fallback still uses the unchanged Order tools at `/mcp` and the Logistics
agent over A2A. It is a temporary exception to ADR 0001, not a replacement design.
The new MCP surface is public and unauthenticated, like the Order tools: use only
synthetic demo data and remove the deployment after use. Fallback smoke checks
do not establish native Activity recovery.

`FRONT_DOOR_FOUNDRY_PATH` defaults to `connected-agent`: the native Activity
check remains fatal, and the Customer Care agent and Supply Chain agent tools
check is also fatal when its route exists (only a `tools/list` HTTP 404 skips it).
Only when the platform rejects
the native path, select `tools` with
`azd env set FRONT_DOOR_FOUNDRY_PATH tools`, then rerun `azd hooks run postdeploy`
(or `azd up` for deployment). Activity is still checked, but its failure is
reported as `native connected-agent path unavailable`; the two fallback tool
checks are required and fatal instead. The generated setup states the active
mode at the top. Switch back with
`azd env set FRONT_DOOR_FOUNDRY_PATH connected-agent` and rerun the hook after
native recovery. This explicit mode changes no native Front Door connection.
