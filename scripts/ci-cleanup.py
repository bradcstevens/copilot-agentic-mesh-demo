"""Destroy this GitHub run's environments, or one explicitly selected demo environment."""

import argparse
import base64
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse


TERMINAL = {"succeeded", "failed", "canceled", "cancelled"}
GRAPH = "https://graph.microsoft.com/v1.0/"
ARM = "https://management.azure.com"
AGENT_TYPES = {
    "agentIdentity": "servicePrincipals",
    "agentIdentityBlueprint": "applications",
}


class PrivateFailure(Exception):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def private_json(text):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise PrivateFailure("schema")
            value[key] = item
        return value

    def constant(_):
        raise PrivateFailure("schema")

    try:
        if len(text) > 2 * 1024 * 1024:
            raise PrivateFailure("schema")
        return json.loads(text, object_pairs_hook=unique, parse_constant=constant)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise PrivateFailure("schema") from None


def fields(value, required, optional=None):
    optional = optional or {}
    if (not isinstance(value, dict) or not set(required) <= value.keys()
            or value.keys() - (required.keys() | optional.keys())):
        raise PrivateFailure("schema")
    for key, kind in {**required, **optional}.items():
        if key in value and not isinstance(value[key], kind):
            raise PrivateFailure("schema")
    return value


def resources(records, kind):
    optional = {
        "etag": str, "kind": str, "location": str, "properties": (dict, type(None)),
        "identity": (dict, type(None)), "sku": (dict, type(None)),
        "systemData": (dict, type(None)), "tags": (dict, type(None)),
    }
    if not isinstance(records, list):
        raise PrivateFailure("schema")
    seen = set()
    for record in records:
        fields(record, {"id": str, "name": str, "type": str}, optional)
        if (not record["id"].strip() or not record["name"].strip()
                or record["type"].casefold() != kind.casefold()
                or record["id"].casefold() in seen):
            raise PrivateFailure("schema")
        seen.add(record["id"].casefold())
        if any(not isinstance(key, str) or not isinstance(value, str)
               for key, value in (record.get("tags") or {}).items()):
            raise PrivateFailure("schema")
    return records


