"""The Logistics agent's in-memory delivery tools and public A2A interface."""

from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from a2a.compat.v0_3.conversions import to_compat_agent_card
from a2a.server.agent_execution import SimpleRequestContextBuilder
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from a2a.utils.constants import TERMINAL_TASK_STATES
from agent_framework import Agent
from agent_framework.a2a import A2AExecutor
from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("frontdoor.logistics")
logging.getLogger("azure").setLevel(logging.WARNING)

data = json.loads(Path(__file__).with_name("deliveries.json").read_text())
catalog = data["catalog"]
# Resolve story offsets once in Houston's time zone so the demo never ages out.
today = datetime.now(ZoneInfo("America/Chicago")).date()
deliveries = {}
for delivery in data["deliveries"]:
    delivery["date"] = (today + timedelta(days=delivery.pop("day_offset"))).isoformat()
    deliveries[delivery["customer"]] = delivery
state_lock = Lock()
# The A2A SDK and agent framework copy contextvars into the executor and tool calls.
a2a_ids = ContextVar("a2a_ids", default=(None, None))


def match_customer(customer):
    query = customer.strip().casefold()
    matches = [name for name in deliveries if query and query in name.casefold()]
    if len(matches) == 1:
        return matches[0], None
    if matches:
        return None, {"message": f"More than one customer matches '{customer}'; use a full name."}
    return None, {"message": f"No customer found for '{customer}'."}


def get_next_delivery(customer: str) -> dict:
    """Look up a customer's next delivery, including its window, route and all add-ons."""
    name, error = match_customer(customer)
    if error:
        return error
    with state_lock:
        return json.loads(json.dumps(deliveries[name]))


def add_to_delivery(customer: str, sku: str, cases: int) -> dict:
    """Add a positive number of cases of a catalog SKU to a customer's next delivery."""
    name, error = match_customer(customer)
    sku = sku.strip().upper()
    result = error or add_cases(name, sku, cases)
    task_id, context_id = a2a_ids.get()
    log.info("add_to_delivery %s", json.dumps({
        "customer": customer,
        "matched_customer": name,
        "sku": sku,
        "cases": cases,
        "outcome": "added" if "delivery" in result else result["message"],
        "task_id": task_id,
        "context_id": context_id,
    }, default=str))
    return result


def add_cases(name, sku, cases):
    if sku not in catalog:
        return {"message": f"No catalog item found for SKU '{sku}'."}
    if isinstance(cases, bool) or not isinstance(cases, int) or cases <= 0:
        return {"message": "An add-on needs a positive whole number of cases."}
    with state_lock:
        add_ons = deliveries[name]["add_ons"]
        existing = next((item for item in add_ons if item["sku"] == sku), None)
        if existing:
            existing["cases"] += cases
        else:
            add_ons.append({"sku": sku, "item": catalog[sku], "cases": cases})
        return {"message": f"Added {cases} cases of {sku}.", "delivery": json.loads(json.dumps(deliveries[name]))}


credential = DefaultAzureCredential()
client = FoundryChatClient(
    project_endpoint=os.environ["AZURE_AI_PROJECT_ENDPOINT"],
    model=os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"],
    credential=credential,
)
agent = Agent(
    client=client,
    name="Logistics agent",
    instructions=(
        "You are the Logistics agent for Caldova Provisions. Always use the delivery tools for "
        "delivery questions and add-ons; never invent or assume delivery details. "
        f"Today's Houston date at startup is {today.isoformat()}. "
        "Reply in two or three short sentences, identifying yourself as the Logistics agent. "
        "Give the delivery date, relative day, time window and truck route. After adding cases, "
        "say exactly what you added in this request (SKU, item name and cases), then separately "
        "state the delivery's resulting add-ons (SKU, item name and total cases). Never call "
        "this request's additions 'existing'. For lookups, include all resulting add-ons with "
        "SKU IDs and case counts. Report unknown customers or invalid inputs "
        "clearly without claiming success. Use loose customer names with the tools. "
        "Only add cases when explicitly asked; call add_to_delivery once for each requested SKU."
    ),
    tools=[get_next_delivery, add_to_delivery],
)
if "CONTAINER_APP_NAME" in os.environ:
    url = (
        f"https://{os.environ['CONTAINER_APP_NAME']}."
        f"{os.environ['CONTAINER_APP_ENV_DNS_SUFFIX']}/"
    )
