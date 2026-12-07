import itertools
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from mcp.server.fastmcp import FastMCP

TODAY = datetime.now(ZoneInfo("America/Chicago")).date()
ORDERS = json.loads(Path(__file__).with_name("orders.json").read_text(encoding="utf-8"))
for order in ORDERS:
    # Resolve relative story dates once, so the demo works on any presentation day.
    order["delivery_date"] = (TODAY + timedelta(days=order.pop("day_offset"))).isoformat()
CUSTOMERS = sorted({order["customer"] for order in ORDERS})
CREDITS = {}
NEXT_ID = itertools.count(1001)
CREDIT_LOCK = Lock()

mcp = FastMCP("Order tools", stateless_http=True, json_response=True, host="0.0.0.0")


def match_customer(customer):
    query = customer.strip().casefold()
    matches = [name for name in CUSTOMERS if query and query in name.casefold()]
    if not matches:
        return None, {"message": f"No customer found matching '{customer}'."}
    if len(matches) > 1:
        return None, {"message": "Multiple customers match; use a more specific name.", "customers": matches}
    return matches[0], None


@mcp.tool()
def get_order_history(customer: str) -> dict:
    """Get recent order lines for a customer: SKU, item, cases and delivery date."""
    name, error = match_customer(customer)
    if error:
        return error
    return {"customer": name, "orders": [order for order in ORDERS if order["customer"] == name]}


@mcp.tool()
def create_credit_request(customer: str, sku: str, cases: int, reason: str) -> dict:
    """Open a credit request and return its ID. Does not judge credit policy eligibility."""
    name, error = match_customer(customer)
    if error:
        return error
    with CREDIT_LOCK:
        credit_id = f"CR-{next(NEXT_ID)}"
        credit = {
            "credit_id": credit_id,
            "customer": name,
            "sku": sku,
            "cases": cases,
            "reason": reason,
            "status": "open",
        }
        CREDITS[credit_id] = credit
    return credit


@mcp.tool()
def get_credit_request(credit_id: str) -> dict:
    """Look up a credit request by its ID."""
    return CREDITS.get(
        credit_id.strip().upper(), {"message": f"No credit request found with ID '{credit_id}'."}
    )


mcp_app = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Order tools", lifespan=lifespan)
app.mount("/", mcp_app)