class PrivateCalls:
    def __init__(self, deadline, status=None):
        self.deadline = deadline
        self.status = status if status is not None else CleanupStatus()

    def timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise PrivateFailure("timeout")
        return min(20, remaining)

    def cli(self, args):
        try:
            result = command(
                ["az", *args, "--only-show-errors", "--output", "json"],
                status=self.status, timeout=self.timeout(),
                env={**os.environ, "AZURE_CORE_ONLY_SHOW_ERRORS": "true"},
            )
        except subprocess.TimeoutExpired:
            raise PrivateFailure("timeout") from None
        except (RuntimeError, OSError, UnicodeError, subprocess.SubprocessError):
            raise PrivateFailure("service") from None
        return private_json(result) if result.strip() else None

    def token(self, resource):
        token = self.cli(["account", "get-access-token", "--resource", resource,
                          "--query", "accessToken"])
        if not isinstance(token, str) or not token:
            raise PrivateFailure("schema")
        return token

    def request(self, url, token, method="GET", missing=False):
        timeout = self.timeout()
        request_deadline = min(self.deadline, time.monotonic() + timeout)
        if not re.fullmatch(r"[A-Za-z0-9._-]+", token):
            raise PrivateFailure("schema")

        def decode(raw):
            self.timeout()
            body, separator, code = raw.rpartition("\n")
            if not separator or not re.fullmatch(r"[0-9]{3}", code):
                raise PrivateFailure("schema")
            if code == "404" and missing:
                return None
            if not 200 <= int(code) < 300:
                raise PrivateFailure("authorization" if code in {"401", "403"} else "service")
            value = private_json(body) if body else None
            if time.monotonic() >= request_deadline:
                raise PrivateFailure("timeout")
            return value

        try:
            # stdin keeps the bearer token out of command arguments and files.
            return command([
                "curl", "--disable", "--globoff", "--silent", "--show-error", "--proto", "=https",
                "--max-redirs", "0", "--max-time", str(timeout),
                "--max-filesize", str(2 * 1024 * 1024), "--config", "-",
                "--request", method, "--url", url, "--write-out", "\\n%{http_code}",
            ], status=self.status, timeout=timeout, decode=decode,
                input=f'header = "Authorization: Bearer {token}"\nheader = "Accept: application/json"\n')
        except (TimeoutError, subprocess.TimeoutExpired):
            raise PrivateFailure("timeout") from None
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
            raise PrivateFailure("service") from None

    def collection(self, path, token):
        url = GRAPH + path
        expected = urllib.parse.urlsplit(url)
        seen = set()
        records = []
        while url:
            self.timeout()
            parsed = urllib.parse.urlsplit(url)
            if (parsed.scheme, parsed.netloc, parsed.path, parsed.fragment) != (
                    expected.scheme, expected.netloc, expected.path, "") or url in seen:
                raise PrivateFailure("schema")
            seen.add(url)
            value = self.request(url, token)
            self.timeout()
            if not isinstance(value, dict) or set(value) - {
                    "value", "@odata.context", "@odata.nextLink"}:
                raise PrivateFailure("schema")
            if not isinstance(value.get("value"), list):
                raise PrivateFailure("schema")
            records.extend(value["value"])
            url = value.get("@odata.nextLink")
            if url is not None and (not isinstance(url, str) or not url):
                raise PrivateFailure("schema")
        return records

    def arm_collection(self, path):
        url = ARM + path + "?api-version=2025-06-01"
        expected = urllib.parse.urlsplit(url)
        seen, records = set(), []
        while url:
            self.timeout()
            parsed = urllib.parse.urlsplit(url)
            if ((parsed.scheme, parsed.netloc, parsed.path.casefold(), parsed.fragment) != (
                    expected.scheme, expected.netloc, expected.path.casefold(), "")
                    or url in seen):
                raise PrivateFailure("schema")
            seen.add(url)
            page = self.cli(["rest", "--method", "GET", "--resource", ARM + "/", "--url", url])
            self.timeout()
            fields(page, {"value": list}, {"nextLink": (str, type(None))})
            records.extend(page["value"])
            url = page.get("nextLink")
        return records

    def agents(self, endpoint):
        names, identities, cursors = set(), set(), set()
        query = {"api-version": "v1", "limit": 100}
        while True:
            self.timeout()
            page = self.cli([
                "rest", "--method", "GET", "--resource", "https://ai.azure.com/",
                "--url", endpoint + "/agents?" + urllib.parse.urlencode(query),
            ])
            self.timeout()
            fields(page, {"object": str, "data": list, "has_more": bool},
                   {"first_id": (str, type(None)), "last_id": (str, type(None))})
            if page["object"] != "list":
                raise PrivateFailure("schema")
            for record in page["data"]:
                fields(record, {"object": str, "id": str, "name": str, "versions": dict},
                       {"configuration_state": str, "state": str, "description": str, "metadata": dict})
                name, key = record["name"], record["id"]
                if (record["object"] != "agent" or not key.strip() or len(key) > 1024
                        or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", name)
                        or name in names or key in identities):
                    raise PrivateFailure("schema")
                names.add(name)
                identities.add(key)
            if page["data"]:
                if (page.get("first_id") != page["data"][0]["id"]
                        or page.get("last_id") != page["data"][-1]["id"]):
                    raise PrivateFailure("schema")
            elif page["has_more"] or page.get("first_id") or page.get("last_id"):
                raise PrivateFailure("schema")
            if not page["has_more"]:
                return names
            cursor = page["last_id"]
            if cursor in cursors:
                raise PrivateFailure("schema")
            cursors.add(cursor)
            query["after"] = cursor

    def agent_versions(self, endpoint, agent_name):
        if agent_name not in ("customer-care-agent", "supply-chain-agent"):
            raise PrivateFailure("ownership")
        query = urllib.parse.urlencode({"api-version": "v1", "limit": 100, "include_drafts": "true"})
        page = self.cli([
            "rest", "--method", "GET", "--resource", "https://ai.azure.com/",
            "--url", endpoint + f"/agents/{agent_name}/versions?" + query,
        ])
        self.timeout()
        fields(page, {"object": str, "data": list, "has_more": bool},
               {"first_id": (str, type(None)), "last_id": (str, type(None))})
        if page["object"] != "list" or page["has_more"] or not 0 < len(page["data"]) <= 100:
            raise PrivateFailure("schema")
        keys = set()
        for version in page["data"]:
            fields(version, {"object": str, "id": str, "name": str, "version": str,
                             "created_at": (int, float), "definition": dict, "metadata": dict},
                   {"description": (str, type(None)), "draft": bool, "status": (str, type(None)),
                    "instance_identity": (dict, type(None)), "blueprint": (dict, type(None)),
                    "blueprint_reference": (dict, type(None)), "agent_guid": (str, type(None))})
            if (version["object"] != "agent.version" or version["name"] != agent_name
                    or not version["id"].strip() or version["id"] in keys
                    or not re.fullmatch(r"[1-9][0-9]*", version["version"])
                    or type(version["created_at"]) not in (int, float)):
                raise PrivateFailure("schema")
            keys.add(version["id"])
        if (page.get("first_id") != page["data"][0]["id"]
                or page.get("last_id") != page["data"][-1]["id"]):
            raise PrivateFailure("schema")
        return page["data"]


