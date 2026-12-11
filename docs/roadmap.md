# Agentic Mesh scope and roadmap

*A Microsoft platform demo for multi-agent orchestration, interoperability, and governance.*

**One conversation. Connected agents. Visibility and control.**

Agentic Mesh demonstrates a unified user experience, not a closed ecosystem.
The Front Door is the primary agent people interact with in Microsoft 365
Copilot. Built in Copilot Studio, it coordinates specialized agents and tools
instead of requiring people to switch between them. "Orchestrated agent mesh"
describes this connected ecosystem; it does not imply decentralized execution.

## Phase 1 - connect and orchestrate

The current demo connects Microsoft 365, Copilot Studio/Power Platform,
Microsoft Foundry, and a self-hosted Microsoft Agent Framework agent:

| Role | Current implementation |
| --- | --- |
| User experience | Microsoft 365 Copilot and Teams expose the Front Door. |
| Orchestration | The Front Door in Copilot Studio coordinates requests and can answer directly. |
| Foundry agents | The Customer Care agent and Supply Chain agent use Foundry file search and are invoked through the Foundry Agent Service connector. |
| Business tools | Order tools expose order history and credit requests through Model Context Protocol (MCP); they are tools, not another agent. |
| Custom agent | The Logistics agent uses Microsoft Agent Framework and is reached through Agent2Agent (A2A). |
| Identity and diagnostics | Calls to Foundry use Microsoft Entra ID, role-based access and, for the Logistics agent, a managed identity. Container Apps logs include delivery-tool activity. |

The [five prompts](../README.md#five-prompts) demonstrate the integration paths.
Postdeploy smoke checks validate specific back-end behavior; they are not
Foundry quality evaluations, distributed traces or evidence of complete
governance. Existing logs provide diagnostics, not a claim of end-to-end
observability.

All deployed back ends currently run in Azure. The Logistics agent represents
an independently hosted agent, not a verified AWS or Google Cloud integration.

## Phase 2 - evaluate, observe, and govern

The capabilities below are **planned**, not implemented or accepted by this
documentation update. They extend the same connected-agent story with
operational visibility and control.

The [Foundry runbook](foundry-agents.md#opt-in-native-monitoring) describes the
default-off native monitoring template and its separate provider-validation and
live-acceptance gates. Template availability alone does not establish these
observability or traceability demonstrations.

| Area | Intended demonstration |
| --- | --- |
| Microsoft Foundry evaluations | Evaluate agent quality against curated scenarios and inspect results beyond deployment smoke checks. |
| Observability | Inspect execution, latency, dependencies and failures in the configured monitoring surfaces. |
| Traceability | Follow a request through orchestration, back-end agents and tools; identify correlation or trace-propagation gaps rather than assuming every boundary is covered. |
| Agent identity | Demonstrate agent identities and least-privilege access, including allowed and denied operations. |
| Microsoft Agent 365 | Demonstrate selected inventory, management and governance capabilities for onboarded agents, with explicit prerequisites and coverage. |

These are demo-wide phases, separate from the solution-authoring and CI
implementation milestones in the [CI runbook](ci.md#the-front-doors-solution).

Microsoft Agent 365's [documented scope][agent-365] includes management,
governance, security and business value across Microsoft and non-Microsoft
agents. That platform scope does not mean every demo agent is already
onboarded, or that every interaction has a shared trace or policy boundary.

## External-cloud extension targets

AWS, Google Cloud and other externally hosted agent ecosystems are targets for
future interoperability demonstrations, not current deployments or a promise
of native integration with every provider. Keep the Front Door as the user
experience, preserve the distinct tool and agent integration paths, and verify
each added provider's protocol support, authentication and authorization.

## Security and evidence boundaries

The current demo shows specific identity controls on Foundry calls. The Order
tools and Logistics agent endpoints remain **public and unauthenticated**;
use synthetic data only and [remove the deployment after use][teardown].
Agentic Mesh is not a production-secure reference architecture.

Before describing a roadmap capability as delivered, record its tested
scenario, observed result and remaining coverage limits in the relevant
runbook. Keep private runtime settings and raw diagnostic material out of
public documentation. Extend the architecture diagram only for implemented
components, and label any future-state diagram separately.

[agent-365]: https://learn.microsoft.com/en-us/microsoft-agent-365/overview
[teardown]: ../README.md#teardown-after-the-demo
