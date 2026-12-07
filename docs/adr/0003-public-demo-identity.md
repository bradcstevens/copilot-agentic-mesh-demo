# Public demo identity

## Presentation identity - updated 2026-12-06

The public presentation name is **Agentic Mesh**, replacing **Copilot Front Door
Demo**. Its subtitle is **A Microsoft platform demo for multi-agent
orchestration, interoperability, and governance.** Its tagline is **One
conversation. Connected agents. Visibility and control.**

Agentic Mesh names the whole demo, while **Front Door** remains the primary
orchestration agent that people use in Microsoft 365 Copilot. Use "an
orchestrated agent mesh" to describe the architecture, not a decentralized
peer-to-peer topology. Say "Agentic Mesh, a Microsoft platform demo", not
"Microsoft Agentic Mesh", which could imply an official product.

The broader name accommodates the [roadmap](../roadmap.md): current
orchestration and interoperability, followed by planned evaluations,
observability, traceability, identity, and Microsoft Agent 365 demonstrations.
The tagline describes that direction; it does not establish delivered
capabilities or production security. AWS and Google Cloud are extension
targets until integrations there are implemented and verified.

## Stable repository, deployment and story identities

At the presentation update above, the repository name remained
`copilot-front-door-demo`; that update did not rename the repository, azd project,
environments, deployed resources, service names, endpoints, solution components
or generated setup files. The later primary-repository plan is recorded below.
Historical records retain the project names and paths used at the time.

The fictional broadline food distributor remains Caldova Provisions. Project
and fictional-business identities are separate, not customer or real-company
names. A distributor-specific project name and the former fictional distributor
name, Northwind Foods, must use these sanctioned identities in current
public-facing material.

Front Door, Customer Care agent, Supply Chain agent, Logistics agent, and Order
tools keep their names and behavior. Migrate operational identifiers only in a
separately coordinated change so the demo continues to work.

For deployments, the azd project remains
`copilot-front-door-demo`, the example environment is `front-door-demo`, and its
resource group is `rg-front-door-demo`. Keep azd service names, endpoint outputs
and integration paths stable. An existing deployment remains on its deployed
revision until a coordinated migration; the earlier registry and Foundry project
name changes were not an in-place resource rename.

## Planned primary repository

The later cutover decision approved on 2026-12-06 plans a fresh, unrelated GitHub
primary named `copilot-agentic-mesh-demo`, also used for the example local checkout.
The existing private source retains its history and stays private; it is not
renamed or made public. Seed the new repository privately from one audited source
snapshot, without private Git history or collaboration records. Only the operator
switches the new primary to public after the approved audit, configuration and
verification. Development, CI and sanitized new issues and pull requests move
there at the authorized cutover, not as part of this documentation change.

This planned GitHub/checkout name does not rename the azd project, environments,
resources, services or solution components listed above. Existing deployment and
[release acceptance](../ci.md#release-acceptance) approvals remain required.