def workspace_identity_conflict(error):
    try:
        status, code, message = error.status_code, error.error.code, error.error.message
    except AttributeError:
        return False
    return (
        status == 409 and code == "conflict" and isinstance(message, str)
        and re.fullmatch(
            r"The project workspace identity changed during version creation\. "
            r"Read the current agent and retry\.(?: \[Request ID: [0-9a-f]{32}\])?",
            message,
        ) is not None
    )


def stale_version_ids(versions, project_created):
    if not versions or project_created.utcoffset() is None:
        raise PrivateFailure("schema")
    for version in versions:
        timestamp = version["created_at"]
        # Service timestamps have second precision; an overlapping second proves no ordering.
        if type(timestamp) not in (int, float) or not 0 <= timestamp < timestamp + 1 <= project_created.timestamp():
            raise PrivateFailure("schema")
    return {version["id"] for version in versions}


def private_report(phase, outcome, counts, category=None, started=None, operation=None):
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "phase": phase, "outcome": outcome, **counts,
    }
    if category:
        record["category"] = category
    if started is not None:
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
    if operation:
        record["operation"] = operation
    print(json.dumps(record, sort_keys=True), flush=True)


def owned_foundry_projects(calls, environment, subscription):
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", environment):
        raise PrivateFailure("ownership")
    group = f"rg-{environment}"
    exists = calls.cli(["group", "exists", "--name", group,
                        "--subscription", subscription])
    if exists is False:
        return []
    if exists is not True:
        raise PrivateFailure("schema")
    resource_group = calls.cli(["group", "show", "--name", group,
                                "--subscription", subscription])
    if (resource_group.get("tags") or {}).get("azd-env-name") != environment:
        raise PrivateFailure("ownership")
    accounts = resources(calls.arm_collection(
        f"/subscriptions/{subscription}/resourceGroups/{group}/providers/"
        "Microsoft.CognitiveServices/accounts"), "Microsoft.CognitiveServices/accounts")
    projects = []
    for account in accounts:
        name = account["name"]
        if (not re.fullmatch(re.escape(f"ai-{environment}-") + r"[a-z0-9]+", name)
                or (account.get("tags") or {}).get("azd-env-name") != environment):
            raise PrivateFailure("ownership")
        expected = (
            f"/subscriptions/{subscription}/resourceGroups/{group}/providers/"
            f"Microsoft.CognitiveServices/accounts/{name}"
        )
        if account["id"].casefold() != expected.casefold():
            raise PrivateFailure("ownership")
        records = resources(calls.arm_collection(expected + "/projects"),
                            "Microsoft.CognitiveServices/accounts/projects")
        for project in records:
            if project["id"].casefold() != (expected + "/projects/front-door-project").casefold():
                continue
            if (project.get("tags") or {}).get("azd-env-name") != environment:
                raise PrivateFailure("ownership")
            endpoint = f"https://{name}.services.ai.azure.com/api/projects/front-door-project"
            projects.append((endpoint, project))
    return projects


