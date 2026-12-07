Superseded in part on 2026-12-06 by [ADR 0005](0005-foundry-agent-service-connector.md) for how the two Foundry agents are reached.

Superseded in part on 2026-12-06 by [ADR 0007](0007-front-door-from-source.md): CI deployment from reviewed source replaces the hand-build requirement; the generated setup remains the manual fallback.

# Each back end reaches the Front Door a different way

The demo exists to show that Microsoft 365 Copilot can be the front door to agents however they are built, so each back end uses a different integration path on purpose. The Customer Care agent and the Supply Chain agent are Foundry prompt agents connected over the Activity protocol. The Order tools are an MCP server. The Logistics agent is a self-hosted Agent Framework agent reached over A2A, standing in for an agent built outside Microsoft. Putting them all on one path would be simpler to build and run, but it would remove the point of the demo, so don't consolidate them.

## Consequences

- azd can't create Copilot Studio agents, so the Front Door is built by hand in Copilot Studio. `azd up` deploys only the back ends and writes the values to paste.
- Copilot Studio doesn't document which A2A version it speaks, which makes the A2A path the likeliest to break. It is connected first, and it keeps a fallback to the A2A 0.3 line.
