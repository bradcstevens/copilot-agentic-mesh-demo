# Agentic Mesh

A multi-agent demo in which a sales rep at Caldova Provisions talks to the Front
Door, and that agent coordinates work with specialized agents and business tools.

## Language

### The demo

**Agentic Mesh**:
The demo as a whole, not the name of an individual agent or an official Microsoft product.
_Avoid_: Microsoft Agentic Mesh, Copilot Front Door Demo (as the current project name)

**Front Door**:
The primary agent a sales rep talks to in Microsoft 365 Copilot. It coordinates each request with the right back end, or answers it itself.
_Avoid_: orchestrator (as its name), router, main agent, parent agent

**Back end**:
Any agent or tool the Front Door hands work to. Each one stands in for "an agent somewhere in the business".
_Avoid_: sub-agent, child agent, connected agent (as the umbrella term)

**Customer Care agent**:
The back end that answers whether a problem with delivered product qualifies for a credit request under Caldova Provisions' credit policy.
_Avoid_: Customer Care (alone), policy agent, customer-care-agent

**Supply Chain agent**:
The back end that answers stock, availability and substitution questions from the catalog and stock levels.
_Avoid_: Supply Chain (alone), inventory agent, supply-chain-agent

**Logistics agent**:
The back end that knows each customer's next delivery and adds items to it. It stands in for an agent built outside Microsoft.
_Avoid_: Logistics (alone), LogisticsAgent, the A2A agent

**Order tools**:
The back end that exposes Caldova Provisions' order system as tools, not as an agent: order history and credit requests.
_Avoid_: MCP server, order agent

### Caldova Provisions

**Caldova Provisions**:
The fictional broadline food distributor the demo is set in.
_Avoid_: Caldova (alone), the distributor, real customer or distributor names (the
[repository checker](.github/scripts/check-repo.py) enforces the naming rule)

**Sales rep**:
A Caldova Provisions employee who looks after customers and uses the Front Door.
_Avoid_: user, seller, account manager

**Customer**:
A restaurant or other business that buys from Caldova Provisions, such as Contoso Smokehouse.
_Avoid_: account, client

**Distribution center**:
A Caldova Provisions warehouse that stocks product and serves nearby customers. The demo has one: Houston.
_Avoid_: DC, warehouse, branch

**Delivery**:
A scheduled drop of ordered product at a customer, with a date, a time window and a truck route.
_Avoid_: shipment, order (an order is what the customer buys; a delivery is when it arrives)

**Add-on**:
Cases added to a customer's next delivery after it was scheduled.
_Avoid_: add-to-order, extra order

**Credit request**:
A sales rep's request to credit a customer for delivered product that arrived damaged, spoiled or short. Each one has an ID such as CR-1001.
_Avoid_: credit (alone), product credit, claim, return

**Credit policy**:
Caldova Provisions' rules for which credit requests qualify and how soon after delivery the problem must be reported.
_Avoid_: returns policy, credit terms

**Substitute**:
A catalog item approved to replace a specific item that is out of stock.
_Avoid_: sub, alternative, replacement