def cleanup_foundry(environments, subscription, deadline, status=None):
    started = time.monotonic()
    deleted = 0
    failure = None
    targets = sorted(environments)
    for index, environment in enumerate(targets):
        now = time.monotonic()
        calls = PrivateCalls(min(deadline, now + max(0, deadline - now) / (len(targets) - index)),
                             status)
        try:
            for endpoint, _ in owned_foundry_projects(calls, environment, subscription):
                names = calls.agents(endpoint)
                for agent in ("customer-care-agent", "supply-chain-agent"):
                    if agent not in names:
                        continue
                    deleted += 1
                    try:
                        calls.cli([
                            "rest", "--method", "DELETE", "--resource", "https://ai.azure.com/",
                            "--url", endpoint + f"/agents/{agent}?api-version=v1",
                        ])
                    except PrivateFailure as error:
                        failure = error.category
        except (PrivateFailure, AttributeError, KeyError, TypeError, ValueError) as error:
            failure = error.category if isinstance(error, PrivateFailure) else "schema"
    private_report("foundry", "incomplete" if failure else "success",
                   {"attempted_agents": deleted}, failure, started)
    return failure is None


def cleanup_demo(environment):
    status = CleanupStatus()
    calls = PrivateCalls(time.monotonic() + 30, status)
    try:
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", environment):
            raise PrivateFailure("ownership")
        values = private_json(command(
            ["azd", "env", "get-values", "-e", environment, "--output", "json"],
            status=status, timeout=calls.timeout(),
        ))
        if (values.get("AZURE_ENV_NAME") != environment
                or values.get("AZURE_RESOURCE_GROUP", f"rg-{environment}") != f"rg-{environment}"):
            raise PrivateFailure("ownership")
        subscription = values["AZURE_SUBSCRIPTION_ID"]

        def az(*args):
            return calls.cli([*args, "--subscription", subscription])

        exists = az("group", "exists", "--name", f"rg-{environment}")
        if exists is not False:
            if (exists is not True or
                    (az("group", "show", "--name", f"rg-{environment}").get("tags") or {}).get(
                        "azd-env-name") != environment):
                raise PrivateFailure("ownership")
        matches = [
            azd_deployment_matches_environment(environment, deployment)
            for deployment in az("deployment", "sub", "list")
        ]
        if exists and not any(matches):
            raise PrivateFailure("ownership")
    except Exception:
        raise PrivateFailure("demo-teardown-ownership-unverified") from None
    foundry_ok = cleanup_foundry({environment}, subscription, time.monotonic() + 20, status)
    try:
        command(["azd", "down", "-e", environment], status=status, timeout=3300)
    except Exception:
        raise PrivateFailure("demo-teardown-azure-failed") from None
    if not foundry_ok or status.failed:
        raise PrivateFailure("demo-teardown-foundry-incomplete")
    print("PASS demo teardown: Foundry deletion and Azure destruction", flush=True)


