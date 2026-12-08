# Agentic Mesh

*A Microsoft platform demo for multi-agent orchestration, interoperability, and governance.*

**One conversation. Connected agents. Visibility and control.**

Agentic Mesh brings specialized agents and business tools into one conversational
experience in Microsoft 365 Copilot. The **Front Door**, a primary orchestration
agent built in Copilot Studio, coordinates Microsoft Foundry agents, a custom
Microsoft Agent Framework agent, and tools connected through Model Context
Protocol (MCP). Agent2Agent (A2A) provides a separate agent integration path.

The current story follows a Caldova Provisions sales rep using the Front Door to
reach the back end that owns each request. It demonstrates how Microsoft 365,
Copilot Studio/Power Platform, and Microsoft Foundry work together without
requiring every agent or tool to use the same runtime.

## Scope and roadmap

**Phase 1 - connect and orchestrate** is the current demo. **Phase 2 - evaluate,
observe, and govern** is planned: Foundry evaluations, observability and
traceability, agent identity, and Microsoft Agent 365 management and governance.
Visibility and control describe the broader direction, not a claim that phase 2
is implemented. See the [scope and roadmap](docs/roadmap.md) for current evidence,
planned capabilities, security boundaries, and external-cloud extension targets.

All companies, people, products and business records in `data/` and the JSON
fixtures are invented; none represents real customer or supplier information.
See [synthetic data provenance](data/README.md). Microsoft product names describe
the platform, not the fictional businesses. The public identity is
defined in [GLOSSARY.md](GLOSSARY.md) and [ADR 0003](docs/adr/0003-public-demo-identity.md).

