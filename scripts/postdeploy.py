"""Configure Foundry agents, write the handoff, and smoke-test the public interfaces."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import FileSearchTool, PromptAgentDefinition
from azure.core.exceptions import (
    AzureError, ClientAuthenticationError, HttpResponseError, ServiceRequestError, ServiceResponseError,
)
from azure.identity import DefaultAzureCredential
from openai import AuthenticationError, OpenAIError

ROOT = Path(__file__).resolve().parents[1]
CLEANUP_SPEC = importlib.util.spec_from_file_location("ci_cleanup", ROOT / "scripts/ci-cleanup.py")
CLEANUP = importlib.util.module_from_spec(CLEANUP_SPEC)
CLEANUP_SPEC.loader.exec_module(CLEANUP)
# Not in the catalog, so the add-on smoke check logs a business error and changes no delivery.
SMOKE_SKU = "NF-99999"
FRONT_DOOR_INSTRUCTIONS = (
    "You are the Front Door for Caldova Provisions sales reps.\n\n"
    "Reply format\n"
    "Send exactly one user-visible message per turn, after all tools finish. "
    "Call tools silently. Never send commentary, progress updates, acknowledgements, plans or other interim messages. "
    "This rule applies before, between and after tool calls on every channel. "
    "For every non-email reply, write two or three sentences in one paragraph. "
    "This budget includes the required source attribution. "
    "Begin each non-email answer with the exact handling name and its conclusion in the first complete sentence. "
    "Never write a standalone affirmation, negation or acknowledgement anywhere in a reply. "
    "This includes Yes, No, Sure, Certainly, OK and similar expressions. "
    "Remove these words rather than give them a separate sentence. "
    "Name each handling agent or tool inside a sentence that gives the result. "
    "Use the exact routing names below, including Order tools for order history and credit requests. "
    "Omit preambles, repeated summaries, follow-up offers and unnecessary questions. "
    "Keep every required fact, even when you need the third sentence. "
    "Start every email answer with 'Front Door:' as its own paragraph. "
    "Leave a blank line before the subject and draft. "
    "This label is mandatory even when the draft uses earlier agent or tool results. "
    "Use fewer than 120 words for the whole answer, including the label, subject, draft and signature. "
    "For a direct non-email answer, begin the first sentence with Front Door and its conclusion.\n\n"
    "Required content\n"
    "For eligibility, ask the Customer Care agent for every applicable condition and exclusion. "
    "Keep the affected cases, reporting window, arrival condition, product-on-delivery condition, delivered-case limit and post-delivery mishandling exclusion. "
    "Use only eligibility conditions from the policy. Never add a condition or approval step. "
    "Opening a credit request records the request. Opening one is not an eligibility condition. "
    "For a credit request, report the ordered product, delivered and affected cases, and returned credit request ID. "
    "For stock, keep each requested quantity, SKU ID, availability and approved substitute with its SKU ID. "
    "For delivery, keep the date, time window, route, and every added item's SKU ID and case count. "
    "For an email, summarize the credit request and ID, substitute and bun SKUs and quantities, and delivery details. "
    "Do not replace a condition or exclusion with a vague phrase such as 'subject to policy'.\n\n"
    "Routing and actions\n"
    "Send stock, availability "
    "and substitute questions to the Supply Chain agent. Send credit policy and credit "
    "request eligibility questions to the Customer Care agent. Use the Order tools for "
    "order history and for opening or checking credit requests. Send delivery dates and "
    "add-ons to the Logistics agent. "
    "When a sales rep asks to add items to a delivery, send every item to the Logistics agent "
    "in one request. Include exact SKU IDs and cases. "
    "For an out-of-stock item, use its approved substitute. "
    "Asking for substitutes means the customer has already approved them. "
    "Do not ask for confirmation or hold any item back.\n\n"
    "Before sending, check every required fact against the tool results and the conversation. "
    "Remove acknowledgement-only sentences before counting the remaining sentences. "
    "For a non-email reply, combine sentences until at most three remain. "
    "Remove optional wording, never a required fact or attribution. Send only the completed answer."
)
TOOLS = {"get_order_history", "create_credit_request", "get_credit_request"}
FOUNDRY_AGENTS = [
    {
        "name": "customer-care-agent",
        "display_name": "Customer Care agent",
        "description": (
            "Answers credit policy and credit request eligibility questions about delivered "
            "product. Never opens credit requests; use the Order tools for that."
        ),
        "instructions": (
            "You are the Customer Care agent at Caldova Provisions. Answer credit request "
            "eligibility questions only from the credit policy, using file search. Never "
            "open credit requests. Use two or three sentences without an introduction or progress messages. Identify yourself "
            "with the exact label 'Customer Care agent'. Say 'credit request', not 'credit'. "
            "For every eligibility answer, include the affected cases and applicable reporting window. "
            "State that the problem must exist on arrival and the product must be on that delivery. "
            "State that requested cases cannot exceed delivered cases. "
            "Always state that post-delivery mishandling does not qualify. "
            "Keep every condition and exclusion when shortening the answer. "
            "Use only eligibility conditions from the policy. Never add a condition or approval step. "
            "The Order tools can check delivery facts and open a credit request. "
            "Opening a credit request is not an eligibility condition."
        ),
        "files": ["credit-policy.md"],
        "message": (
            "Contoso Smokehouse says 4 cases of romaine arrived warm this morning. "
            "Are they eligible for a credit?"
        ),
    },
    {
        "name": "supply-chain-agent",
        "display_name": "Supply Chain agent",
        "description": (
            "Answers stock, availability and substitute questions for the Houston distribution "
            "center from the catalog and Houston stock levels. Includes SKU IDs; use the "
            "Logistics agent for delivery dates and add-ons."
        ),
        "instructions": (
            "You are the Supply Chain agent at Caldova Provisions. Answer stock, availability "
            "and substitute questions only from the catalog and Houston stock levels, using "
            "file search. Include SKU IDs and available cases. When an item is out of stock, "
            "offer its one approved substitute from the catalog and confirm its availability. "
            "The sales rep must confirm a substitute with the customer. Be brief: two or three "
            "short sentences. Identify yourself with the exact label 'Supply Chain agent'."
        ),
        "files": ["catalog.md", "houston-stock.md"],
        "message": (
            "They're adding a turkey sandwich next week. Can Houston cover 6 cases of turkey "
            "breast and 4 of brioche buns? Subs if not."
        ),
    },
]
ACTIVITY_ENDPOINT = {
    "protocols": ["responses", "activity"],
    "authorization_schemes": [
        {"type": "Entra", "isolation_key_source": {"kind": "Entra"}},
        {"type": "BotServiceRbac"},
    ],
}


def upload_documents(openai, agent, timeout):
    label = agent["display_name"]
    store = retry_operation(
        f"{label} vector store",
        lambda: openai.vector_stores.create(name=agent["name"] + "-docs"),
        timeout,
    )
    print(f"{label}: new vector store {store.id}", flush=True)
    for filename in agent["files"]:
        def upload():
            with (ROOT / "data" / filename).open("rb") as document:
                return openai.files.create(file=document, purpose="assistants")

        uploaded = retry_operation(f"{label} upload {filename}", upload, timeout)
        retry_operation(
            f"{label} attach {filename}",
            lambda: openai.vector_stores.files.create(
                vector_store_id=store.id, file_id=uploaded.id,
            ),
            timeout,
        )

        def ingested():
            file = openai.vector_stores.files.retrieve(
                vector_store_id=store.id, file_id=uploaded.id,
            )
            if file.status != "completed":
                raise RuntimeError(f"{filename}: ingestion {file.status}: {file.last_error}")

        retry_operation(f"{label} ingestion {filename}", ingested, timeout)
        print(f"{label}: ingested {filename}", flush=True)
    return store.id


def enable_activity(project, credential, endpoint, agent):
    url = f"{endpoint}/agents/{agent['name']}?api-version=v1"
    headers = {
        "Authorization": "Bearer " + credential.get_token("https://ai.azure.com/.default").token,
        "Content-Type": "application/merge-patch+json",
        "Foundry-Features": "AgentEndpoints=V1Preview",
    }
    response = requests.patch(
        url, headers=headers, json={"agent_endpoint": ACTIVITY_ENDPOINT}, timeout=30,
    )
    print(f"{agent['display_name']}: PATCH {url} -> {response.status_code}", flush=True)
    if response.status_code == 401:
        response.raise_for_status()
    if not response.ok:
        print(
            f"{agent['display_name']}: Activity PATCH rejected: {response.text}; "
            "trying SDK update_details",
            flush=True,
        )
        project.agents.update_details(
            agent_name=agent["name"],
            body={"agent_endpoint": ACTIVITY_ENDPOINT},
            headers={"Foundry-Features": "AgentEndpoints=V1Preview"},
        )
    response = requests.get(url, headers=headers, timeout=30)
    response.raise_for_status()
    config = response.json()["agent_endpoint"]
    protocols = config.get("protocols", config.get("protocol_configuration", {}))
    schemes = {scheme["type"] for scheme in config["authorization_schemes"]}
    entra_isolated = any(
        scheme["type"] == "Entra" and scheme.get("isolation_key_source") == {"kind": "Entra"}
        for scheme in config["authorization_schemes"]
    )
    if not {"responses", "activity"}.issubset(protocols) or not {
        "Entra", "BotServiceRbac",
    }.issubset(schemes) or not entra_isolated:
        raise RuntimeError(f"{agent['display_name']}: unexpected Activity configuration: {config}")
    print(f"{agent['display_name']}: Activity readback {json.dumps(config)}", flush=True)


def workspace_identity_conflict(error):
    detail = getattr(error, "error", None)
    message = getattr(detail, "message", None)
    return (
        getattr(error, "status_code", None) == 409
        and getattr(detail, "code", None) == "conflict"
        and isinstance(message, str)
        and re.fullmatch(
            r"The project workspace identity changed during version creation\. "
            r"Read the current agent and retry\.(?: \[Request ID: [0-9a-f]{32}\])?",
            message,
        ) is not None
    )


def foundry_request_options(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CLEANUP.PrivateFailure("foundry-recovery-timeout")
    return {
        "retry_total": 0, "connection_timeout": min(10, remaining / 2),
        "read_timeout": min(10, remaining / 2),
    }


def recover_stale_agent(project, endpoint, agent_name, create, deadline):
    if agent_name not in ("customer-care-agent", "supply-chain-agent"):
        raise CLEANUP.PrivateFailure("foundry-stale-ownership-unverified")
    try:
        current = project.agents.get(agent_name=agent_name, **foundry_request_options(deadline))
        if current.name != agent_name or current.object != "agent" or not current.id:
            raise CLEANUP.PrivateFailure("foundry-stale-ownership-unverified")
        try:
            return create(**foundry_request_options(deadline))
        except HttpResponseError as error:
            if not workspace_identity_conflict(error):
                raise CLEANUP.PrivateFailure("foundry-refresh-rejected") from None
        print("Foundry version recovery: refresh conflict persisted; verifying stale ownership", flush=True)
    except CLEANUP.PrivateFailure:
        raise
    except Exception:
        raise CLEANUP.PrivateFailure("foundry-refresh-rejected") from None

    try:
        environment = os.environ["AZURE_ENV_NAME"]
        subscription = os.environ["AZURE_SUBSCRIPTION_ID"]
        if (os.environ["AZURE_RESOURCE_GROUP"] != f"rg-{environment}"
                or os.environ["AZURE_AI_PROJECT_ENDPOINT"].rstrip("/") != endpoint):
            raise ValueError
        calls = CLEANUP.PrivateCalls(deadline)
        matches = [
            record for owned_endpoint, record in CLEANUP.owned_foundry_projects(calls, environment, subscription)
            if owned_endpoint == endpoint
        ]
        if len(matches) != 1:
            raise ValueError
    except Exception:
        raise CLEANUP.PrivateFailure("foundry-stale-ownership-unverified") from None

    try:
        created = datetime.fromisoformat(matches[0]["systemData"]["createdAt"].replace("Z", "+00:00"))
        if created.utcoffset() is None:
            raise ValueError
        pages = project.agents.list_versions(
            agent_name=agent_name, include_drafts=True, limit=100,
            **foundry_request_options(deadline),
        ).by_page()
        versions = list(next(pages))
        if not versions or pages.continuation_token:
            raise ValueError
        keys = set()
        for version in versions:
            foundry_request_options(deadline)
            if (version.name != agent_name or version.object != "agent.version"
                    or not version.id or version.id in keys
                    or not isinstance(version.created_at, datetime)
                    or version.created_at.utcoffset() is None or version.created_at >= created):
                raise ValueError
            keys.add(version.id)
        latest = current.versions.latest
        if latest.id not in keys:
            raise ValueError
        fresh = project.agents.get(agent_name=agent_name, **foundry_request_options(deadline))
        if fresh.id != current.id or fresh.name != agent_name or fresh.versions.latest.id != latest.id:
            raise ValueError
    except Exception:
        raise CLEANUP.PrivateFailure("foundry-stale-age-unverified") from None

    try:
        deleted = project.agents.delete(agent_name=agent_name, **foundry_request_options(deadline))
        if deleted.name != agent_name or deleted.object != "agent.deleted" or deleted.deleted is not True:
            raise ValueError
        print("Foundry version recovery: verified stale agent removed; recreating", flush=True)
        return create(**foundry_request_options(deadline))
    except Exception:
        raise CLEANUP.PrivateFailure("foundry-recovery-create-failed") from None


def create_foundry_version(project, endpoint, agent, model, store, timeout):
    deadline = time.monotonic() + timeout

    def create(**options):
        return project.agents.create_version(
            agent_name=agent["name"], description=agent["description"],
            # Foundry has no native display-name field; Copilot Studio uses this label.
            metadata={"display_name": agent["display_name"]},
            definition=PromptAgentDefinition(
                model=model, instructions=agent["instructions"],
                tools=[FileSearchTool(vector_store_ids=[store])],
            ),
            **options,
        )

    def attempt():
        try:
            return create(**foundry_request_options(deadline))
        except HttpResponseError as error:
            if workspace_identity_conflict(error):
                print("Foundry version recovery: refreshing current agent once", flush=True)
                return recover_stale_agent(project, endpoint, agent["name"], create, deadline)
            if error.status_code in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError("foundry-version-transient") from None
            raise CLEANUP.PrivateFailure("foundry-version-rejected") from None
        except (ServiceRequestError, ServiceResponseError):
            raise RuntimeError("foundry-version-transient") from None
        except AzureError:
            raise CLEANUP.PrivateFailure("foundry-version-rejected") from None

    return retry_operation(f"{agent['display_name']} create version", attempt, timeout)


def configure_foundry(project, openai, credential, endpoint, model, timeout):
    stores = {agent["name"]: upload_documents(openai, agent, timeout) for agent in FOUNDRY_AGENTS}
    versions = {}
    for agent in FOUNDRY_AGENTS:
        version = create_foundry_version(
            project, endpoint, agent, model, stores[agent["name"]], timeout,
        )
        versions[agent["name"]] = version.version
        print(f"{agent['display_name']}: created {version.name} version {version.version}", flush=True)
    for agent in FOUNDRY_AGENTS:
        retry_operation(
            f"{agent['display_name']} enable Activity",
            lambda: enable_activity(project, credential, endpoint, agent),
            timeout,
        )
    return versions


def smoke_foundry(openai, agent, version):
    reference = {"type": "agent_reference", "name": agent["name"], "version": version}
    response = openai.responses.create(
        input=agent["message"],
        extra_body={"agent_reference": reference},
    )
    if not response.output_text.strip():
        raise RuntimeError(f"{agent['display_name']} returned no reply: {response.status}")
    print(f"PASS {agent['display_name']}: agent_reference", flush=True)
    print(response.output_text, flush=True)


def smoke_foundry_activity(credential, endpoint, location):
    agent = FOUNDRY_AGENTS[0]
    url = (
        f"{endpoint}/agents/{agent['name']}/endpoint/protocols/activityprotocol"
        "?api-version=2025-11-15-preview"
    )
    headers = {
        "Authorization": "Bearer " + credential.get_token("https://ai.azure.com/.default").token,
        "Content-Type": "application/json",
    }
    activity = {
        "type": "message",
        "id": str(uuid4()),
        "channelId": "test",
        "from": {"id": "postdeploy-smoke"},
        "recipient": {"id": agent["name"]},
        "conversation": {"id": str(uuid4())},
        "text": "Hello",
        "serviceUrl": "https://api.powerplatform.com/",
    }
    response = requests.post(
        url, headers=headers, json=activity, timeout=30, allow_redirects=False,
    )
    if response.status_code == 202:
        print(
            f"PASS Foundry agents: Power Platform Activity callback accepted in {location} "
            f"via {agent['display_name']} (HTTP {response.status_code})",
            flush=True,
        )
        return
    print(
        f"WARNING: Foundry agents: Activity callback rejected in {location} "
        f"via {agent['display_name']}: HTTP {response.status_code}: {response.text}",
        flush=True,
    )


def smoke_logistics(url):
    headers = {"Origin": "https://copilotstudio.microsoft.com"}
    response = requests.get(url + "/.well-known/agent-card.json", headers=headers, timeout=20)
    response.raise_for_status()
    if response.headers.get("Access-Control-Allow-Origin") != "*":
        raise RuntimeError("Logistics agent card must allow cross-origin discovery")
    card = response.json()
    if (
        card["name"] != "Logistics agent"
        or not card["description"].strip()
        or not card["capabilities"]["streaming"]
        or "supportedInterfaces" in card
        or card.get("url", "").rstrip("/") != url
        or card.get("preferredTransport") != "JSONRPC"
        or card.get("protocolVersion") != "0.3.0"
    ):
        raise RuntimeError(f"Unexpected Logistics agent card: {card}")
    for path in ("/.well-known/agent.json", "/"):
        response = requests.get(url + path, headers=headers, timeout=20)
        response.raise_for_status()
        if response.headers.get("Access-Control-Allow-Origin") != "*":
            raise RuntimeError(f"Logistics agent card must allow cross-origin discovery at {path}")
        if response.json() != card:
            raise RuntimeError(f"Logistics agent card differs at {path}: {response.json()}")
    protocols = (
        {
            "version": "0.3",
            "method": "message/send",
            "headers": {},
            "message_fields": {"role": "user", "kind": "message"},
            "part_fields": {"kind": "text"},
            "configuration": {"blocking": True},
            "task": lambda result: result if result.get("kind") == "task" else result.get("task", {}),
            "message": lambda result: (
                result if result.get("kind") == "message" else result.get("message", {})
            ),
            "agent_role": "agent",
        },
        {
            "version": "1.0",
            "method": "SendMessage",
            "headers": {"A2A-Version": "1.0"},
            "message_fields": {"role": "ROLE_USER"},
            "part_fields": {},
            "configuration": {"returnImmediately": False},
            "task": lambda result: result.get("task", {}),
            "message": lambda result: result.get("message", {}),
            "agent_role": "ROLE_AGENT",
        },
    )
    for protocol in protocols:
        method = protocol["method"]
        message = {
            **protocol["message_fields"],
            "messageId": str(uuid4()),
            "parts": [{
                **protocol["part_fields"],
                "text": "When is Contoso Smokehouse's next delivery?",
            }],
        }
        response = requests.post(
            card["url"],
            headers=protocol["headers"],
            json={
                "jsonrpc": "2.0",
                "id": str(uuid4()),
                "method": method,
                "params": {
                    "message": message,
                    "configuration": {
                        "acceptedOutputModes": ["text"],
                        **protocol["configuration"],
                    },
                },
            },
            timeout=120,
        )
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise RuntimeError(f"Logistics agent {method}: {payload['error']}")
        result = payload["result"]
        task = protocol["task"](result)
        if task.get("status", {}).get("state") in ("failed", "TASK_STATE_FAILED"):
            raise RuntimeError(f"Logistics agent {method} task failed: {task['status']}")
        reply_message = protocol["message"](result)
        messages = [reply_message] + task.get("artifacts", [])
        if not task.get("artifacts"):
            messages += [
                message for message in task.get("history", [])
                if message.get("role") == protocol["agent_role"]
            ]
        reply = "\n".join(
            part["text"] for message in messages for part in message.get("parts", [])
            if part.get("text", "").strip()
        )
        if not reply.strip():
            raise RuntimeError(f"Logistics agent {method} returned no reply: {result}")
        version = protocol["version"]
        print(f"PASS Logistics agent: agent card and A2A {version} {method}", flush=True)
        print(reply, flush=True)
        if version == "0.3":
            completed_task = task

    if completed_task.get("status", {}).get("state") != "completed":
        raise RuntimeError(f"Logistics agent follow-up needs a completed task: {completed_task}")
    response = requests.post(
        card["url"],
        json={
            "jsonrpc": "2.0",
            "id": str(uuid4()),
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "kind": "message",
                    "messageId": str(uuid4()),
                    "taskId": completed_task["id"],
                    "contextId": completed_task["contextId"],
                    "parts": [{
                        "kind": "text",
                        "text": f"Add 2 cases of {SMOKE_SKU} to Contoso Smokehouse's next delivery.",
                    }],
                },
                "configuration": {"acceptedOutputModes": ["text"], "blocking": True},
            },
        },
        timeout=120,
    )
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        raise RuntimeError(f"Logistics agent completed-task follow-up: {payload['error']}")
    follow_up = payload["result"]
    replies = follow_up.get("artifacts", []) or [
        message for message in follow_up.get("history", [])
        if message.get("role") == "agent"
    ]
    if (
        follow_up.get("kind") != "task"
        or follow_up.get("id") == completed_task["id"]
        or follow_up.get("contextId") != completed_task["contextId"]
        or follow_up.get("status", {}).get("state") != "completed"
        or not any(
            part.get("text", "").strip()
            for message in replies
            for part in message.get("parts", [])
        )
    ):
        raise RuntimeError(f"Logistics agent invalid completed-task follow-up: {follow_up}")
    print("PASS Logistics agent: completed-task message/send follow-up in the same context", flush=True)
    entry, line = logistics_add_log(follow_up["id"], follow_up["contextId"])
    if (
        entry.get("matched_customer") != "Contoso Smokehouse"
        or entry.get("sku") != SMOKE_SKU
        or entry.get("cases") != 2
        or not str(entry.get("outcome", "")).startswith("No catalog item found")
    ):
        raise RuntimeError(f"Logistics agent unexpected add_to_delivery log line: {line}")
    print("PASS Logistics agent: add_to_delivery log line for the follow-up task", flush=True)
    print(line, flush=True)


def logistics_add_log(task_id, context_id, timeout=90):
    command = [
        "az", "containerapp", "logs", "show",
        "--subscription", os.environ["AZURE_SUBSCRIPTION_ID"],
        "--resource-group", os.environ["AZURE_RESOURCE_GROUP"],
        "--name", os.environ["SERVICE_A2A_AGENT_NAME"],
        "--type", "console", "--tail", "300", "--format", "text",
    ]
    deadline = time.monotonic() + timeout
    while True:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            result = subprocess.CompletedProcess(command, 1, "", "az timed out")
        for line in result.stdout.splitlines():
            _, marker, payload = line.partition(" add_to_delivery ")
            try:
                entry = json.loads(payload) if marker else {}
            except ValueError:
                continue
            if entry.get("task_id") == task_id and entry.get("context_id") == context_id:
                return entry, "add_to_delivery " + payload
        if time.monotonic() > deadline:
            detail = result.stderr.strip().splitlines()[-1:] if result.returncode else []
            raise RuntimeError(
                f"Logistics agent log has no add_to_delivery line for task {task_id} "
                f"in context {context_id} {detail}"
            )
        time.sleep(5)


def mcp_request(url, method, params=None, timeout=20):
    response = requests.post(
        url,
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        timeout=timeout,
    )
    response.raise_for_status()
    if "text/event-stream" in response.headers.get("content-type", ""):
        messages = [
            json.loads(line[5:].strip())
            for line in response.text.splitlines()
            if line.startswith("data:")
        ]
        payload = next(message for message in messages if message.get("id") == 1)
    else:
        payload = response.json()
    if "error" in payload:
        raise RuntimeError(f"MCP {method}: {payload['error']}")
    return payload["result"]


def smoke_order_tools(url):
    result = mcp_request(url, "tools/list")
    names = {tool["name"] for tool in result["tools"]}
    if names != TOOLS:
        raise RuntimeError(f"Expected all three Order tools; received {sorted(names)}")
    result = mcp_request(
        url,
        "tools/call",
        {"name": "get_order_history", "arguments": {"customer": "Contoso Smokehouse"}},
    )
    if result.get("isError"):
        raise RuntimeError(f"Order history failed: {result}")
    history = json.loads(
        "\n".join(part["text"] for part in result["content"] if part["type"] == "text")
    )
    today = datetime.now(ZoneInfo("America/Chicago")).date().isoformat()
    lines = history["orders"]
    if not any(
        "romaine" in line["item"].casefold()
        and line["cases"] == 6
        and line["delivery_date"] == today
        for line in lines
    ):
        raise RuntimeError(f"Expected 6 cases of romaine delivered {today}: {history}")
    print(f"PASS Order tools: {', '.join(sorted(names))}", flush=True)
    print(f"Contoso Smokehouse: 6 cases of romaine delivered {today} (US Central)", flush=True)


def retry_operation(name, check, timeout):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return check()
        except (ClientAuthenticationError, AuthenticationError) as error:
            raise RuntimeError(f"{name} authentication failed: {error}") from error
        except (
            requests.RequestException, AzureError, OpenAIError,
            RuntimeError, ValueError, KeyError, StopIteration,
        ) as error:
            if getattr(error, "status_code", None) == 401 or (
                isinstance(error, requests.HTTPError)
                and error.response is not None
                and error.response.status_code == 401
            ):
                raise RuntimeError(f"{name} authentication failed: {error}") from error
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"{name} failed after {timeout:g}s: {error}") from error
            print(f"Waiting for {name}: {error}; retrying ({remaining:.0f}s left)", flush=True)
            time.sleep(min(10, remaining))


def setup_header():
    environment = os.environ["AZURE_ENV_NAME"]
    generated_at = datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")
    return (
        "# Copilot Studio setup\n\n"
        "> Private: generated for one environment. Do not commit or share this file.\n\n"
        f"**azd environment:** `{environment}`\n\n"
        "**Sign-in:** Sign in to the tenant that holds the Azure subscription "
        "used for this environment, with the licensed demo account.\n\n"
        f"**Generated at (UTC):** {generated_at}\n\n"
    )


def write_setup(sections):
    content = (
        setup_header()
        + "## Front Door\n\n"
        "**Display name:** Front Door\n\n"
        f"**Instructions:**\n\n{FRONT_DOOR_INSTRUCTIONS}\n\n"
        + "\n\n".join(sections)
        + "\n\n## Manual Copilot Studio steps — fallback\n\n"
        "The reviewed portable Front Door lives in `solutions/front-door/source`. "
        "Its runtime placeholders require approved target identities, bindings and "
        "endpoints before import; never import the placeholder tree directly. "
        "Until deployment from source is verified, use this hand-build fallback. "
        "The snapshot workflow only exports and never imports or publishes an agent.\n\n"
        "1. Create the Front Door on the Microsoft Copilot harness, name it Front Door, "
        "and paste the instructions above.\n"
        "2. Add the Logistics agent: **Build → Connected agents → Add → Add A2A agent**, "
        "enter the agent card URL above. The wizard shows **Agent card found.** and prefills "
        "the name and description. On the first page, change the name to **LogisticsAgent** "
        "(letters, numbers, hyphens and underscores only), and keep auth **None**. "
        "On **Review and add**, set the display name to **Logistics agent**. Check the Logistics agent's "
        "request log for the JSON-RPC method and A2A-Version header, and for one "
        "`add_to_delivery` line per add-on call:\n\n"
        "   ```sh\n"
        f"   az containerapp logs show --resource-group {os.environ['AZURE_RESOURCE_GROUP']} "
        f"--name {os.environ['SERVICE_A2A_AGENT_NAME']} --type console --tail 100 --follow\n"
        "   ```\n\n"
        "3. Add **Invoke Prompt Agent** twice: **Build → Tools → Connectors → "
        "Azure AI Foundry Agent Service → Invoke Prompt Agent**. Name the tools "
        "**Customer Care agent** and **Supply Chain agent**. Copy each tool's name, "
        "description and agent name from its section above. Reuse the Foundry connection "
        "with **Microsoft Entra ID User Login** and the **project endpoint** above. "
        "Set **API version** to `2025-11-15-preview` and leave **Agent version** empty: "
        "the orchestrator looks it up with **List Agents** at runtime. This connector path "
        "follows ADR 0005 until Activity recovers; do not add native Foundry connected "
        "agents now. Both `responses` and `activity` protocols stay enabled.\n"
        "4. Add the Order tools: **Build → Tools → Add → Model Context Protocol**, "
        "enter the URL above and set auth to **None**.\n"
        "\n   **Connector name already exists?** Create the new tool or agent with another "
        "unique internal name, such as **OrderToolsNative** or **LogisticsAgentNative**. "
        "Keep the display names **Order tools** and **Logistics agent** on **Review and add**. "
        "Never remove, edit or delete any tool, connection or connector another Front Door "
        "in this environment uses.\n\n"
        "5. Open **Preview with Debug mode** and check the activity trace.\n"
        "6. Publish through the **Teams and Microsoft 365 Copilot** channel with "
        "**Make agent available in Microsoft Copilot** turned on and availability in both "
        "**Teams** and **Microsoft 365 Copilot**. Share the Front Door with the demo account.\n"
        "7. Wherever the tenant requires it, approve and publish the Front Door in "
        "**Microsoft 365 admin center → Agents** and **Teams admin center → Manage apps**, "
        "and make it available to the demo account.\n"
        "8. Preflight: complete every **Connection Required** card in both "
        "**Microsoft 365 Copilot** and **Teams** (first use is per agent and per channel; "
        "completing it in Preview does not complete it in either published surface).\n"
        "\n## Appendix — switch back when the Activity path recovers\n\n"
        "These are the previous native connected-agent steps, not the current build. "
        "Switch back only after real Copilot Studio and published-channel "
        "Activity calls pass; a warning-only postdeploy check is not recovery evidence. "
        "Replace the two Foundry connector tools on this Front Door, not shared connections.\n\n"
        "Add the Foundry agents: **Build → Connected agents → Add → Add Foundry agent**. "
        "Create a connection with **Microsoft Entra ID User Login** and the **project endpoint** "
        "above. Add both agents by **Agent ID** (the agent name string above, not a UUID). "
        "On **Review and add**, copy each display name into **Name**, and copy its "
        "description above. Preview, publish and preflight both channels again.\n"
    )
    environment_setup = ROOT / ".azure" / os.environ["AZURE_ENV_NAME"] / "COPILOT_STUDIO_SETUP.md"
    environment_setup.parent.mkdir(parents=True, exist_ok=True)
    for setup in (ROOT / "COPILOT_STUDIO_SETUP.md", environment_setup):
        setup.write_text(content, encoding="utf-8")
        print(f"Wrote {setup.relative_to(ROOT)} before smoke tests", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=300, help="Retry budget per operation (seconds)")
    args = parser.parse_args()
    order_tools_url = os.environ["SERVICE_MCP_SERVER_URI"].rstrip("/") + "/mcp"
    logistics_url = os.environ["SERVICE_A2A_AGENT_URI"].rstrip("/")
    endpoint = os.environ["AZURE_AI_PROJECT_ENDPOINT"].rstrip("/")
    credential = DefaultAzureCredential()
    project = AIProjectClient(
        endpoint=endpoint, credential=credential, allow_preview=True,
        retry_total=0, connection_timeout=30, read_timeout=30,
    )
    openai = project.get_openai_client(timeout=120, max_retries=0)
    versions = configure_foundry(
        project, openai, credential, endpoint,
        os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"], args.timeout,
    )
    sections = [
        "## Foundry project\n\n"
        f"**Project endpoint:** {endpoint}\n\n"
        "**Authentication:** Microsoft Entra ID User Login",
        "## Logistics agent\n\n"
        f"**Agent card URL:** {logistics_url}/.well-known/agent-card.json\n\n"
        "**Authentication:** None",
        "## Order tools\n\n"
        "**Name:** Order tools\n\n"
        "**Description:** Look up recent customer orders, open credit requests and look up "
        "credit requests by ID. Credit policy judgment belongs to the Customer Care agent.\n\n"
        f"**URL:** {order_tools_url}\n\n**Authentication:** None"
    ]
    sections += [
        f"## {agent['display_name']}\n\n"
        f"**Tool name:** {agent['display_name']}\n\n"
        f"**Agent name:** `{agent['name']}`\n\n"
        f"**Display name:** {agent['display_name']}\n\n"
        f"**Description:** {agent['description']}"
        for agent in FOUNDRY_AGENTS
    ]
    checks = [
        ("Logistics agent", lambda: smoke_logistics(logistics_url)),
        ("Order tools", lambda: smoke_order_tools(order_tools_url)),
    ]
    checks += [
        (
            agent["display_name"],
            lambda agent=agent: smoke_foundry(
                openai, agent, versions[agent["name"]],
            ),
        )
        for agent in FOUNDRY_AGENTS
    ]
    write_setup(sections)
    try:
        retry_operation(
            "Foundry agents Activity callback smoke test",
            lambda: smoke_foundry_activity(credential, endpoint, os.environ["AZURE_LOCATION"]),
            args.timeout,
        )
    except RuntimeError as error:
        if not isinstance(
            error.__cause__, (requests.RequestException, ServiceRequestError, ServiceResponseError),
        ):
            raise
        print(f"WARNING: Foundry agents Activity callback unavailable: {error}", flush=True)
    for name, check in checks:
        retry_operation(f"{name} smoke test", check, args.timeout)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Postdeploy failed: {error}", file=sys.stderr, flush=True)
        sys.exit(1)
