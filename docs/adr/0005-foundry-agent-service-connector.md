# Reach the Foundry agents through the Foundry Agent Service connector

Since 2026-12-05, Copilot Studio's Foundry connected-agent calls have returned
403 `Activity serviceUrl is not allowed`, while Responses calls still
answer. On 2026-12-06, the operator decided to use Microsoft's **Azure AI Foundry
Agent Service** connector, action **Invoke Prompt Agent**, until the Activity
path recovers. This supersedes [ADR 0001](0001-one-integration-path-per-back-end.md)
only for how the two Foundry agents are reached.

The Front Door uses two connector tools named **Customer Care agent** and
**Supply Chain agent**, targeting `customer-care-agent` and `supply-chain-agent`
respectively. Both reuse the Foundry **Microsoft Entra ID User Login**
connection with the project endpoint and API version `2025-11-15-preview`.
Leave agent version empty: the orchestrator looks it up with **List Agents**
at runtime. The Foundry agents keep both `responses` and `activity` protocols
enabled.

On 2026-12-05, 23:39–23:57 MST, a temporary test agent answered README prompts
1 and 3 and a follow-up correctly in Preview, with no 403. Published to the
presenter only, it answered prompt 1 in Teams and Microsoft 365 Copilot with no
**Connection Required** card. The test agent was then uninstalled and deleted.
This evidence establishes the connector path, not Activity recovery or the full
five-prompt acceptance for the Front Door.

## Consequences

- Three distinct integration paths remain: the Foundry connector for the
  Customer Care agent and Supply Chain agent, MCP for the Order tools, and A2A
  for the Logistics agent. Do not consolidate them.
- Authentication remains Entra ID only, per
  [ADR 0002](0002-entra-id-for-every-call.md); no secret or API key is introduced.
- The postdeploy Activity check remains warning-only. Switching back to native
  connected agents must wait until real Activity calls recover.