For contributions and private-content checks before sharing source, follow the
[contributing workflow](CODING_STANDARDS.md#contributing-workflow).
Use the clone URL of the repository you are reading:

```sh
git clone "<repository-url>" copilot-agentic-mesh-demo
cd copilot-agentic-mesh-demo
```

Agentic Mesh is the presentation name. The planned new GitHub primary and example
checkout are named `copilot-agentic-mesh-demo`; this does not claim the cutover has
happened. The existing private source remains private with its history intact.
The azd project retains `copilot-front-door-demo`; existing environment, resource
and service names are unchanged. See the
[planned primary repository](docs/adr/0003-public-demo-identity.md#planned-primary-repository).

## Architecture

The current architecture is an **orchestrated agent mesh**: the Front Door
coordinates requests, rather than agents autonomously routing work among peers.
All deployed back ends currently run in Azure. The self-hosted Logistics agent
stands in for an independently hosted agent; AWS and Google Cloud are extension
targets, not demonstrated deployments.

![Agentic Mesh phase 1 architecture: a sales rep uses the Front Door, a Copilot Studio orchestration agent published to Microsoft 365 Copilot and Teams. The Front Door reaches the Customer Care agent and the Supply Chain agent in Microsoft Foundry through the Azure AI Foundry Agent Service connector, the Order tools over MCP and the Logistics agent over A2A. The Logistics agent calls the Foundry model with its managed identity.](docs/diagrams/architecture.png)

The source is [`docs/diagrams/architecture.drawio`](docs/diagrams/architecture.drawio).
After editing it in draw.io, export it over `architecture.png` at 150% zoom with a 16 px border.

The Foundry connector uses **Invoke Prompt Agent** until recovery of the native
Activity path; see [ADR 0005](docs/adr/0005-foundry-agent-service-connector.md).
The three integration paths remain connector, MCP and A2A.

## Sign in and deploy

Have Azure CLI, Azure Developer CLI (azd 1.33 or later), and Python 3.12 available.
Use the same licensed demo account and tenant for Azure, Copilot Studio,
Microsoft 365 Copilot and Teams, with permission to create resources and role
assignments.
Copilot Studio needs the Microsoft Copilot harness and Copilot Credits.
No local Docker is needed; images build remotely in Azure Container Registry.

Configure azd to use Azure CLI authentication, then sign in to your demo tenant.
For a first checkout, replace `azd env select front-door-demo` below with
`azd env new front-door-demo`.

```sh
azd config set auth.useAzCliAuth true
az login --tenant "<tenant-id>"
az account set --subscription "<subscription-id>"
azd env select front-door-demo
azd env set AZURE_SUBSCRIPTION_ID "$(az account show --query id --output tsv)"
azd env set AZURE_LOCATION eastus2
azd up
```

The example environment uses `rg-front-door-demo`.
The deployer's Foundry role uses azd's `AZURE_PRINCIPAL_TYPE` (`User` or
`ServicePrincipal`, including managed identities), with `User` as the fallback
for existing environments.
The Foundry `gpt-5-mini` deployment uses `GlobalStandard` capacity **100** by
default (`modelCapacity` in Bicep). The separate CI workflow sets
`AZURE_AI_MODEL_CAPACITY=20`, the **smallest tested passing allocation** for its
smoke workload, not a general minimum. At capacity 1, preserved diagnostics
showed 11 HTTP 429 responses and 44–58-second SDK retry waits while required
Logistics agent checks timed out. At capacity 20, all required checks passed
and captured console logs contained no HTTP 429 responses or retry waits;
see [the comparison and diagnostic limits](docs/ci.md#diagnosing-a-logistics-agent-timeout).
Recheck with `az cognitiveservices usage list --location eastus2` before deploying,
because quota and usage can change. Reserve capacity for CI alongside the demo;
available quota alone does not establish enough throughput for a tool-backed request.

The postdeploy hook installs pinned dependencies in `.venv` through your
configured package index. If your organization mandates a package mirror,
configure pip for it; the hook uses the pinned versions.

`azd up` configures the back ends, writes the gitignored
**COPILOT_STUDIO_SETUP.md** before smoke tests, then
checks each back end through its public interface.
The same file is saved to `.azure/<AZURE_ENV_NAME>/COPILOT_STUDIO_SETUP.md` per environment, so it survives worktree removal.
The setup file is private, generated for one environment, and must not be committed
or shared. Its header records the azd environment and generation time; sign-in is
described by role, without tenant, subscription or account identifiers.
Checks retry for about five minutes; a failure names the back end and fails
deployment, except that a rejected Foundry Activity callback is a warning.
Do not start Copilot Studio setup until every required check passes; the Activity
warning does not block the connector path in ADR 0005.
Run only one bring-up or teardown for an environment at a time. The two Foundry
agent names are reserved for this demo within its project. Postdeploy refreshes
once on the exact workspace-identity conflict, and replaces a retained agent only
after verifying environment ownership and that all its versions predate the
project. Replacement deletes that agent's old version history. Ambiguous evidence
fails closed; see the [recovery categories](docs/ci.md#same-environment-foundry-recovery).
If provisioning fails, run `python3.12 scripts/deploy-failures.py` before changing
sign-in; it lists each failed resource and its error.
If authentication fails, run `az login` again with
`--tenant "<tenant-id>"`.

The Logistics agent serves the same pure A2A 0.3.0 card at
`/.well-known/agent-card.json`, `/.well-known/agent.json` and `GET /`. It has
top-level `url`, `preferredTransport: "JSONRPC"` and `protocolVersion: "0.3.0"`,
without `supportedInterfaces`, because Copilot Studio rejects the newer card
shape. The a2a-sdk 1.3.1 server still supports both protocol versions on the
same stable root URL. The smoke test checks the card at all three paths,
then sends a headerless 0.3 `message/send` and a 1.0 `SendMessage` with its
version header, printing both delivery replies.
It also reuses the completed 0.3 task ID for a non-mutating follow-up that asks
to add cases of a SKU outside the catalog, and requires a new completed task in
the same context. It then reads the Logistics agent's console log with
`az containerapp logs show` and requires that task's `add_to_delivery` line.
Each `add_to_delivery` call logs one JSON line with the requested and matched
customer, SKU, cases, outcome (`added` or the business error) and the A2A task
and context IDs. For both protocol versions,
send and stream requests that name a terminal task start a new task instead;
unknown task IDs and mismatched contexts still fail SDK validation.
After adding cases, the Logistics agent distinguishes this request's additions
from the delivery's resulting add-ons, with SKU, item and case counts.
This public, unauthenticated lab endpoint permits cross-origin GET, POST and
OPTIONS requests from all origins with all headers, without credentials.
The card smoke check sends an Origin header and requires
`Access-Control-Allow-Origin: *` at all three discovery paths.

Rerun smoke tests with `azd up`, or run just the postdeploy hook without rebuilding:

```sh
azd hooks run postdeploy
```

After a fresh deployment, reconnect the four back ends in Copilot Studio from
the new setup file; existing connections are not migrated.

## Verify an image without deploying

Before merging image changes, use an existing demo registry with permission to
run ACR builds. This starts billable remote build tasks, but does not push an
image, deploy a revision or change running apps. No local Docker is needed.
Run from the repository root with the target subscription and registry:

```sh
subscription_id="<subscription-id>"
registry_name="<registry-name>"
for service in mcp-server a2a-agent; do
  /usr/bin/time -p az acr build \
    --subscription "$subscription_id" \
    --registry "$registry_name" \
    --no-push \
    "./src/$service" || exit
done
```

Each context uses its own `Dockerfile`, as in `azure.yaml`. ACR uses its build
environment's default package index; local installs still use your configured
index. Both builds must succeed. In the PR body, record the tested commit,
each context and Dockerfile, build run ID, result and elapsed time (`real`,
in seconds). Rebuild if image inputs change.

The current Dockerfiles install pinned dependencies and copy application files,
but do not import the apps at build time. Success proves image packaging, not
startup or deployment readiness. Application behavior still needs the
postdeploy smoke checks; source review is a separate verdict.

## Build and preflight the Front Door

The reviewed portable Front Door is in `solutions/front-door/source`.
Its typed runtime placeholders are not directly importable: deployment must
restore approved target identities, connection bindings and endpoints first.
The snapshot workflow never imports or publishes an agent. See
[the source decision](docs/adr/0007-front-door-from-source.md).

Until target deployment is verified, use the manual fallback below. Allow
**roughly 20 minutes** for the manual Copilot Studio build. Follow the
generated **COPILOT_STUDIO_SETUP.md** for all URLs,
IDs, names, descriptions, Front Door instructions, connection steps and publishing.
Prove the Logistics agent connection first, then one Foundry connector tool,
as soon as deployment is green.

For the Customer Care agent and Supply Chain agent, add **Invoke Prompt Agent**
twice through **Build → Tools → Connectors → Azure AI Foundry Agent Service**,
not through **Connected agents**. Name the tools **Customer Care agent** and
**Supply Chain agent**, using their generated descriptions and agent names.
Reuse the Foundry **Microsoft Entra ID User Login** connection with the project
endpoint, select API version `2025-11-15-preview`, and leave agent version empty:
the Front Door looks it up with **List Agents** at runtime. Both Foundry agents
keep `responses` and `activity` enabled. This is the current path under
[ADR 0005](docs/adr/0005-foundry-agent-service-connector.md); switch
back to native connected agents after Activity recovery.

The human owner of the Foundry User Login connection must reauthenticate or
recreate it if it expires, and privately update the affected target's connection
binding if its identity changes. CI binds that existing connection; it cannot
create a replacement user-login connection. Repeat connection and Front Door
checks before resuming a release.

Before presenting, open the published Front Door in both **Microsoft 365 Copilot**
and **Teams**, and complete every **Connection Required** card in each.
Copilot Studio shows the card on first use, **per agent and per channel**;
completing it in Preview does not complete it in either published surface.

## Five prompts

Run these in order, in one conversation.

Prompts 1 and 3 reach the Foundry agents through the connector tools; prompt 2
uses MCP, prompt 4 uses A2A, and prompt 5 is answered by the Front Door.

| # | Prompt | Handled by |
|---|---|---|
| 1 | "Contoso Smokehouse says 4 cases of romaine arrived warm this morning. Are they eligible for a credit?" | Customer Care agent — credit policy and credit request eligibility |
| 2 | "Check it was on their order and open the credit." | Order tools — order history, then open a credit request |
| 3 | "They're adding a turkey sandwich next week. Can Houston cover 6 cases of turkey breast and 4 of brioche buns? Subs if not." | Supply Chain agent — Houston stock, availability and approved substitutes, with SKU IDs |
| 4 | "When's their next delivery, and can we add those items?" | Logistics agent over A2A — next delivery and add-ons |
| 5 | "Write them a short follow-up email covering all of that." | Front Door itself — draft the email |

The Front Door uses two or three sentences per non-email reply, with the handling
agent or tool named inside the answer. It must call tools silently and send only
the completed answer, without progress messages. Start with the handling name
and conclusion in one complete sentence, never a separate “Yes”, “No” or “Sure”.
Count the required source attribution toward the three-sentence acceptance
limit and check that no interim messages appear. Keep every eligibility condition
and exclusion, credit request and SKU IDs, requested and added quantities, and
delivery details. Use the third sentence when necessary rather than omit required
facts. Every email answer must start with `Front Door:` as its own paragraph,
with a blank line before the subject and draft. The whole answer, including this
required label, subject, draft and signature, must stay under 120 words. Check
these limits on each surface during rehearsal; instructions alone do not guarantee
compliance.

## Before presenting: reset, rehearse, present, replay

Run both rehearsal and the live run **before 6 PM Central**. Copilot hosts read
"today" in UTC, so after that time a delivery "in two days" is described as
"tomorrow".

> [!IMPORTANT]
> Both Container Apps stay running with minimum and maximum replicas of 1.
> Story dates resolve at server startup in US Central time, not when a prompt
> arrives. A deployment on one day still treats that day as "today" until the
> apps restart.
> Credit requests and add-ons live in memory, so a rehearsal also leaves state behind.

**Run this reset on demo morning before rehearsal, and again between rehearsal
and the live run.** It discovers both apps by their azd service tags and restarts
every active revision. Alternatively, rerun `azd up`.

```sh
resource_group="$(azd env get-value AZURE_RESOURCE_GROUP)"
az containerapp list --resource-group "$resource_group" \
  --query "[?tags.\"azd-service-name\" == 'mcp-server' || tags.\"azd-service-name\" == 'a2a-agent'].name" \
  --output tsv |
while IFS= read -r app; do
  az containerapp revision list --resource-group "$resource_group" --name "$app" \
    --query "[?properties.active].name" --output tsv |
  while IFS= read -r revision; do
    echo "Restarting $app / $revision"
    az containerapp revision restart --resource-group "$resource_group" \
      --name "$app" --revision "$revision"
  done
done
```

After each reset, rerun `azd hooks run postdeploy` and wait for all checks to pass.

1. **Rehearsal — Microsoft 365 Copilot, before presenting.**
   Run prompts 1–5 in a fresh conversation. This is the backup: its trace appears
   in Copilot Studio **Monitor → Sessions**, which can take **up to an hour**.
2. **Live — Microsoft 365 Copilot.** Reset the back ends again first, then start
   a fresh conversation and run prompts 1–5. Check for a credit request ID,
   an approved turkey substitute with SKU ID, the next delivery window and route,
   and add-ons for 6 cases of the substitute and 4 cases of buns.
3. **Replay — Copilot Studio Preview with Debug mode.** Run the same prompts
   to show the live activity trace. For a clean replay, repeat the reset first
   and start a fresh Preview conversation. If needed, show the rehearsal trace
   in **Monitor → Sessions** instead.

## Fallbacks

The postdeploy hook reports Foundry Activity 403
`Activity serviceUrl is not allowed` as a warning. The Front Door reaches
the Customer Care agent and the Supply Chain agent through the Foundry connector
instead, per [ADR 0005](docs/adr/0005-foundry-agent-service-connector.md).
Wait for recovery before restoring the native Activity path; the setup file's
appendix preserves the switching-back steps.

- **A2A still fails after 30 minutes:** cut prompt 4 and show the
  Logistics agent card in a browser using its URL in `COPILOT_STUDIO_SETUP.md`.
- **Foundry Activity region:** eastus2 was verified on 2026-12-04, but returned
  the same 403 on 2026-12-05. Other regions tested on 2026-12-04 (westus3, eastus,
  northcentralus and swedencentral) also returned it. Do not move regions
  without operator approval.

## Continuous integration and delivery

The GitHub Actions workflows, the identities they sign in with and the steps
that stay manual are described in [docs/ci.md](docs/ci.md).

## Teardown after the demo

> [!WARNING]
> The Order tools and the Logistics agent are public and unauthenticated.
> Use synthetic data only, and remove the demo deployment after use:

```sh
az account set --subscription "<subscription-id>"
azd env select front-door-demo
python3.12 scripts/ci-cleanup.py --demo-environment "$(azd env get-value AZURE_ENV_NAME)"
```

The cleanup command verifies the selected environment's resource-group ownership,
then makes a bounded attempt to delete its Customer Care and Supply Chain agents
through Foundry before running `azd down --force --purge`. It reuses CI's scoped
Foundry cleanup, not its directory-object cleanup. A failed Foundry attempt does
not prevent Azure destruction, but the command still fails so that incomplete
cleanup remains visible. An ownership failure stops before any deletion.
Do not substitute bare `azd down`: deleting or purging the account alone has
left retained agents that prevented a later deployment of the same environment.