def directory_owner(token):
    try:
        payload = token.split(".")[1]
        claims = private_json(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if claims.get("tid") != os.environ["AZURE_TENANT_ID"] or (
                claims.get("appid") or claims.get("azp")) != os.environ["AZURE_CLIENT_ID"]:
            raise PrivateFailure("ownership")
        owner = claims["oid"]
        if not isinstance(owner, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", owner):
            raise PrivateFailure("schema")
        return owner
    except (IndexError, ValueError, KeyError, TypeError):
        raise PrivateFailure("authorization") from None


def directory_records(calls, token, kind, run, deleted=False):
    base = AGENT_TYPES[kind]
    path = (f"directory/deletedItems/microsoft.graph.{kind}" if deleted
            else f"{base}/microsoft.graph.{kind}")
    fields = "id,displayName" + (",deletedDateTime" if deleted else "")
    records = calls.collection(path + "?$select=" + fields, token)
    selected = []
    seen = set()
    prefix = f"ai-ci-{run}-"
    for record in records:
        if not isinstance(record, dict) or set(record) - {
                "@odata.type", "id", "displayName", "deletedDateTime"}:
            raise PrivateFailure("schema")
        key, name = record.get("id"), record.get("displayName")
        if not isinstance(key, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", key):
            raise PrivateFailure("schema")
        if not isinstance(name, str) or not name or key in seen:
            raise PrivateFailure("schema")
        seen.add(key)
        if record.get("@odata.type", f"#microsoft.graph.{kind}") != f"#microsoft.graph.{kind}":
            raise PrivateFailure("schema")
        if name.startswith(prefix):
            if not re.fullmatch(re.escape(prefix) + r"[a-z0-9-]+", name):
                raise PrivateFailure("schema")
            if deleted:
                try:
                    date = datetime.fromisoformat(record["deletedDateTime"].replace("Z", "+00:00"))
                    if date.tzinfo is None:
                        raise ValueError
                except (KeyError, AttributeError, TypeError, ValueError):
                    raise PrivateFailure("schema") from None
            selected.append(record)
    return selected


def verify_directory(run, deadline, token=None, status=None):
    started = time.monotonic()
    calls = PrivateCalls(min(deadline, started + 120), status)
    counts = {}
    operation = "token"
    try:
        token = token or calls.token("https://graph.microsoft.com/")
        owner = directory_owner(token)
        for _ in range(2):
            remaining = 0
            for kind, base in AGENT_TYPES.items():
                operation = "active"
                active = directory_records(calls, token, kind, run)
                owned = 0
                for item in active:
                    operation = "owners"
                    owners = calls.collection(
                        f"{base}/{item['id']}/microsoft.graph.{kind}/owners?$select=id", token)
                    if not owners or any(
                            not isinstance(o, dict) or set(o) - {"id", "@odata.type"}
                            or not isinstance(o.get("id"), str)
                            or not re.fullmatch(r"[a-fA-F0-9-]{36}", o["id"]) for o in owners):
                        raise PrivateFailure("schema")
                    owned += any(o["id"] == owner for o in owners)
                counts[kind + "_active"] = owned
                operation = "restorable"
                counts[kind + "_restorable"] = len(
                    directory_records(calls, token, kind, run, deleted=True))
                remaining += owned
            if remaining:
                raise PrivateFailure("remaining")
        calls.timeout()
        private_report("verification", "success", counts, started=started)
        return True
    except (PrivateFailure, AttributeError, KeyError, TypeError, ValueError) as error:
        category = error.category if isinstance(error, PrivateFailure) else "schema"
        private_report("verification", "failed", counts, category, started, operation)
        return False


class StepBudget:
    def __init__(self, seconds):
        self.started = time.monotonic()
        self.deadline = self.started + seconds
        self.report_start = self.deadline - seconds / 60
        self.recovery_end = self.report_start - seconds / 12
        self.discovery_end = self.started + seconds / 30

    def timeout(self, maximum, deadline, slots=1):
        remaining = min(deadline, self.report_start) - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Cleanup phase deadline reached.")
        return min(maximum, remaining / slots)

    def pause(self, targets):
        remaining = self.recovery_end - time.monotonic()
        if remaining > 0:
            time.sleep(min(15, remaining / (targets + 1)))


class CleanupStatus:
    def __init__(self):
        self.failed = False
        self.command_errors = []

    def attempt(self, stage, operation):
        try:
            return operation()
        except (RuntimeError, ValueError, KeyError, TypeError, AttributeError,
                OSError, subprocess.SubprocessError) as error:
            self.failed = True
            print(f"{stage} failed; continuing exact recovery: {error}", flush=True)
            return None


def command(args, *, status, timeout=180, env=None, input=None, decode=None):
    try:
        if args[:2] == ["azd", "down"]:
            result = subprocess.run(
                ["azd", "down", "--force", "--purge", *args[2:]],
                capture_output=True, text=True, timeout=timeout, check=False, env=env,
            )
        else:
            result = subprocess.run(
                args, capture_output=True, text=True, timeout=timeout, check=False, env=env, input=input,
            )
        if args[0] == "curl" and result.returncode == 28:
            raise subprocess.TimeoutExpired(args, timeout)
        if result.returncode:
            raise RuntimeError(
                f"{args[0]} failed: {result.stderr or result.stdout or f'exit {result.returncode}'}")
        return decode(result.stdout) if decode is not None else result.stdout
    except BaseException as error:
        status.failed = True
        status.command_errors.append((tuple(args), type(error).__name__))
        raise


def ensure_environment(environment, timeout, status):
    subscription = os.environ["AZURE_SUBSCRIPTION_ID"]
    location = os.environ["AZURE_LOCATION"]
    context = {**os.environ, "AZURE_ENV_NAME": environment}
    environments = json.loads(command(
        ["azd", "env", "list", "--output", "json"], status=status, env=context, timeout=timeout()))
    if not isinstance(environments, list) or not all(
        isinstance(item, dict) and isinstance(item.get("Name"), str) for item in environments
    ):
        raise ValueError("Unexpected local environment inventory response.")
    if any(item["Name"] == environment for item in environments):
        command(["azd", "env", "select", environment, "--no-prompt"],
                status=status, env=context, timeout=timeout())
    else:
        command([
            "azd", "env", "new", environment, "--subscription", subscription,
            "--location", location, "--no-prompt",
        ], status=status, env=context, timeout=timeout())
    command(["azd", "env", "set", "AZURE_RESOURCE_GROUP", f"rg-{environment}",
             "--environment", environment], status=status, env=context, timeout=timeout())


def azd_deployment_matches_environment(environment, deployment):
    name = deployment["name"]
    owner = (deployment.get("tags") or {}).get("azd-env-name")
    # azd 1.33.0 falls back to substring matching even when an environment tag differs.
    if owner == environment or environment in name:
        if owner != environment or not re.fullmatch(rf"{re.escape(environment)}(?:-[0-9]+)?", name):
            raise PrivateFailure("ownership")
        return True
    return False


def azd_down_is_exact(environment, az):
    exact = False
    for deployment in az("deployment", "sub", "list"):
        if deployment["properties"]["provisioningState"].lower() not in {"succeeded", "failed"}:
            continue
        try:
            exact = azd_deployment_matches_environment(environment, deployment) or exact
        except PrivateFailure:
            return False
    return exact


def deleted_accounts(environment, accounts, status):
    selected = {}
    complete = accounts is not None
    for account in accounts or []:
        owned = status.attempt("Read deleted-account ownership",
                               lambda: f"/resourcegroups/rg-{environment.lower()}/" in account["id"].lower())
        if owned:
            selected[account["id"]] = account
        elif owned is None:
            complete = False
    return list(selected.values()), complete


def verify_environment(environment, az, status, deadline):
    group = f"rg-{environment}"
    exists = status.attempt("Verify group existence",
                            lambda: az("group", "exists", "--name", group, deadline=deadline, slots=4))
    tagged = status.attempt("Verify tagged groups",
                            lambda: az("group", "list", "--tag", f"azd-env-name={environment}",
                                       deadline=deadline, slots=3))
    accounts = status.attempt("Verify deleted accounts",
                              lambda: az("cognitiveservices", "account", "list-deleted",
                                         deadline=deadline, slots=2))
    deleted, complete = deleted_accounts(environment, accounts, status)
    deployments = status.attempt("Verify provisioning stopped",
                                 lambda: az("deployment", "sub", "list", deadline=deadline))
    active = status.attempt("Read provisioning state", lambda: any(
        (item.get("tags") or {}).get("azd-env-name") == environment
        and item["properties"]["provisioningState"].lower() not in TERMINAL
        for item in deployments
    )) if deployments is not None else None
    return exists is False and tagged == [] and complete and not deleted and active is False


def cleanup_environment(environment, subscription, read_azure, budget, deadline, state, status):
    started = time.monotonic()
    share = deadline - started
    phase = started + share * 0.1
    group = f"rg-{environment}"

    def az(*args):
        return read_azure(*args, deadline=phase)

    def owned_group_exists():
        if not az("group", "exists", "--name", group):
            return False
        resource_group = az("group", "show", "--name", group)
        if (resource_group.get("tags") or {}).get("azd-env-name") != environment:
            raise RuntimeError("Resource group ownership does not match; refusing cleanup.")
        return True

    def stop_provisioning():
        pending = {}
        deployments = status.attempt("Discover active deployments",
                                     lambda: az("deployment", "sub", "list"))
        for deployment in deployments or []:
            if (deployment.get("tags") or {}).get("azd-env-name") == environment:
                if deployment["properties"]["provisioningState"].lower() not in TERMINAL:
                    pending[("sub", deployment["name"])] = []
        if status.attempt("Check active deployment group", owned_group_exists):
            deployments = status.attempt("Discover active group deployments",
                                         lambda: az("deployment", "group", "list",
                                                    "--resource-group", group))
            for deployment in deployments or []:
                if deployment["properties"]["provisioningState"].lower() not in TERMINAL:
                    pending[("group", deployment["name"])] = ["--resource-group", group]
        for index, ((scope, name), options) in enumerate(pending.items()):
            status.attempt("Cancel owned deployment", lambda: command([
                "az", "deployment", scope, "cancel", *options, "--name", name,
                "--subscription", subscription, "--only-show-errors",
            ], status=status, timeout=budget.timeout(180, phase, len(pending) - index)))

    status.attempt("Stop provisioning", stop_provisioning)
    phase = started + share * 0.7
    if not state["azd_attempted"] and status.attempt("Check azd group ownership", owned_group_exists):
        if status.attempt("Discover exact azd targets", lambda: azd_down_is_exact(environment, az)):
            state["azd_attempted"] = True

            def azd_down():
                ensure_environment(environment, lambda: budget.timeout(180, phase), status)
                command([
                    "azd", "down", "--environment", environment, "--no-prompt",
                ], status=status, timeout=budget.timeout(share, phase),
                    env={**os.environ, "AZURE_ENV_NAME": environment})

            status.attempt("azd down", azd_down)
        else:
            print("Refusing non-exact azd discovery; using ownership-checked group cleanup.", flush=True)

    phase = started + share * 0.8
    if (
        not state["delete_requested"] and state["deletions"] < 3
        and status.attempt("Verify deletion ownership", owned_group_exists)
    ):
        def delete_group():
            timeout = budget.timeout(300, phase)
            state["deletions"] += 1
            result = command([
                "az", "group", "delete", "--name", group, "--yes", "--no-wait",
                "--subscription", subscription, "--only-show-errors",
            ], status=status, timeout=timeout)
            state["delete_requested"] = True
            return result

        status.attempt("Delete owned group", delete_group)

    phase = started + share * 0.9
    accounts = status.attempt("Discover owned deleted accounts",
                              lambda: az("cognitiveservices", "account", "list-deleted"))
    deleted, _ = deleted_accounts(environment, accounts, status)
    for index, account in enumerate(deleted):
        status.attempt("Purge owned account", lambda: command([
            "az", "cognitiveservices", "account", "purge",
            "--resource-group", group, "--name", account["name"],
            "--location", account["location"], "--subscription", subscription, "--only-show-errors",
        ], status=status, timeout=budget.timeout(180, phase, len(deleted) - index)))

    empty = verify_environment(environment, read_azure, status, deadline)
    state["absent"] = state["absent"] + 1 if empty else 0


def main(argv=None, *, budget_seconds=3600):
    budget = StepBudget(budget_seconds)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-deploy", action="store_true",
                        help="Remove this run's leftovers before reusing its stable environment.")
    parser.add_argument("--demo-environment",
                        help="Delete the selected demo's Foundry agents, then destroy its Azure resources.")
    args = parser.parse_args(argv)
    if args.demo_environment is not None:
        if args.before_deploy:
            raise PrivateFailure("demo-teardown-invalid-options")
        cleanup_demo(args.demo_environment)
        return
    run = os.environ["GITHUB_RUN_ID"]
    if not re.fullmatch(r"[0-9]+", run):
        raise RuntimeError("Invalid GitHub run identity; refusing cleanup.")
    environment = f"ci-{run}-run"
    if os.environ["AZURE_ENV_NAME"] != environment:
        raise RuntimeError("Environment does not belong to this run; refusing cleanup.")
    subscription = os.environ["AZURE_SUBSCRIPTION_ID"]
    owned = re.compile(rf"ci-{run}-run(?:-[0-9]+)?")

    def az(*args, deadline=None, slots=1):
        value = json.loads(command([
            "az", *args, "--subscription", subscription, "--output", "json", "--only-show-errors",
        ], status=status, timeout=budget.timeout(
            180, deadline if deadline is not None else budget.recovery_end, slots)))
        expected = bool if args[:2] == ("group", "exists") else (
            dict if args[:2] == ("group", "show") else list)
        if type(value) is not expected:
            raise ValueError("Unexpected Azure inventory response.")
        return value

    status = CleanupStatus()
    environments = {environment}

    def add_tagged_environment(resource):
        name = (resource.get("tags") or {}).get("azd-env-name", "")
        if owned.fullmatch(name):
            environments.add(name)

    def add_deleted_environment(account):
        match = re.search(r"/resourcegroups/rg-([^/]+)/", account["id"], re.IGNORECASE)
        if match and owned.fullmatch(match[1]) and account["name"].startswith(f"ai-{match[1]}-"):
            environments.add(match[1])

    discovery_slots = 6
    for _ in range(2):
        for inventory_args in (("group", "list"), ("deployment", "sub", "list")):
            resources = status.attempt("Discover owned environments", lambda: az(
                *inventory_args, deadline=budget.discovery_end, slots=discovery_slots))
            discovery_slots -= 1
            for resource in resources or []:
                status.attempt("Read environment ownership", lambda: add_tagged_environment(resource))
        accounts = status.attempt("Discover deleted environments",
                                  lambda: az("cognitiveservices", "account", "list-deleted",
                                             deadline=budget.discovery_end, slots=discovery_slots))
        discovery_slots -= 1
        for account in accounts or []:
            status.attempt("Read deleted environment ownership", lambda: add_deleted_environment(account))

    preparation_started = time.monotonic()
    preparation_deadline = min(budget.recovery_end, preparation_started + 20)
    token_deadline = preparation_started + max(
        0, preparation_deadline - preparation_started) / (len(environments) + 1)
    token = None
    try:
        # Acquire this audience while the runner's federated assertion is fresh.
        token = PrivateCalls(token_deadline, status).token("https://graph.microsoft.com/")
    except PrivateFailure:
        status.failed = True
    if not cleanup_foundry(environments, subscription, preparation_deadline, status=status):
        status.failed = True

    states = {
        name: {"absent": 0, "azd_attempted": False, "deletions": 0, "delete_requested": False}
        for name in sorted(environments)
    }
    try:
        while time.monotonic() < budget.recovery_end - 1:
            pending = [name for name, state in states.items() if state["absent"] < 2]
            if not pending:
                break
            for index, name in enumerate(pending):
                remaining = budget.recovery_end - time.monotonic()
                deadline = time.monotonic() + remaining / (len(pending) - index)
                print(f"Recovery pass for owned environment: {name}", flush=True)
                status.attempt("Recover owned environment", lambda: cleanup_environment(
                    name, subscription, az, budget, deadline, states[name], status))
            if any(state["absent"] < 2 for state in states.values()):
                budget.pause(len(pending))
    finally:
        print("Final absence verification.", flush=True)
        azure_verification_end = budget.report_start - min(120, budget_seconds / 30)
        for check in range(2):
            for index, (name, state) in enumerate(states.items()):
                slots = (2 - check) * len(states) - index
                remaining = azure_verification_end - time.monotonic()
                deadline = time.monotonic() + max(0, remaining) / slots
                empty = verify_environment(name, az, status, deadline)
                state["absent"] = state["absent"] + 1 if empty else 0
        if not verify_directory(run, budget.report_start, token=token, status=status):
            status.failed = True
    if status.failed or any(state["absent"] < 2 for state in states.values()):
        raise RuntimeError("Cleanup failed or owned resources remain; inspect this job before another deployment.")
    if args.before_deploy:
        status.attempt("Initialize deployment context", lambda: ensure_environment(
            environment, lambda: budget.timeout(10, budget.report_start), status))
        if status.failed:
            raise RuntimeError("Deployment context initialization failed; refusing deployment.")
        print("Previous attempts are clean; the stable environment is ready for deployment.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, RuntimeError, OSError, PrivateFailure) as error:
        print(f"Cleanup failed: {error}", file=sys.stderr, flush=True)
        sys.exit(1)