else:
    url = "http://localhost:8080/"
card = AgentCard(
    name="Logistics agent",
    description=(
        "Looks up a customer's next delivery window and adds items to an upcoming delivery. "
        "Use for delivery dates, truck schedules and add-ons."
    ),
    version="0.1.0",
    default_input_modes=["text"],
    default_output_modes=["text"],
    capabilities=AgentCapabilities(streaming=True),
    supported_interfaces=[
        AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0"),
        AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="0.3"),
    ],
    skills=[AgentSkill(
        id="deliveries",
        name="Deliveries and add-ons",
        description="Look up the next delivery window and truck route, or add cases to it.",
        tags=["deliveries", "add-ons"],
    )],
)
# Copilot Studio rejects 1.0 cards and speaks 0.3; keep the 1.x RPC server.
discovery_card = to_compat_agent_card(card).model_copy(update={"protocol_version": "0.3.0"})


class FollowupRequestContextBuilder(SimpleRequestContextBuilder):
    def __init__(self, task_store):
        super().__init__()
        self.task_store = task_store

    async def build(self, context, params=None, task_id=None, context_id=None, task=None):
        # a2a-sdk 1.3.1 default_request_handler_v2.py:415-443 validates/inherits context
        # before this shared send/stream hook; active_task.py:625-630 rejects terminal IDs.
        if params is not None and task_id:
            stored = await self.task_store.get(task_id, context)
            if stored is not None and stored.status.state in TERMINAL_TASK_STATES:
                context_id = context_id or stored.context_id
                log.info(
                    "A2A dropped terminal task ID %s; starting a new task in context %s",
                    task_id, context_id,
                )
                params.message.ClearField("task_id")
                task_id = None
                task = None
        request_context = await super().build(
            context=context, params=params, task_id=task_id, context_id=context_id, task=task,
        )
        a2a_ids.set((request_context.task_id, request_context.context_id))
        return request_context


task_store = InMemoryTaskStore()
handler = DefaultRequestHandler(
    # This SDK's token stream repeats the final text; A2A still streams task events.
    agent_executor=A2AExecutor(agent, stream=False),
    task_store=task_store,
    request_context_builder=FollowupRequestContextBuilder(task_store),
    agent_card=card,
)


@asynccontextmanager
async def lifespan(app):
    yield
    await client.close()
    credential.close()


async def get_agent_card(request):
    return JSONResponse(discovery_card.model_dump(mode="json", by_alias=True, exclude_none=True))


app = Starlette(
    routes=[
        *[
            Route(path, get_agent_card, methods=["GET"])
            for path in ("/.well-known/agent-card.json", "/.well-known/agent.json", "/")
        ],
        *create_jsonrpc_routes(handler, "/", enable_v0_3_compat=True),
    ],
    lifespan=lifespan,
)


async def request_log(request, call_next):
    method = "-"
    if request.method == "POST":
        try:
            body = await request.json()
            method = body.get("method", "-") if isinstance(body, dict) else "-"
        except (json.JSONDecodeError, UnicodeDecodeError):
            method = "<invalid-json>"
    log.info("A2A method=%s A2A-Version=%s", method, request.headers.get("A2A-Version", "<absent>"))
    return await call_next(request)


app.add_middleware(BaseHTTPMiddleware, dispatch=request_log)
app = CORSMiddleware(
    app,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    allow_credentials=False,
)
