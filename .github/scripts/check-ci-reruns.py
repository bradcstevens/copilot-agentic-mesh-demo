#!/usr/bin/env python3.12
"""Exercise CI retry cleanup with synthetic Azure CLI boundaries, never Azure."""

from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
import base64
import ctypes
import importlib.util
import ast
import io
import json
import os
from pathlib import Path
from random import Random
import re
import socket
import subprocess
import sys
import types
from textwrap import indent
from unittest.mock import patch
from uuid import UUID


# Cached native aliases must be denied too, not only patched module attributes.
CACHED_SYSTEM = os.system
CACHED_POPEN = subprocess.Popen
from ci_test_io import SANDBOX


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/deploy-destroy.yml").read_text()
SPEC = importlib.util.spec_from_file_location("ci_cleanup", ROOT / "scripts/ci-cleanup.py")
CLEANUP = importlib.util.module_from_spec(SPEC)
with SANDBOX.no_io():
    SPEC.loader.exec_module(CLEANUP)
    AZURE_SPEC = importlib.util.spec_from_file_location("azure_quiet", ROOT / "scripts/ci-azure-command.py")
    AZURE_QUIET = importlib.util.module_from_spec(AZURE_SPEC)
    AZURE_SPEC.loader.exec_module(AZURE_QUIET)


class RunnerExpired(BaseException):
    pass


class Clock:
    def __init__(self, limit=3600):
        self.now = 0.0
        self.limit = limit
        self.final_started = None
        self.recovery = []
        self.started = None

    def monotonic(self):
        if self.started is None:
            self.started = self.now
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.now += seconds
        if self.now >= self.limit:
            raise RunnerExpired("The runner deadline killed cleanup.")


class RunTrace:
    """Observe the cleanup CLI seam without reading its scheduler state."""

    verification_reads = (
        ("az", "group", "exists"), ("az", "group", "list"),
        ("az", "cognitiveservices", "account", "list-deleted"),
        ("az", "deployment", "sub", "list"),
    )

    def __init__(self, azure, clock, seconds):
        self.azure, self.clock = azure, clock
        self.recovery_end, self.report_start = seconds * 0.9, seconds * 59 / 60
        self.discovery_end = seconds / 30
        self.slack = 1e-6 + 2 * getattr(clock, "tick", 0)
        self.calls = []
        self.discovered = {"ci-123-run"}
        self.attempted = set()
        self.round_seen = set()
        self.required = None
        self.empty_reads = {}
        self.candidate = []
        self.target = None
        self.visit_end = None
        self.mutations = set()
        self.final_visits = []
        self.final_reads = []
        self.final_end = None
        self.failed = False
        self.broken = False
        self.rejected = False
        self.agents = False
        self.preparation_end = None
        self.prepared = False
        self.preparation_targets = set()
        self.preparation_target = None
        self.preparation_visit_end = None
        self.directory_end = None
        self.graph_round = 0
        self.graph_targets = set()
        self.graph_calls = set()
        self.protected_groups = deepcopy({
            name: group for name, group in azure.groups.items()
            if not self.owns((group.get("tags") or {}).get("azd-env-name", ""))
        })
        self.protected_accounts = deepcopy([
            account for account in azure.deleted if not self.account_owner(account)
        ])

    @staticmethod
    def owns(name):
        prefix = "ci-123-run"
        return isinstance(name, str) and (
            name == prefix or (name.startswith(prefix + "-") and name[len(prefix) + 1:].isdigit()))

    def account_owner(self, account):
        parts = account.get("id", "").lower().split("/")
        if "resourcegroups" not in parts or parts.index("resourcegroups") + 1 >= len(parts):
            return None
        environment = parts[parts.index("resourcegroups") + 1].removeprefix("rg-")
        return environment if self.owns(environment) and account.get("name", "").startswith(
            f"ai-{environment}-") else None

    def event(self, text):
        if text.startswith("{") and json.loads(text).get("phase") == "foundry":
            self.prepared = True
        if text.startswith("Recovery pass for owned environment: "):
            target = text.rsplit(": ", 1)[1]
            assert self.owns(target) and target in self.discovered, \
                "A recovery visit must be exactly owned and independently discovered."
            if target in self.attempted:
                assert self.discovered <= self.attempted, \
                    "Every discovered target needs an actual call before any target retries."
            if self.required is None or target in self.round_seen:
                if self.required is not None:
                    assert self.required <= self.round_seen, \
                        "Every still-pending target needs a call in each round before any retry."
                self.required = {name for name in self.discovered if self.empty_reads.get(name, 0) < 2}
                self.round_seen.clear()
            self.target = target
            slots = len(self.required - self.round_seen)
            self.visit_end = self.clock.now + (self.recovery_end - self.clock.now) / max(1, slots)
            self.mutations.clear()
            self.candidate = []

    def observe_verification(self, call, result):
        if call["phase"] not in ("recovery", "verification"):
            return
        args = call["operation"]
        if args[:3] == self.verification_reads[0]:
            self.candidate = []
        index = len(self.candidate)
        if args[:len(self.verification_reads[index])] != self.verification_reads[index]:
            self.candidate = []
            return
        self.candidate.append(result)
        if len(self.candidate) != 4:
            return
        target = call["target"]
        try:
            exists, tagged, accounts, deployments = [json.loads(value) for value in self.candidate]
            empty = exists is False and tagged == [] and isinstance(accounts, list) and all(
                isinstance(account["id"], str) and f"/resourcegroups/rg-{target}/" not in account["id"].lower()
                for account in accounts
            ) and isinstance(deployments, list) and not any(
                (item.get("tags") or {}).get("azd-env-name") == target
                and item["properties"]["provisioningState"].lower() not in {
                    "succeeded", "failed", "canceled", "cancelled",
                } for item in deployments
            )
        except (ValueError, TypeError, KeyError, AttributeError):
            empty = False
        self.empty_reads[target] = self.empty_reads.get(target, 0) + 1 if empty else 0
        self.candidate = []

    def record(self, operation, args, kwargs):
        now = self.clock.now
        if not self.calls:
            self.recovery_end += self.clock.started
            self.report_start += self.clock.started
            self.discovery_end += self.clock.started
        final = self.clock.final_started is not None
        prepare = final and args[:2] == ["azd", "env"]
        phase = "prepare" if prepare else "verification" if final else "recovery" if self.target else "discovery"
        token = args[:3] == ["az", "account", "get-access-token"]
        if self.agents and (token or args[0] == "curl" or (
                self.preparation_end is not None and not self.prepared)):
            if final:
                phase = "directory"
                if self.directory_end is None:
                    self.directory_end = min(self.report_start, now + 120)
                limit = min(now + 20, self.directory_end)
                if args[0] == "curl":
                    url = args[args.index("--url") + 1]
                    parsed = CLEANUP.urllib.parse.urlsplit(url)
                    required = {
                        "/v1.0/servicePrincipals/microsoft.graph.agentIdentity",
                        "/v1.0/applications/microsoft.graph.agentIdentityBlueprint",
                        "/v1.0/directory/deletedItems/microsoft.graph.agentIdentity",
                        "/v1.0/directory/deletedItems/microsoft.graph.agentIdentityBlueprint",
                    }
                    if parsed.path in required and "$skiptoken" not in parsed.query:
                        if parsed.path in self.graph_targets:
                            assert required <= self.graph_targets, \
                                "All active and restorable targets need a read before any repeated round."
                            self.graph_round += 1
                            self.graph_targets.clear()
                        self.graph_targets.add(parsed.path)
                    assert (self.graph_round, url) not in self.graph_calls, \
                        "A Graph target cannot retry before the other targets are attempted."
                    self.graph_calls.add((self.graph_round, url))
                    assert 0 < float(args[args.index("--max-time") + 1]) <= limit - now + self.slack
                    assert self.azure.token not in " ".join(args)
                    assert f"Bearer {self.azure.token}" in kwargs["input"]
            else:
                phase = "agent-preparation"
                if self.preparation_end is None:
                    self.preparation_end = min(self.recovery_end, now + 20)
                if token:
                    limit = now + (self.preparation_end - now) / (len(self.discovered) + 1)
                else:
                    if args[:3] == ["az", "group", "exists"]:
                        target = args[args.index("--name") + 1].removeprefix("rg-")
                        if target != self.preparation_target:
                            assert target in self.discovered and target not in self.preparation_targets, \
                                "Foundry must attempt every exact environment before any retry."
                            slots = len(self.discovered - self.preparation_targets)
                            self.preparation_targets.add(target)
                            self.preparation_target = target
                            self.preparation_visit_end = now + (self.preparation_end - now) / slots
                    limit = min(now + 20, self.preparation_visit_end)
        elif phase == "discovery":
            limit = now + (self.discovery_end - now) / (6 - len(self.calls))
        elif phase == "recovery":
            limit = self.visit_end
        elif phase == "prepare":
            limit = self.report_start
        else:
            if args[:3] == ["az", "group", "exists"]:
                target = args[args.index("--name") + 1].removeprefix("rg-")
                assert target in self.discovered, "Final verification must name an owned discovered target."
                slots = 2 * len(self.discovered) - len(self.final_visits)
                assert slots > 0, "Final verification must have exactly two visits per target."
                self.final_end = now + (self.report_start - now) / slots
                self.final_visits.append(target)
                self.final_reads.append([])
            expected = self.verification_reads
            reads = self.final_reads[-1]
            assert len(reads) < 4 and tuple(args[:len(expected[len(reads)])]) == expected[len(reads)], \
                "Each final visit must execute all four independent verification reads."
            reads.append(tuple(args))
            limit = self.final_end
        timeout = kwargs.get("timeout")
        call = {"operation": tuple(args), "time": now, "timeout": timeout,
                "deadline": limit, "phase": phase,
                "target": self.final_visits[-1] if phase == "verification" else self.target, "error": False}
        self.calls.append(call)
        result = None
        observed = None
        try:
            assert timeout is not None and 0 < timeout <= limit - now + self.slack, \
                f"{phase} timeout exceeds its remaining allocation: {args[:4]}, {timeout}, {limit - now}."
            if phase == "recovery":
                self.attempted.add(self.target)
                self.round_seen.add(self.target)
                if args[:2] == ["azd", "down"] or args[:3] == ["az", "group", "delete"] or (
                    args[1] == "deployment" and "cancel" in args
                ) or args[:4] == ["az", "cognitiveservices", "account", "purge"]:
                    key = tuple(args)
                    assert key not in self.mutations, "A target must not retry within an environment visit."
                    self.mutations.add(key)
            result = operation(args, **kwargs)
            observed = result.stdout if isinstance(result, subprocess.CompletedProcess) else result
            if isinstance(result, subprocess.CompletedProcess) and result.returncode:
                call["error"] = self.failed = True
            if args[0] == "curl" and not call["error"]:
                code = observed.rpartition("\n")[2]
                if not code.isdigit() or not 200 <= int(code) < 300:
                    call["error"] = self.failed = True
            if phase == "discovery" and not call["error"]:
                try:
                    resources = json.loads(observed)
                except (TypeError, ValueError):
                    resources = []
                for resource in resources if isinstance(resources, list) else []:
                    if not isinstance(resource, dict):
                        continue
                    owner = (resource.get("tags") or {}).get("azd-env-name", "")
                    if self.owns(owner):
                        self.discovered.add(owner)
                    owner = self.account_owner(resource)
                    if owner:
                        self.discovered.add(owner)
            return result
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
            call["error"] = self.failed = True
            raise
        except BaseException:
            self.broken = True
            raise
        finally:
            call["end"] = self.clock.now
            self.observe_verification(call, observed)

    def verify(self, red):
        if self.broken:
            return
        if not self.calls:
            assert self.rejected and red, "Only a rejected run identity may exit before any recorded calls."
            return
        for call in self.calls:
            assert 0 < call["timeout"] <= call["deadline"] - call["time"] + self.slack
            assert call["end"] <= call["time"] + call["timeout"] + 1e-6, \
                "The fake runner must respect the command timeout."
        assert self.discovered <= self.attempted, "Every discovered owned target needs an actual recovery call."
        assert self.clock.final_started is not None and self.clock.final_started <= self.recovery_end + self.slack
        assert self.clock.now <= self.report_start + self.slack, "Verification must preserve the report reserve."
        assert all(self.final_visits.count(target) == 2 for target in self.discovered), \
            "Final verification must reach every owned target twice."
        assert all(len(reads) == 4 for reads in self.final_reads), \
            "Final verification must execute four independent reads per visit."
        remains = any(
            self.owns((group.get("tags") or {}).get("azd-env-name", ""))
            or name == "rg-ci-123-run" for name, group in self.azure.groups.items()
        ) or any(self.account_owner(account) for account in self.azure.deleted) or any(
            self.owns((item.get("tags") or {}).get("azd-env-name", ""))
            and item["properties"]["provisioningState"].lower() not in {
                "succeeded", "failed", "canceled", "cancelled",
            } for item in self.azure.deployments
        )
        if self.agents:
            assert self.discovered <= self.preparation_targets, \
                "Every discovered environment needs a Foundry attempt despite another target's failure."
            assert self.directory_end is not None, "Independent directory verification must be attempted."
            remains |= any(item["displayName"].startswith("ai-ci-123-")
                           for item in self.azure.identities + self.azure.blueprints)
        assert red == bool(remains or self.failed or self.azure.injected_failures), \
            "Red must mean owned work remains or a destroy-path error occurred, even if recovered."
        assert {name: group for name, group in self.azure.groups.items()
                if name in self.protected_groups} == self.protected_groups
        assert [account for account in self.azure.deleted
                if account in self.protected_accounts] == self.protected_accounts


def agent_page(names, more=False):
    page = {"object": "list", "data": [
        {"object": "agent", "id": name, "name": name, "versions": {}} for name in names
    ], "has_more": more}
    if names:
        page.update(first_id=names[0], last_id=names[-1])
    return page


class Azure:
    def __init__(self):
        names = ["ci-123-run", "ci-123-run-1", "ci-123-run-2", "ci-1234-run",
                 "ci-1230-run", "ci-123-run-other", "demo"]
        self.groups = {
            f"rg-{name}": {"name": f"rg-{name}", "tags": {"azd-env-name": name}}
            for name in names
        }
        self.groups["rg-ci-123-run-8"] = {"name": "rg-ci-123-run-8", "tags": {}}
        self.deployments = [
            {"name": name, "tags": {"azd-env-name": name},
             "properties": {"provisioningState": "Running" if name == "ci-123-run-1" else "Succeeded"}}
            for name in names
        ]
        self.deleted = [self.account("ci-123-run-4"), self.account("ci-1234-run")]
        self.contexts = set()
        self.downs = []
        self.deleted_groups = []
        self.selected = None
        self.events = []
        self.injected_failures = []
        self.group_deployments = {}
        self.identities = []
        self.blueprints = []
        self.foundry_error = False
        self.agents_created = True
        self.project_created = True
        self.agent_names = ["customer-care-agent", "supply-chain-agent"]
        self.agent_pages = False
        self.agent_read_error = False
        self.agent_schema_error = False
        self.silent_identity = False
        self.slow_pages = False
        self.slow_foundry = False
        self.graph_error = False
        self.token_error = False
        self.page = 0
        self.owner = str(UUID(int=1))
        claims = {"tid": "synthetic-tenant", "appid": "synthetic-client", "oid": self.owner}
        encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        self.token = "header." + encoded + ".signature"

    def account(self, environment):
        group = f"rg-{environment}"
        name = f"ai-{environment}-synthetic"
        return {
            "id": f"/subscriptions/synthetic/resourceGroups/{group}/providers/"
                  f"Microsoft.CognitiveServices/accounts/{name}",
            "name": name, "location": "synthetic", "type": "Microsoft.CognitiveServices/accounts",
            "tags": {"azd-env-name": environment},
        }

    def command(self, args, **kwargs):
        def value(flag):
            return args[args.index(flag) + 1]

        if args[:3] == ["az", "account", "get-access-token"]:
            self.events.append("foundry")
            if self.token_error:
                self.token_error = False
                self.injected_failures.append("token acknowledgement")
                return subprocess.CompletedProcess(args, 17, "", "Synthetic token failure.")
            return json.dumps(self.token)
        if args[:4] == ["az", "cognitiveservices", "account", "list"]:
            return json.dumps([self.account(value("--resource-group").removeprefix("rg-"))])
        if args[:2] == ["az", "rest"]:
            target = CLEANUP.urllib.parse.urlsplit(value("--url"))
            prefix = target.hostname.split(".")[0]
            if value("--method") == "GET":
                assert "--query" not in args, "Discovery must validate raw listings, not lossy projections."
                if target.hostname == "management.azure.com":
                    if target.path.endswith("/accounts"):
                        environment = target.path.split("/resourceGroups/")[1].split("/")[0].removeprefix("rg-")
                        return json.dumps({"value": [self.account(environment)]})
                    assert target.path.endswith("/projects")
                    account_id = target.path.removesuffix("/projects")
                    return json.dumps({"value": [{
                        "id": account_id + "/projects/front-door-project",
                        "name": "front-door-project", "type": "Microsoft.CognitiveServices/accounts/projects",
                        "tags": {"azd-env-name": account_id.split("/resourceGroups/")[1].split("/")[0][3:]},
                    }] if self.project_created else []})
                assert target.path == "/api/projects/front-door-project/agents"
                if self.agent_read_error:
                    return subprocess.CompletedProcess(args, 1, "", "Synthetic agent discovery failure.")
                query = CLEANUP.urllib.parse.parse_qs(target.query)
                later = "after" in query
                names = ((self.agent_names[1:] if later else self.agent_names[:1])
                         if self.agent_pages else self.agent_names if self.agents_created else [])
                page = agent_page(names, self.agent_pages and not later)
                if self.agent_schema_error:
                    page["has_more"] = "private-response"
                return json.dumps(page)
            assert value("--method") == "DELETE"
            if not self.agents_created:
                return subprocess.CompletedProcess(args, 1, "", "HTTP 404: agent was never created.")
            assert target.path.rsplit("/", 1)[-1] in self.agent_names, \
                "Only actually discovered agents may be deleted."
            if target.path.endswith("/customer-care-agent"):
                if not self.silent_identity:
                    self.identities = [item for item in self.identities if item["displayName"] != prefix]
                self.blueprints = [item for item in self.blueprints if item["displayName"] != prefix]
            if self.foundry_error:
                self.foundry_error = False
                self.injected_failures.append("Foundry deletion acknowledgement")
                return subprocess.CompletedProcess(args, 17, "", "Synthetic Foundry failure.")
            return "{}"
        if args[0] == "curl":
            self.events.append("directory")
            if self.graph_error:
                return '{"error": "private-response"}\n403'
            path = CLEANUP.urllib.parse.urlsplit(value("--url")).path.removeprefix("/v1.0/")
            if "/owners" in path:
                result = {"value": [{"id": self.owner}]}
            elif path.startswith("directory/deletedItems/"):
                result = {"value": []}
            elif path == "servicePrincipals/microsoft.graph.agentIdentity":
                result = {"value": deepcopy(self.identities)}
                if self.slow_pages:
                    delay = 17
                    self.clock.sleep(min(delay, kwargs["timeout"]))
                    if delay >= kwargs["timeout"]:
                        raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                    self.page += 1
                    result["@odata.nextLink"] = CLEANUP.GRAPH + path + f"?$skiptoken={self.page}"
            elif path == "applications/microsoft.graph.agentIdentityBlueprint":
                result = {"value": deepcopy(self.blueprints)}
            else:
                raise AssertionError("Unexpected recorded Graph operation.")
            return json.dumps(result) + "\n200"
        if args[:3] == ["azd", "env", "list"]:
            return json.dumps([{"Name": name} for name in sorted(self.contexts)])
        if args[:3] == ["azd", "env", "select"]:
            assert kwargs["env"]["AZURE_ENV_NAME"] == args[3]
            if args[3] not in self.contexts:
                raise RuntimeError("Synthetic environment is not initialized.")
            self.selected = args[3]
            return ""
        if args[:3] == ["azd", "env", "new"]:
            assert kwargs["env"]["AZURE_ENV_NAME"] == args[3]
            self.contexts.add(args[3])
            self.selected = args[3]
            return ""
        if args[:3] == ["azd", "env", "set"]:
            assert value("--environment") in self.contexts
            assert kwargs["env"]["AZURE_ENV_NAME"] == value("--environment")
            return ""
        if args[:3] == ["az", "group", "exists"]:
            if self.slow_foundry and self.trace.calls[-1]["phase"] == "agent-preparation":
                self.slow_foundry = False
                self.clock.sleep(kwargs["timeout"])
                raise subprocess.TimeoutExpired(args, kwargs["timeout"])
            return json.dumps(value("--name") in self.groups)
        if args[:3] == ["az", "group", "show"]:
            return json.dumps(self.groups[value("--name")])
        if args[:3] == ["az", "resource", "list"]:
            account = self.account(value("--resource-group").removeprefix("rg-"))
            return json.dumps([{"id": account["id"] + "/projects/front-door-project"}]
                              if self.project_created else [])
        if args[:3] == ["az", "group", "delete"]:
            group = value("--name")
            self.deleted_groups.append(group)
            self.groups.pop(group)
            self.group_deployments.pop(group, None)
            self.deleted.append(self.account(group.removeprefix("rg-")))
            return ""
        if args[:3] == ["az", "group", "list"]:
            groups = list(self.groups.values())
            if "--tag" in args:
                environment = value("--tag").split("=", 1)[1]
                groups = [group for group in groups
                          if group["tags"].get("azd-env-name") == environment]
            return json.dumps(groups)
        if args[:4] == ["az", "deployment", "sub", "list"]:
            return json.dumps(self.deployments)
        if args[:4] == ["az", "deployment", "group", "list"]:
            return json.dumps(self.group_deployments.get(value("--resource-group"), []))
        if args[:4] == ["az", "deployment", "group", "cancel"]:
            for deployment in self.group_deployments[value("--resource-group")]:
                if deployment["name"] == value("--name"):
                    deployment["properties"]["provisioningState"] = "Canceled"
            return ""
        if args[:4] == ["az", "deployment", "sub", "cancel"]:
            for deployment in self.deployments:
                if deployment["name"] == value("--name"):
                    deployment["properties"]["provisioningState"] = "Canceled"
            return ""
        if args[:4] == ["az", "cognitiveservices", "account", "list-deleted"]:
            return json.dumps(self.deleted)
        if args[:4] == ["az", "cognitiveservices", "account", "purge"]:
            self.deleted = [account for account in self.deleted if account["name"] != value("--name")]
            return ""
        raise AssertionError(f"Unexpected synthetic command: {args}")

    def down(self, args, **kwargs):
        assert args[:2] == ["azd", "down"]
        self.events.append("down")
        environment = args[args.index("--environment") + 1]
        assert re.fullmatch(r"ci-123-run(?:-[0-9]+)?", environment), environment
        self.downs.append(environment)
        # Replay azd 1.33.0 CompletedDeployments: exact completed tag, then substring fallback.
        completed = [deployment for deployment in self.deployments
                     if deployment["properties"]["provisioningState"] in ("Succeeded", "Failed")]
        exact = [deployment for deployment in completed
                 if deployment["tags"].get("azd-env-name") == environment]
        candidates = exact or [deployment for deployment in completed
                               if environment in deployment["name"]]
        assert candidates, "azd down must not run without an exactly owned completed deployment."
        target = candidates[0]["tags"].get("azd-env-name", candidates[0]["name"])
        self.deleted_groups.append(f"rg-{target}")
        self.groups.pop(f"rg-{target}", None)
        self.group_deployments.pop(f"rg-{target}", None)
        self.deleted.append(self.account(target))
        return subprocess.CompletedProcess(args, 0)

    @SANDBOX.no_io()
    def invoke(self, before_deploy=False, environment_override=None, clock=None, budget_seconds=3600,
               foundry_success=True, directory_success=True, real_agents=False):
        clock = clock or Clock()
        self.clock = clock
        self.injected_failures = []
        trace = RunTrace(self, clock, budget_seconds)
        self.trace = trace
        trace.agents = real_agents
        statuses = []
        original_status = CLEANUP.CleanupStatus

        class RecordedStatus(original_status):
            def __init__(self):
                super().__init__()
                statuses.append(self)
        environment = AZURE_QUIET.run_environment("123")
        if environment_override is not None:
            environment = environment_override
        trace.rejected = environment != "ci-123-run"
        values = {
            "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "3",
            "AZURE_ENV_NAME": environment, "AZURE_SUBSCRIPTION_ID": "synthetic",
            "AZURE_LOCATION": "synthetic",
            "AZURE_TENANT_ID": "synthetic-tenant", "AZURE_CLIENT_ID": "synthetic-client",
        }
        def foundry(*args, **kwargs):
            trace.failed |= not foundry_success
            self.events.append("foundry")
            return foundry_success

        def directory(*args, **kwargs):
            assert kwargs["token"] == "synthetic"
            trace.failed |= not directory_success
            self.events.append("directory")
            return directory_success

        class Output(io.StringIO):
            def write(self, text):
                if text == "Final absence verification.":
                    clock.final_started = clock.now
                if text.startswith("Recovery pass for owned environment: "):
                    clock.recovery.append(text.rsplit(": ", 1)[1])
                trace.event(text)
                return super().write(text)

        output = Output()
        red = False

        def fake_run(args, **kwargs):
            if args[:2] == ["azd", "down"]:
                return self.down(args, **kwargs)
            value = self.command(args, **kwargs)
            return value if isinstance(value, subprocess.CompletedProcess) else subprocess.CompletedProcess(
                args, 0, value, "")

        try:
            with patch.dict(os.environ, values), patch.object(CLEANUP.subprocess, "run",
                                 lambda args, **kwargs: trace.record(fake_run, args, kwargs)), \
                    (nullcontext() if real_agents else
                     patch.object(CLEANUP.PrivateCalls, "token", return_value="synthetic")), \
                    (nullcontext() if real_agents else
                     patch.object(CLEANUP, "cleanup_foundry", side_effect=foundry)), \
                    (nullcontext() if real_agents else
                     patch.object(CLEANUP, "verify_directory", side_effect=directory)), \
                    (patch.object(CLEANUP, "CleanupStatus", RecordedStatus) if real_agents
                     else nullcontext()), \
                    patch.object(CLEANUP.time, "sleep", clock.sleep), \
                    patch.object(CLEANUP.time, "monotonic", clock.monotonic), redirect_stdout(output):
                CLEANUP.main(["--before-deploy"] if before_deploy else [], budget_seconds=budget_seconds)
        except RuntimeError:
            red = True
            raise
        finally:
            self.output = output.getvalue()
            trace.verify(red)
            if not trace.rejected and not trace.broken:
                assert self.events[0] == "foundry" and self.events[-1] == "directory"
                if real_agents:
                    assert len(statuses) == 1, "Every external operation must share the final error record."
                    assert len(statuses[0].command_errors) == sum(c["error"] for c in trace.calls), \
                        "Every failed external call must reach the shared error record."

    def verify(self, unrelated_groups, unrelated_deleted):
        assert self.groups == unrelated_groups, "Retry leaked owned groups or changed unrelated groups."
        assert self.deleted == unrelated_deleted, "Retry leaked owned deleted accounts or purged others."


def check_failure_recovery():
    cases = (
        ("group discovery", ("az", "group", "list"), 1),
        ("deployment discovery", ("az", "deployment", "sub", "list"), 1),
        ("deleted discovery", ("az", "cognitiveservices", "account", "list-deleted"), 1),
        ("active deployment discovery", ("az", "deployment", "sub", "list"), 3),
        ("active group discovery", ("az", "deployment", "group", "list"), 1),
        ("initial ownership", ("az", "group", "show"), 1),
        ("azd ownership", ("az", "group", "show"), 2),
        ("guard discovery", ("az", "deployment", "sub", "list"), 4),
        ("guard validation", ("az", "deployment", "sub", "list"), 4),
        ("azd context", ("azd", "env", "new"), 1),
        ("azd settings", ("azd", "env", "set"), 1),
        ("azd down", ("azd", "down"), 1),
        ("fallback ownership", ("az", "group", "show"), 3),
        ("fallback deletion", ("az", "group", "delete"), 1),
        ("purge discovery", ("az", "cognitiveservices", "account", "list-deleted"), 3),
        ("purge", ("az", "cognitiveservices", "account", "purge"), 1),
        ("group verification", ("az", "group", "exists"), 1),
        ("tag verification", ("az", "group", "list"), 1),
        ("verification validation", ("az", "group", "exists"), 1),
        ("account validation", ("az", "cognitiveservices", "account", "list-deleted"), 3),
        ("cancellation", ("az", "deployment", "sub", "cancel"), 1),
    )
    for stage, prefix, occurrence in cases:
        azure = Azure()
        owned_groups = {"rg-ci-123-run", "rg-ci-123-run-1"}
        azure.groups = {name: group for name, group in azure.groups.items()
                        if name in owned_groups | {"rg-ci-1234-run", "rg-ci-1230-run"}}
        azure.deployments = [deployment for deployment in azure.deployments
                             if deployment["name"] in ("ci-123-run", "ci-1234-run", "ci-1230-run")]
        if stage.startswith("fallback"):
            azure.deployments[0]["properties"]["provisioningState"] = "Canceled"
        if stage == "cancellation":
            azure.deployments[0]["properties"]["provisioningState"] = "Running"
        azure.deleted = [azure.account("ci-123-run"), azure.account("ci-123-run-1"),
                         azure.account("ci-1234-run"), azure.account("ci-1230-run")]
        unrelated_groups = deepcopy({name: group for name, group in azure.groups.items()
                                     if name not in owned_groups})
        unrelated_deleted = deepcopy(azure.deleted[2:])
        unrelated_deployments = deepcopy(azure.deployments[1:])
        command, down = azure.command, azure.down
        reads = 0
        injected = False

        def inject(args):
            nonlocal reads, injected
            if tuple(args[:len(prefix)]) != prefix:
                return False
            if stage in ("group verification", "verification validation") and not azure.deleted_groups:
                return False
            if stage == "tag verification" and "--tag" not in args:
                return False
            reads += 1
            if reads != occurrence:
                return False
            injected = True
            azure.injected_failures.append(stage)
            return True

        def failing_command(args, **kwargs):
            if inject(args):
                if stage in ("guard validation", "verification validation"):
                    return "{}"
                if stage == "account validation":
                    return json.dumps([{}, *azure.deleted])
                if stage == "azd settings":
                    raise subprocess.TimeoutExpired(args, 1)
                if stage == "initial ownership":
                    raise OSError("Synthetic ownership read failure.")
                raise RuntimeError(f"Synthetic {stage} failure.")
            return command(args, **kwargs)

        def failing_down(args, **kwargs):
            if inject(args):
                raise subprocess.CalledProcessError(1, args)
            return down(args, **kwargs)

        azure.command, azure.down = failing_command, failing_down
        try:
            azure.invoke()
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"{stage}: recovery must preserve a visible failure.")
        assert injected, stage
        azure.verify(unrelated_groups, unrelated_deleted)
        assert azure.deployments[1:] == unrelated_deployments, stage
        assert set(azure.deleted_groups) <= owned_groups, stage
        if stage in ("guard discovery", "guard validation"):
            assert "ci-123-run" not in azure.downs, stage
        print(f"PASS: {stage} failure stays red, recovers owned resources and preserves unrelated runs.")


def check_persistent_failures():
    for stage in ("fallback deletion", "purge", "verification", "account validation"):
        azure = Azure()
        owned_groups = {"rg-ci-123-run", "rg-ci-123-run-1"}
        azure.groups = {name: group for name, group in azure.groups.items()
                        if name in owned_groups | {"rg-ci-1234-run", "rg-ci-1230-run"}}
        azure.deployments = [deployment for deployment in azure.deployments
                             if deployment["name"] in ("ci-123-run", "ci-1234-run", "ci-1230-run")]
        azure.deployments[0]["properties"]["provisioningState"] = "Canceled"
        azure.deleted = [azure.account("ci-123-run"), azure.account("ci-123-run-1"),
                         azure.account("ci-1234-run"), azure.account("ci-1230-run")]
        unrelated_groups = deepcopy({name: group for name, group in azure.groups.items()
                                     if name not in owned_groups})
        unrelated_deleted = deepcopy(azure.deleted[2:])
        command = azure.command
        failures = 0

        def failing_command(args, **kwargs):
            nonlocal failures
            blocked = (
                stage == "fallback deletion" and args[:3] == ["az", "group", "delete"]
                and args[args.index("--name") + 1] == "rg-ci-123-run"
            ) or (
                stage == "purge" and args[:4] == ["az", "cognitiveservices", "account", "purge"]
                and args[args.index("--name") + 1] == "ai-ci-123-run-synthetic"
            ) or (
                stage == "verification" and args[:3] == ["az", "group", "list"] and "--tag" in args
            )
            if blocked:
                failures += 1
                raise RuntimeError(f"Synthetic persistent {stage} failure.")
            if stage == "account validation" and args[:4] == [
                "az", "cognitiveservices", "account", "list-deleted",
            ]:
                failures += 1
                azure.injected_failures.append(stage)
                return json.dumps([{}, *azure.deleted])
            return command(args, **kwargs)

        azure.command = failing_command
        try:
            azure.invoke()
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"{stage}: remaining resources or unverifiable absence must stay red.")
        assert failures, stage
        assert azure.groups.get("rg-ci-123-run-1") is None, "A failed environment must not skip the next one."
        assert all(account["name"] != "ai-ci-123-run-1-synthetic" for account in azure.deleted)
        assert {name: group for name, group in azure.groups.items()
                if name not in owned_groups} == unrelated_groups
        assert [account for account in azure.deleted
                if account["name"].startswith(("ai-ci-1234-run-", "ai-ci-1230-run-"))] == unrelated_deleted
        assert set(azure.deleted_groups) <= owned_groups
        if stage == "fallback deletion":
            assert "rg-ci-123-run" in azure.groups
            assert failures == 3, "Fallback retry commands must retain their bounded deletion budget."
            assert azure.deleted == unrelated_deleted, "Group deletion failure must not skip account purge."
        elif stage == "purge":
            assert azure.groups == unrelated_groups
            assert any(account["name"] == "ai-ci-123-run-synthetic" for account in azure.deleted)
        else:
            azure.verify(unrelated_groups, unrelated_deleted)
        print(f"PASS: persistent {stage} stays red; other exact recovery and unrelated runs are preserved.")


def check_azd_purge_budget():
    for label, duration, succeeds in (
        ("observed deletion and purge", 31 * 60 + 20, True),
        ("deletion and purge with headroom", 35 * 60, True),
        ("purge exceeds its phase", 50 * 60, False),
    ):
        azure = Azure()
        environment = "ci-123-run"
        azure.groups = {name: group for name, group in azure.groups.items()
                        if name in {f"rg-{environment}", "rg-ci-1234-run"}}
        azure.deployments = [deployment for deployment in azure.deployments
                             if deployment["name"] in {environment, "ci-1234-run"}]
        azure.deleted = []
        clock = Clock()
        command, down = azure.command, azure.down
        purge_finishes = None

        def timed_command(args, **kwargs):
            if purge_finishes is not None and clock.now >= purge_finishes:
                azure.deleted = []
            if args[:4] == ["az", "cognitiveservices", "account", "purge"]:
                return subprocess.CompletedProcess(args, 1, "", "Synthetic purge already in progress.")
            if azure.trace.calls[-1]["phase"] == "discovery":
                clock.sleep(kwargs["timeout"])
            return command(args, **kwargs)

        def timed_down(args, **kwargs):
            nonlocal purge_finishes
            timeout = kwargs["timeout"]
            started = clock.now
            group_deleted = 27 * 60 + 2
            clock.sleep(min(group_deleted, timeout))
            if timeout < group_deleted:
                raise subprocess.TimeoutExpired(args, timeout)
            result = down(args, **kwargs)
            purge_finishes = started + duration
            clock.sleep(min(duration, timeout) - group_deleted)
            if duration > timeout:
                raise subprocess.TimeoutExpired(args, timeout)
            azure.deleted = []
            return result

        azure.command, azure.down = timed_command, timed_down
        red = False
        try:
            azure.invoke(clock=clock, real_agents=True)
        except RuntimeError:
            red = True
        assert red is not succeeds, \
            f"{label}: bounded azd destruction must cover deletion plus purge, not just group absence."
        azd_calls = [call for call in azure.trace.calls if call["operation"][:2] == ("azd", "down")]
        assert len(azd_calls) == 1, "An in-flight purge must not cause another azd attempt."
        call = azd_calls[0]
        phase_end = call["time"] + (3240 - call["time"]) * 0.7
        assert call["time"] + call["timeout"] <= phase_end
        assert phase_end <= 3240 - 900, "Fallback, purge and interim verification retain their share."
        if succeeds:
            assert call["timeout"] >= duration
            assert not any(item["error"] for item in azure.trace.calls)
        else:
            assert call["error"] and call["end"] == phase_end
        assert clock.final_started <= 3240, "Final verification must retain minutes 54-59."
        assert clock.now <= 3540, "No command may consume the minute-59 report reserve."
        print(f"PASS: {label}; bounded azd phase, exact recovery and final reserves survive.")


def check_deadline():
    for mode, count, seconds in (
        ("clock advances between commands", 4, 60),
        ("cancellation", 21, 3600), ("purge", 21, 3600), ("verification", 21, 3600),
        ("one slow target", 4, 3600), ("deadline partway through", 21, 60),
    ):
        azure = Azure()
        environments = ["ci-123-run", *[f"ci-123-run-{number}" for number in range(1, count)]]
        foreign = ("ci-1234-run", "ci-1230-run", "ci-123-run2")
        azure.groups = {
            f"rg-{environment}": {"name": f"rg-{environment}", "tags": {"azd-env-name": environment}}
            for environment in (*environments, *foreign)
        }
        azure.deployments = [
            {"name": environment, "tags": {"azd-env-name": environment}, "properties": {
                "provisioningState": "Running" if mode == "cancellation" and environment in environments
                else "Succeeded"}}
            for environment in (*environments, *foreign)
        ]
        azure.deleted = [azure.account(environment) for environment in (*environments, *foreign)]
        foreign_groups = deepcopy({f"rg-{name}": azure.groups[f"rg-{name}"] for name in foreign})
        foreign_accounts = deepcopy(azure.deleted[count:])
        command = azure.command
        class AdvancingClock(Clock):
            tick = 0.001

            def monotonic(self):
                self.sleep(self.tick)
                return super().monotonic()

        clock = AdvancingClock(seconds) if mode == "clock advances between commands" else Clock(seconds)
        final_targets = []
        slow_targets = []

        def timed_command(args, **kwargs):
            target = None
            blocked = False
            if args[:4] == ["az", "deployment", "sub", "cancel"]:
                target = args[args.index("--name") + 1]
                blocked = mode == "cancellation"
            if args[:4] == ["az", "cognitiveservices", "account", "purge"]:
                target = args[args.index("--name") + 1].removeprefix("ai-").removesuffix("-synthetic")
                blocked = mode == "purge" or (
                    mode in ("one slow target", "clock advances between commands") and target == "ci-123-run")
            if args[:3] == ["az", "group", "list"] and "--tag" in args:
                target = args[args.index("--tag") + 1].split("=", 1)[1]
                if clock.final_started is not None:
                    final_targets.append(target)
                blocked = mode in ("verification", "deadline partway through")
            if blocked:
                assert target in environments, "A timeout probe reached a non-exact target."
                timeout = kwargs["timeout"]
                assert 0 < timeout <= 180
                slow_targets.append(target)
                clock.sleep(timeout)
                raise subprocess.TimeoutExpired(args, timeout)
            return command(args, **kwargs)

        azure.command = timed_command
        try:
            azure.invoke(clock=clock, budget_seconds=seconds)
        except RuntimeError:
            pass
        except RunnerExpired:
            raise AssertionError(f"{mode}: the runner deadline starved independent recovery.")
        else:
            raise AssertionError(f"{mode}: persistent failures or remaining resources must stay red.")
        assert clock.recovery[:count] == sorted(environments), "Every target needs a pass before any retry."
        assert {f"rg-{environment}" for environment in environments} <= set(azure.deleted_groups)
        assert set(final_targets) == set(environments), "Final verification must reach every target."
        assert all(final_targets.count(environment) == 2 for environment in environments)
        assert clock.final_started is not None and clock.final_started <= seconds * 0.9
        assert clock.now <= seconds - seconds / 60, "Final checks must preserve the report reserve."
        assert {name: group for name, group in azure.groups.items()
                if name in foreign_groups} == foreign_groups
        assert [account for account in azure.deleted
                if any(account["name"].startswith(f"ai-{name}-") for name in foreign)] == foreign_accounts
        if mode in ("cancellation", "purge", "verification", "deadline partway through"):
            assert slow_targets[:count] == sorted(environments), "No target may retry before the others."
        if mode in ("purge", "one slow target", "clock advances between commands"):
            assert any(account["name"] == "ai-ci-123-run-synthetic" for account in azure.deleted)
        if mode == "deadline partway through":
            assert clock.final_started >= 53, "The short run must actually exhaust recovery time."
        print(f"PASS: elapsed {mode}; all targets attempted, final checks run, report reserve survives, red.")


def check_combined_stage_fairness(seconds=3600):
    azure = Azure()
    slow = "ci-123-run"
    healthy = [f"{slow}-{number}" for number in range(1, 13)]
    foreign = ("ci-1234-run", "ci-1230-run", "ci-123-run2")
    azure.groups = {
        f"rg-{name}": {"name": f"rg-{name}", "tags": {"azd-env-name": name}}
        for name in (slow, *healthy, *foreign)
    }
    azure.deployments = [
        {"name": name, "tags": {"azd-env-name": name},
         "properties": {"provisioningState": "Succeeded" if name == slow else "Canceled"}}
        for name in (slow, *healthy, *foreign)
    ]
    active = [f"{slow}-{number}" for number in range(100, 120)]
    azure.deployments.extend({
        "name": name, "tags": {"azd-env-name": slow},
        "properties": {"provisioningState": "Running"},
    } for name in active)
    slow_accounts = [azure.account(slow) for _ in range(20)]
    for number, account in enumerate(slow_accounts):
        account["name"] += f"-{number}"
        account["id"] += f"-{number}"
    azure.deleted = [*slow_accounts, *[azure.account(name) for name in (*healthy, *foreign)]]
    foreign_groups = deepcopy({f"rg-{name}": azure.groups[f"rg-{name}"] for name in foreign})
    foreign_accounts = deepcopy(azure.deleted[-len(foreign):])
    command, down = azure.command, azure.down
    clock = Clock(seconds)
    exhausted = set()
    cancellations, purges, final_targets = [], [], []
    verifying_slow = False

    def timeout(stage, args, kwargs):
        exhausted.add(stage)
        clock.sleep(kwargs["timeout"])
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    def timed_command(args, **kwargs):
        nonlocal verifying_slow
        if args[:3] == ["az", "group", "exists"]:
            verifying_slow = bool(purges) and args[args.index("--name") + 1] == f"rg-{slow}"
        if verifying_slow and (args[:3] == ["az", "group", "exists"] or args[:4] in (
            ["az", "cognitiveservices", "account", "list-deleted"],
            ["az", "deployment", "sub", "list"],
        )):
            return timeout("verification", args, kwargs)
        if args[:4] == ["az", "deployment", "sub", "cancel"]:
            name = args[args.index("--name") + 1]
            assert name in active, "Cancellation must be exactly owned."
            cancellations.append(name)
            return timeout("cancellation", args, kwargs)
        if args[:3] == ["az", "group", "delete"]:
            name = args[args.index("--name") + 1]
            if name == f"rg-{slow}":
                return timeout("fallback", args, kwargs)
        if args[:4] == ["az", "cognitiveservices", "account", "purge"]:
            name = args[args.index("--name") + 1]
            if name in {account["name"] for account in slow_accounts}:
                purges.append(name)
                return timeout("purge", args, kwargs)
        if args[:3] == ["az", "group", "list"] and "--tag" in args:
            target = args[args.index("--tag") + 1].split("=", 1)[1]
            if clock.final_started is not None:
                final_targets.append(target)
            if target == slow:
                return timeout("verification", args, kwargs)
        return command(args, **kwargs)

    def timed_down(args, **kwargs):
        if args[args.index("--environment") + 1] == slow:
            return timeout("azd down", args, kwargs)
        return down(args, **kwargs)

    azure.command, azure.down = timed_command, timed_down
    try:
        azure.invoke(clock=clock, budget_seconds=seconds)
    except RuntimeError:
        pass
    except RunnerExpired:
        raise AssertionError("Combined-stage failures must not consume the runner deadline.")
    else:
        raise AssertionError("Persistent combined-stage failures must stay red.")
    assert exhausted == {"cancellation", "azd down", "fallback", "purge", "verification"}
    assert all(f"rg-{name}" not in azure.groups for name in healthy), \
        "A compound-stage monopolist must not starve healthy environments' actual recovery."
    assert not any(account["name"] == f"ai-{name}-synthetic"
                   for name in healthy for account in azure.deleted)
    assert f"rg-{slow}" in azure.groups and slow_accounts[0] in azure.deleted
    assert cancellations[:20] == active, "Every cancellation target needs an attempt before retries."
    assert purges[:20] == [account["name"] for account in slow_accounts], \
        "Every purge target needs an attempt before retries."
    assert all(final_targets.count(name) == 2 for name in (slow, *healthy))
    assert clock.final_started is not None and clock.final_started <= seconds * 0.9
    assert clock.now <= seconds - seconds / 60, "Compound-stage failures must preserve the report reserve."
    assert azure.groups == {f"rg-{slow}": azure.groups[f"rg-{slow}"], **foreign_groups}
    assert [account for account in azure.deleted
            if account["name"] in {item["name"] for item in foreign_accounts}] == foreign_accounts
    assert set(azure.deleted_groups) <= {f"rg-{name}" for name in healthy}
    print(f"PASS: combined-stage fairness ({seconds}s) recovers all 12 healthy environments despite one monopolist.")


def check_discovery_deadline():
    azure = Azure()
    foreign_groups = deepcopy({name: group for name, group in azure.groups.items()
                               if name != "rg-ci-123-run"})
    foreign_accounts = deepcopy(azure.deleted)
    command = azure.command
    clock = Clock()
    inventories = []
    recovery_started = None

    def timed_command(args, **kwargs):
        nonlocal recovery_started
        if not clock.recovery:
            inventories.append(tuple(args[:4] if args[1] != "group" else args[:3]))
            clock.sleep(kwargs["timeout"])
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        if recovery_started is None:
            recovery_started = clock.now
        return command(args, **kwargs)

    azure.command = timed_command
    try:
        azure.invoke(clock=clock)
    except RuntimeError:
        pass
    except RunnerExpired:
        raise AssertionError("Unavailable inventory must not consume the cleanup deadline.")
    else:
        raise AssertionError("Unavailable inventory must leave cleanup red even after exact recovery.")
    assert inventories == [
        ("az", "group", "list"), ("az", "deployment", "sub", "list"),
        ("az", "cognitiveservices", "account", "list-deleted"),
    ] * 2, "All independent inventory sources need both attempts despite slow reads."
    assert recovery_started is not None and recovery_started <= 120, \
        "Discovery must leave its reserved window for exact recovery."
    azure.verify(foreign_groups, foreign_accounts)
    assert azure.deleted_groups == ["rg-ci-123-run"]
    assert clock.final_started is not None and clock.now <= 3540
    print("PASS: six timed-out discovery reads share 120s; stable exact recovery and final checks still run.")


def check_async_deletion():
    azure = Azure()
    azure.groups = {"rg-ci-123-run": azure.groups["rg-ci-123-run"]}
    azure.deployments = [azure.deployments[0]]
    azure.deployments[0]["properties"]["provisioningState"] = "Canceled"
    azure.deleted = []
    command = azure.command
    requests = 0

    class DeletingClock(Clock):
        def sleep(self, seconds):
            super().sleep(seconds)
            if self.now >= 30 and "rg-ci-123-run" in azure.groups:
                azure.groups.pop("rg-ci-123-run")
                azure.deleted.append(azure.account("ci-123-run"))

    def asynchronous_command(args, **kwargs):
        nonlocal requests
        if args[:3] == ["az", "group", "delete"]:
            assert "--no-wait" in args
            requests += 1
            return ""
        return command(args, **kwargs)

    azure.command = asynchronous_command
    clock = DeletingClock()
    azure.invoke(clock=clock)
    assert requests == 1, "An accepted asynchronous deletion must not be resubmitted."
    assert clock.now >= 30 and not azure.groups and not azure.deleted
    assert clock.final_started is not None
    print("PASS: asynchronous deletion is requested once and absence is verified after completion.")


def run_inventory(count, active=False):
    azure = Azure()
    owned = ["ci-123-run", *[f"ci-123-run-{number}" for number in range(1000, 999 + count)]][:count]
    foreign = ("ci-1234-run", "ci-1230-run", "ci-123-run2")
    azure.groups = {
        f"rg-{name}": {"name": f"rg-{name}", "tags": {"azd-env-name": name}}
        for name in (*owned, *foreign)
    }
    azure.deployments = [
        {"name": name, "tags": {"azd-env-name": name}, "properties": {
            "provisioningState": "Running" if active and name in owned else "Succeeded"}}
        for name in (*owned, *foreign)
    ]
    azure.deleted = [azure.account(name) for name in (*owned, *foreign)]
    return azure, owned


def check_initialization_deadline():
    azure, owned = run_inventory(47)
    azure.contexts.update(owned)
    command = azure.command
    clock = Clock()
    initializations = []

    def timed_command(args, **kwargs):
        if args[:3] == ["azd", "env", "select"]:
            initializations.append(args[3])
            clock.sleep(kwargs["timeout"])
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return command(args, **kwargs)

    azure.command = timed_command
    try:
        azure.invoke(clock=clock)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Recovered initialization errors must still end red.")
    assert initializations, "The initialization probe must actually reach the context commands."
    assert all(f"rg-{name}" not in azure.groups for name in owned)
    assert not any(azure.trace.account_owner(account) for account in azure.deleted)
    assert set(owned) <= azure.trace.attempted
    print("PASS: initialization probe recovers all 47 owned groups/accounts and retains red for errors.")


def check_generated_invariants():
    seed = 801206
    random = Random(seed)
    stages = ("discovery", "list", "select", "new", "set", "cancel", "down", "delete", "purge",
              "verification", "ownership", "all")
    reached = set()
    calls = 0
    for pattern in ("success", "transient", "persistent", "latency"):
        for stage in stages:
            count = random.choice((0, 1, 2, 4, 13, 47, 63))
            if stage in ("list", "select", "new", "set", "down"):
                count = max(2, count)
            azure, owned = run_inventory(count, active=stage == "cancel")
            if stage == "select":
                azure.contexts.update(owned)
            elif stage == "all":
                azure.contexts.update(owned[::2])
            command, down = azure.command, azure.down
            seconds = random.choice((60, 600, 3600))
            clock = Clock(seconds)
            attempts = {}
            latency = random.choice((0.002, 0.1, 3, 40, 180))

            def timed(operation, args, kwargs):
                current = "other"
                if not clock.recovery:
                    current = "discovery"
                elif args[:2] == ["azd", "env"]:
                    current = args[2]
                elif args[:2] == ["azd", "down"]:
                    current = "down"
                elif args[:3] == ["az", "group", "delete"]:
                    current = "delete"
                elif args[:3] == ["az", "group", "show"]:
                    current = "ownership"
                elif args[:4] == ["az", "deployment", "sub", "cancel"]:
                    current = "cancel"
                elif args[:4] == ["az", "cognitiveservices", "account", "purge"]:
                    current = "purge"
                elif args[:3] == ["az", "group", "list"] and "--tag" in args:
                    current = "verification"
                matching = current == stage or stage == "all"
                key = (current, azure.trace.target)
                attempts[key] = attempts.get(key, 0) + 1
                if matching:
                    reached.add(current)
                fail = matching and (
                    pattern == "persistent" or (pattern == "transient" and attempts[key] == 1))
                duration = kwargs["timeout"] if fail else latency if matching and pattern == "latency" else 0.001
                clock.sleep(min(duration, kwargs["timeout"]))
                if duration >= kwargs["timeout"]:
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                return operation(args, **kwargs)

            azure.command = lambda args, **kwargs: timed(command, args, kwargs)
            azure.down = lambda args, **kwargs: timed(down, args, kwargs)
            try:
                azure.invoke(clock=clock, budget_seconds=seconds)
            except RuntimeError:
                pass
            calls += len(azure.trace.calls)
    assert set(stages) - {"all"} <= reached, "The fixed seed must exercise each operation family."
    print(f"PASS: seed {seed}; 48 generated runs, {calls} calls checked against every invariant.")


def check_selection_error():
    for before_deploy in (False, True):
        azure, owned = run_inventory(0 if before_deploy else 2)
        azure.contexts.update(["ci-123-run", *owned])
        command = azure.command
        injected = False

        def failing_select(args, **kwargs):
            nonlocal injected
            if args[:3] == ["azd", "env", "select"] and not injected:
                injected = True
                raise RuntimeError("azd failed: temporary local configuration read error.")
            return command(args, **kwargs)

        azure.command = failing_select
        try:
            azure.invoke(before_deploy=before_deploy)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unexpected selection failure must remain red after recovery.")
        assert injected and all(f"rg-{name}" not in azure.groups for name in owned)
    print("PASS: selection errors stay red during destruction and post-cleanup deployment initialization.")


COMMAND_TYPES = (
    ("az", "group", "list"), ("az", "group", "exists"), ("az", "group", "show"),
    ("az", "group", "delete"), ("az", "deployment", "sub", "list"),
    ("az", "deployment", "sub", "cancel"), ("az", "deployment", "group", "list"),
    ("az", "deployment", "group", "cancel"),
    ("az", "cognitiveservices", "account", "list-deleted"),
    ("az", "cognitiveservices", "account", "purge"),
    ("azd", "env", "list"), ("azd", "env", "select"),
    ("azd", "env", "new"), ("azd", "env", "set"), ("azd", "down"),
)


def check_command_failures():
    for prefix in COMMAND_TYPES:
        for failure in ("nonzero", "runtime", "os", "timeout"):
            azure, owned = run_inventory(2)
            if prefix != ("azd", "env", "new"):
                azure.contexts.update(owned)
            azure.deployments[0]["properties"]["provisioningState"] = "Running"
            azure.group_deployments = {
                f"rg-{name}": [{"name": "synthetic-group-deployment",
                                "properties": {"provisioningState": "Running"}}]
                for name in owned
            }
            command, down = azure.command, azure.down
            injected = False

            def failing(operation, args, kwargs):
                nonlocal injected
                result = operation(args, **kwargs)
                if tuple(args[:len(prefix)]) != prefix or injected:
                    return result
                injected = True
                azure.injected_failures.append((prefix, failure))
                # The operation completed, but its acknowledgement failed: no leftovers mask a lost error.
                if failure == "nonzero":
                    output = result.stdout if isinstance(result, subprocess.CompletedProcess) else result
                    return subprocess.CompletedProcess(args, 17, output, "Synthetic command failure.")
                if failure == "runtime":
                    raise RuntimeError("Synthetic command exception.")
                if failure == "os":
                    raise OSError("Synthetic process failure.")
                raise subprocess.TimeoutExpired(args, kwargs["timeout"])

            azure.command = lambda args, **kwargs: failing(command, args, kwargs)
            azure.down = lambda args, **kwargs: failing(down, args, kwargs)
            try:
                azure.invoke()
            except RuntimeError:
                pass
            else:
                raise AssertionError(f"Swallowed {prefix} {failure} must not turn recovery green.")
            assert injected, (prefix, failure)
            assert all(f"rg-{name}" not in azure.groups for name in owned), (prefix, failure)
            assert not any(azure.trace.account_owner(account) for account in azure.deleted)
    print("PASS: 15 command types x nonzero/runtime/OS/timeout; exact recovery completes, every error stays red.")


def check_silent_non_deletion():
    for kind in ("group", "account"):
        azure, _ = run_inventory(1)
        azure.deployments[0]["properties"]["provisioningState"] = "Canceled"
        command = azure.command
        requests = []

        def silently_pending(args, **kwargs):
            if (kind == "group" and args[:3] == ["az", "group", "delete"]) or (
                kind == "account" and args[:4] == ["az", "cognitiveservices", "account", "purge"]
            ):
                requests.append(tuple(args))
                return ""
            return command(args, **kwargs)

        azure.command = silently_pending
        try:
            azure.invoke(clock=Clock(60), budget_seconds=60)
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"Silent {kind} non-deletion must remain red without any injected error.")
        assert requests and not azure.trace.failed and not azure.injected_failures
        assert ("rg-ci-123-run" in azure.groups) == (kind == "group")
        assert any(azure.trace.account_owner(account) for account in azure.deleted) == (kind == "account")
    print("PASS: successful-but-pending deletion and silent account purge stay red with no injected failures.")


def check_runner_boundary(source=None):
    original = source is None
    source = source if source is not None else (ROOT / "scripts/ci-cleanup.py").read_text()
    tree = ast.parse(source)
    runners = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "command"]
    assert len(runners) == 1 and runners[0] in tree.body, "There must be one module-level command runner."
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    calls = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module == "datetime" and all(
                alias.name in {"datetime", "timezone"} and alias.asname is None for alias in node.names
            ), "Unrecognized indirect imports bypass the shared runner check."
        if isinstance(node, ast.Import):
            assert all(alias.name in {
                "argparse", "base64", "json", "os", "re", "subprocess", "sys", "time", "urllib.parse",
            }
                       and alias.asname is None for alias in node.names), \
                "Unrecognized imports or aliases bypass the shared runner check."
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
            assert node.attr == "environ", "OS process APIs bypass the shared runner."
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "urllib":
            assert node.attr == "parse", "HTTP APIs must use a recording-runner adapter."
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"__import__", "eval", "exec", "getattr", "globals", "locals"}, \
                "Dynamic imports or API lookup bypass the recording-runner adapters."
        if isinstance(node, ast.Name):
            assert node.id != "__builtins__", "Indirect built-in lookup bypasses the runner adapters."
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "subprocess"):
            continue
        if node.attr in {"SubprocessError", "TimeoutExpired"}:
            continue
        assert node.attr == "run" and isinstance(parents[node], ast.Call), \
            "Process handles and alternate launch APIs must not bypass the runner."
        owner = parents[node]
        while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = parents[owner]
        assert isinstance(owner, ast.FunctionDef) and owner.name == "command", \
            "Every process launch must be inside the single error-recording command runner."
        calls += 1
    assert calls, "The runner must execute the real subprocess boundary."
    if original:
        for bypass in (
            '\ndef bypass():\n    subprocess.run(["azd", "env", "list"])\n',
            '\ndef bypass():\n    os.system("azd env list")\n',
            "\nfrom subprocess import run\n",
            "\nimport subprocess as process\n",
            "\nlaunch = subprocess.Popen\n",
            '\ndef bypass():\n    urllib.request.urlopen("https://example.invalid")\n',
            '\nimport requests\nrequests.get("https://example.invalid")\n',
            '\nimport http.client\nhttp.client.HTTPSConnection("example.invalid")\n',
            '\nfrom urllib.request import urlopen\nurlopen("https://example.invalid")\n',
            '\nfrom azure.identity import DefaultAzureCredential\nDefaultAzureCredential()\n',
            '\nlaunch = getattr(subprocess, "run")\n',
        ):
            try:
                check_runner_boundary(source + bypass)
            except AssertionError:
                continue
            raise AssertionError("An external-call bypass escaped the architecture check.")
    print("PASS: static guard rejects direct process/HTTP/SDK calls and recognized dynamic lookup forms.")


def check_agent_operations(case=None):
    cases = (case,) if case else (
        "success", "agents not created", "project not created", "one agent", "paged agents",
        "agent read error", "unknown agent page", "Foundry error", "token error", "Graph error",
        "slow Foundry", "slow pages", "silent identity",
    )
    for mode in cases:
        azure, owned = run_inventory(3)
        azure.identities = [
            {"id": str(UUID(int=3)), "displayName": "ai-ci-123-run-synthetic"},
            {"id": str(UUID(int=4)), "displayName": "ai-ci-1234-run-synthetic"},
        ]
        azure.blueprints = [{"id": str(UUID(int=5)), "displayName": "ai-ci-123-run-synthetic"}]
        azure.agents_created = mode not in ("agents not created", "project not created")
        azure.project_created = mode != "project not created"
        if mode == "one agent":
            azure.agent_names = ["customer-care-agent"]
        azure.agent_pages = mode == "paged agents"
        azure.agent_read_error = mode == "agent read error"
        azure.agent_schema_error = mode == "unknown agent page"
        if not azure.agents_created:
            azure.identities = azure.identities[1:]
            azure.blueprints = []
        azure.foundry_error = mode == "Foundry error"
        azure.slow_foundry = mode == "slow Foundry"
        azure.slow_pages = mode == "slow pages"
        azure.silent_identity = mode == "silent identity"
        azure.graph_error = mode == "Graph error"
        azure.token_error = mode == "token error"
        red = False
        try:
            azure.invoke(real_agents=True, clock=Clock(60), budget_seconds=60)
        except RuntimeError:
            red = True
        assert red == (mode not in ("success", "agents not created", "project not created", "one agent",
                                   "paged agents")), \
            f"{mode}: no errors or owned objects may be silently ignored."
        assert all(f"rg-{name}" not in azure.groups for name in owned)
        assert not any(azure.trace.account_owner(account) for account in azure.deleted)
        assert azure.identities[-1]["displayName"] == "ai-ci-1234-run-synthetic"
        assert "private-response" not in azure.output and azure.token not in azure.output
        if mode == "slow pages":
            assert azure.page >= 2 and '"category": "timeout"' in azure.output
        if mode == "Foundry error":
            assert not any(item["displayName"].startswith("ai-ci-123-") for item in azure.identities)
            assert '"phase": "verification"' in azure.output and '"outcome": "success"' in azure.output
        if mode == "silent identity":
            assert len(azure.identities) == 2 and not azure.blueprints and not azure.trace.failed
        print(f"PASS: recorded {mode}; every timeout, target visit, final deadline and error checked.")


def check_discovery_shapes(case=None):
    examples = Azure()
    account = examples.account("ci-123-run")
    project = {"id": account["id"] + "/projects/front-door-project",
               "name": "front-door-project", "type": "Microsoft.CognitiveServices/accounts/projects",
               "tags": {"azd-env-name": "ci-123-run"}}
    good = {"accounts": {"value": [account]}, "projects": {"value": [project]},
            "agents": agent_page(["customer-care-agent", "supply-chain-agent"])}
    cases = []
    for kind, page in good.items():
        key = "data" if kind == "agents" else "value"
        empty = agent_page([]) if kind == "agents" else {"value": []}
        cases.extend((kind, label, [body], True) for label, body in (
            ("non-JSON", "not JSON private-marker"), ("blank", ""), ("null", None),
            ("array root", []), ("scalar root", False), ("missing collection", {}),
            ("null collection", {**empty, key: None}), ("object collection", {**empty, key: {}}),
            ("unknown envelope", {**empty, "unexpected": []}),
            ("null item", {**empty, key: [None]}), ("scalar item", {**empty, key: [False]}),
            ("missing item fields", {**empty, key: [{}]}),
            ("unknown item fields", {**page, key: [{**page[key][0], "unexpected": "private-marker"}]}),
        ))
        for field in ("name", "id", "object", "versions") if kind == "agents" else ("name", "id", "type"):
            item = deepcopy(page[key][0])
            del item[field]
            cases.append((kind, "missing " + field, [{**page, key: [item]}], True))
            item = {**page[key][0], field: False}
            cases.append((kind, "wrong " + field, [{**page, key: [item]}], True))
        cases.append((kind, "empty complete", [empty], False))
        cases.append((kind, "late malformed", [None, {}], True))
        cases.append((kind, "late authorization", [None, "denial"], True))
        cases.append((kind, "late timeout", [None, "timeout"], True))
        cases.append((kind, "complete pages", [None, page], False))
        cases.append((kind, "repeated continuation", [None, None], True))
        if kind == "agents":
            cases.extend((kind, label, [body], True) for label, body in (
                ("review projection", {"data": [{}], "has_more": False, "last_id": None}),
                ("missing object", {"data": [], "has_more": False}),
                ("missing page state", {"object": "list", "data": []}),
                ("wrong page state", {**empty, "has_more": "false"}),
                ("wrong object", {**empty, "object": "future-list"}),
                ("empty unfinished", {**empty, "has_more": True}),
                ("missing bounds", {"object": "list", "data": page["data"], "has_more": False}),
                ("wrong bounds", {**page, "last_id": "unlisted"}),
                ("duplicate names", agent_page(["customer-care-agent", "customer-care-agent"])),
            ))
        else:
            for label, tags in (("missing ownership", None), ("foreign ownership", {
                    "azd-env-name": "ci-1234-run"})):
                item = deepcopy(page[key][0])
                if tags is None:
                    item.pop("tags")
                else:
                    item["tags"] = tags
                cases.append((kind, label, [{**page, key: [item]}], True))
            cases.extend((kind, label, [body], True) for label, body in (
                ("wrong continuation", {**empty, "nextLink": False}),
                ("foreign continuation", {**empty, "nextLink": "https://example.invalid/elsewhere"}),
                ("cross-scope continuation", {**empty, "nextLink":
                    "https://management.azure.com/subscriptions/synthetic/resourceGroups/"
                    "rg-ci-1234-run/providers/Microsoft.CognitiveServices/accounts"}),
                ("duplicate keys", '{"value":[],"value":[]}'),
                ("non-JSON number", '{"value":[],"nextLink":NaN}'),
                ("duplicate identities", {"value": [page["value"][0], page["value"][0]]}),
            ))
    for kind, label, pages, bad in cases:
        if case is not None and case != (kind, label):
            continue
        azure, owned = run_inventory(1)
        original, reads = azure.command, []
        def replay(args, **kwargs):
            if args[:2] == ["az", "rest"] and args[args.index("--method") + 1] == "GET":
                url = CLEANUP.urllib.parse.urlsplit(args[args.index("--url") + 1])
                if url.path.endswith("/" + kind):
                    if bad:
                        azure.injected_failures.append("malformed or incomplete discovery")
                    index = len(reads)
                    reads.append(url)
                    if "--query" in args:
                        assert (kind, label) == ("agents", "review projection")
                        # The review independently captured this lossy CLI result.
                        return '{"names":[],"has_more":false,"last_id":null}'
                    body = deepcopy(pages[min(index, len(pages) - 1)])
                    if body is None and label == "repeated continuation":
                        body = (agent_page(["customer-care-agent" if index == 0 else "supply-chain-agent"], True)
                                if kind == "agents" else {"value": [], "nextLink": url._replace(
                                    query="api-version=2025-06-01&$skiptoken=second").geturl()})
                    elif body is None and index == 0 and (label.startswith("late ") or label == "complete pages"):
                        if kind == "agents":
                            body = agent_page(["customer-care-agent"], True)
                        else:
                            body = {"value": [], "nextLink": url._replace(
                                query="api-version=2025-06-01&$skiptoken=second").geturl()}
                    elif index and kind == "agents" and label == "complete pages":
                        body = agent_page(["supply-chain-agent"])
                    if body == "denial":
                        return subprocess.CompletedProcess(args, 1, "", "private-marker")
                    if body == "timeout":
                        azure.clock.sleep(kwargs["timeout"])
                        raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                    return body if isinstance(body, str) else json.dumps(body)
            return original(args, **kwargs)

        azure.command = replay
        red = False
        try:
            azure.invoke(real_agents=True, clock=Clock(60), budget_seconds=60)
        except RuntimeError:
            red = True
        assert reads and red == bad, (kind, label, "Discovery integrity or compatibility failed.")
        assert all(f"rg-{name}" not in azure.groups for name in owned)
        assert '"phase": "verification"' in azure.output and '"outcome": "success"' in azure.output
        assert "private-marker" not in azure.output
        deletes = [c for c in azure.trace.calls if c["operation"][:2] == ("az", "rest")
                   and c["operation"][c["operation"].index("--method") + 1] == "DELETE"]
        expected = 0 if bad or label == "empty complete" else 2
        assert len(deletes) == expected, "Validate the complete listing before attempting any agent delete."
        print(f"PASS: raw {kind} discovery ({label}); error stays red after empty final verification.")


def check_discovery_mutations():
    global CLEANUP
    original = CLEANUP
    source = (ROOT / "scripts/ci-cleanup.py").read_text()
    probes = (
        ("lossy agent projection", "names = calls.agents(endpoint)",
         'names = calls.cli(["rest", "--method", "GET", "--resource", "https://ai.azure.com/", '
         '"--url", endpoint + "/agents?api-version=v1", "--query", '
         '"{names:data[].name,has_more:has_more,last_id:last_id}"])["names"]',
         ("agents", "review projection")),
        ("missing ARM collection", 'fields(page, {"value": list}, {"nextLink": (str, type(None))})',
         'page = {"value": page.get("value", [])}', ("accounts", "missing collection")),
        ("unknown listing fields", "optional = optional or {}", "return value\n    optional = optional or {}",
         ("agents", "unknown envelope")),
        ("ARM continuation", 'url = page.get("nextLink")', "url = None", ("projects", "complete pages")),
        ("agent continuation", 'if not page["has_more"]:', "if True:", ("agents", "complete pages")),
        ("complete discovery before deletion", 'if not page["has_more"]:', 'if names or not page["has_more"]:',
         ("agents", "late malformed")),
    )
    try:
        for label, before, after, case in probes:
            assert source.count(before) == 1, label
            mutated = types.ModuleType("mutated_discovery")
            exec(compile(source.replace(before, after), "<discovery mutation>", "exec"), mutated.__dict__)
            CLEANUP = mutated
            try:
                with redirect_stdout(io.StringIO()):
                    check_discovery_shapes(case)
            except AssertionError:
                pass
            else:
                raise AssertionError(f"Removed {label} protection was not rejected.")
            finally:
                CLEANUP = original
            print(f"PASS: removed {label} protection is rejected by discovery replay.")
    finally:
        CLEANUP = original


def check_streamed_graph():
    azure = Azure()
    clock = Clock()
    deadline = 0.15
    calls = []

    def streaming(args, **kwargs):
        assert args[0] == "curl" and 0 < kwargs["timeout"] <= 0.15
        assert 0 < float(args[args.index("--max-time") + 1]) <= 0.15
        calls.append(args)
        started = clock.now
        partial = ""
        for byte in '{"value": []}\n200':
            clock.sleep(min(0.025, kwargs["timeout"] - (clock.now - started)))
            if clock.now - started >= kwargs["timeout"]:
                raise subprocess.TimeoutExpired(args, kwargs["timeout"], output=partial)
            partial += byte
        return subprocess.CompletedProcess(args, 0, partial, "")

    output = io.StringIO()
    with patch.dict(os.environ, {"AZURE_TENANT_ID": "synthetic-tenant",
                                "AZURE_CLIENT_ID": "synthetic-client"}), \
            patch.object(CLEANUP.subprocess, "run", side_effect=streaming), \
            patch.object(CLEANUP.time, "monotonic", clock.monotonic), redirect_stdout(output):
        assert not CLEANUP.verify_directory("123", deadline, token=azure.token)
    assert len(calls) == 1 and '"category": "timeout"' in output.getvalue()
    assert clock.now <= deadline, "Streaming bytes must not renew an inactivity timeout."
    assert azure.token not in output.getvalue()
    print("PASS: synthetic streamed bytes cannot renew the absolute Graph request deadline.")


def check_page_loop():
    clock = Clock()
    azure = Azure()
    pages = []
    path = "servicePrincipals/microsoft.graph.agentIdentity"

    def request(url, *args, **kwargs):
        result = {"value": []}
        if url.startswith(CLEANUP.GRAPH + path):
            clock.sleep(0.04)
            pages.append(url)
            if len(pages) < 3:
                result["@odata.nextLink"] = CLEANUP.GRAPH + path + f"?$skiptoken={len(pages)}"
        return result

    with patch.dict(os.environ, {"AZURE_TENANT_ID": "synthetic-tenant",
                                "AZURE_CLIENT_ID": "synthetic-client"}), \
            patch.object(CLEANUP.time, "monotonic", clock.monotonic), \
            patch.object(CLEANUP.PrivateCalls, "request", side_effect=request), \
            redirect_stdout(io.StringIO()):
        assert not CLEANUP.verify_directory("123", 0.08, token=azure.token)
    assert len(pages) == 2 and clock.now <= 0.08, "Pagination itself must stop at the absolute deadline."
    print("PASS: a slow pagination loop stops at its deadline even when its transport returns pages.")


def check_agent_mutations():
    global CLEANUP
    original = CLEANUP
    source = (ROOT / "scripts/ci-cleanup.py").read_text()
    collection = source[source.index("    def collection("):source.index("\ndef private_report(")]
    mutations = (
        ("Foundry result", "if not cleanup_foundry(environments, subscription, preparation_deadline, status=status):",
         "if cleanup_foundry(environments, subscription, preparation_deadline, status=status) is None:", "Foundry error"),
        ("shared error record", 'status.command_errors.append((tuple(args), type(error).__name__))',
         "pass", "Foundry error"),
        ("shared status", "self.status = status if status is not None else CleanupStatus()",
         "self.status = CleanupStatus()", "Foundry error"),
        ("request timeout", "status=self.status, timeout=timeout, decode=decode,",
         "status=self.status, timeout=180, decode=decode,", "slow pages"),
        ("HTTP total timeout", '"--max-redirs", "0", "--max-time", str(timeout),',
         '"--max-redirs", "0", "--max-time", "180",', "slow pages"),
        ("absolute page envelope", "return min(20, remaining)", "return 20", "slow pages"),
        ("per-request cap", "return min(20, remaining)", "return remaining", "slow pages"),
        ("Foundry fair allocation",
         "min(deadline, now + max(0, deadline - now) / (len(targets) - index))",
         "deadline", "slow Foundry"),
        ("token fair allocation", "PrivateCalls(token_deadline, status)",
         "PrivateCalls(preparation_deadline, status)", "success"),
        ("Graph round fairness", "for kind, base in AGENT_TYPES.items():",
         "for kind, base in list(AGENT_TYPES.items())[:1] * 2 + list(AGENT_TYPES.items())[1:]:", "success"),
        ("pagination loop guards", collection, collection.replace("self.timeout()", "None"), "page loop"),
    )
    try:
        for label, before, after, mode in mutations:
            assert source.count(before) == 1, label
            mutated = types.ModuleType("mutated_cleanup")
            exec(compile(source.replace(before, after), "<cleanup mutation>", "exec"), mutated.__dict__)
            CLEANUP = mutated
            try:
                with redirect_stdout(io.StringIO()):
                    if label == "Foundry result":
                        Azure().invoke(foundry_success=False, directory_success=True)
                    elif mode == "page loop":
                        check_page_loop()
                    else:
                        check_agent_operations(mode)
            except AssertionError:
                pass
            else:
                raise AssertionError(f"New {label} regression failed to reject the removed protection.")
            finally:
                CLEANUP = original
            print(f"PASS: removed {label} protection is rejected by the recording-runner invariants.")
    finally:
        CLEANUP = original


def check_runtime_bypasses():
    source = (ROOT / "scripts/ci-cleanup.py").read_text()
    helper = types.ModuleType("synthetic_cleanup_helper")
    helper.native_system = CACHED_SYSTEM
    helper.native_popen = CACHED_POPEN
    exec('import os\ndef fail():\n    os.system("exit 17")\n', helper.__dict__)
    sdk = types.ModuleType("synthetic_cleanup_sdk")
    exec(
        'import socket\nclass Client:\n'
        '    def delete(self):\n'
        '        socket.socket().connect(("127.0.0.1", 0))\n',
        sdk.__dict__,
    )
    probes = (
        ("reviewer reproduction", 'sys.modules["os"].system("exit 17")', "os.system"),
        ("cached alias", 'sys.modules["synthetic_cleanup_helper"].native_system("exit 17")', "os.system"),
        ("getattr", 'sys.modules["builtins"].getattr(sys.modules["os"], "system")("exit 17")', "os.system"),
        ("vars", 'sys.modules["builtins"].vars(sys.modules["os"])["system"]("exit 17")', "os.system"),
        ("importlib", 'sys.modules["importlib"].import_module("os").system("exit 17")', "os.system"),
        ("helper module", 'sys.modules["synthetic_cleanup_helper"].fail()', "os.system"),
        ("SDK client", 'sys.modules["synthetic_cleanup_sdk"].Client().delete()', "socket."),
        ("cached Popen", 'sys.modules["synthetic_cleanup_helper"].native_popen(["never-start"])',
         "subprocess.Popen"),
        ("swallowed error",
         'try:\n    sys.modules["os"].system("exit 17")\nexcept BaseException:\n    pass', "os.system"),
    )
    global CLEANUP
    original = CLEANUP
    try:
        with patch.dict(sys.modules, {helper.__name__: helper, sdk.__name__: sdk}):
            for label, payload, event in probes:
                mutated_source = source.replace("    states = {", indent(payload, "    ") + "\n    states = {", 1)
                check_runner_boundary(mutated_source)
                mutated = types.ModuleType("review_cleanup")
                exec(compile(mutated_source, "<runtime bypass>", "exec"), mutated.__dict__)
                CLEANUP = mutated
                with SANDBOX.expect_denial(event), redirect_stdout(io.StringIO()):
                    Azure().invoke(real_agents=True)
                print(f"PASS: runtime sandbox blocks {label}; caught failures cannot leave the fixture green.")
    finally:
        CLEANUP = original


def check_io_frontdoors():
    for name in dir(os):
        if name == "system" or name.startswith(("exec", "posix_spawn", "spawn", "fork")):
            operation = getattr(os, name)
            if callable(operation):
                with SANDBOX.expect_denial("os." + name):
                    operation()
    for name in ("Popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput"):
        with SANDBOX.expect_denial("subprocess."):
            getattr(subprocess, name)("never-start")
    for module, name in (("_posixsubprocess", "fork_exec"), ("subprocess", "_fork_exec")):
        if module in sys.modules and hasattr(sys.modules[module], name):
            with SANDBOX.expect_denial(module + "." + name):
                getattr(sys.modules[module], name)()
    with SANDBOX.expect_denial("socket."):
        socket.create_connection(("127.0.0.1", 0))
    for event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
        with SANDBOX.expect_denial(event):
            sys.audit(event)
    for loader in (ctypes.CDLL, ctypes.PyDLL, ctypes.cdll.LoadLibrary, ctypes.pydll.LoadLibrary):
        with SANDBOX.expect_denial("ctypes."):
            loader(None)
    print("PASS: all OS process families, subprocess relatives, socket I/O and ctypes loading are denied.")


def check_foundry_recovery_filters():
    message = (
        "The project workspace identity changed during version creation. "
        "Read the current agent and retry."
    )
    for status, code, text, accepted in (
        (409, "conflict", message, True),
        (409, "conflict", message + " [Request ID: " + "0" * 32 + "]", True),
        (403, "conflict", message, False),
        (409, "future-conflict", message, False),
        (409, "conflict", message + " future detail", False),
        (409, "conflict", "private-response", False),
        (409, "conflict", None, False),
    ):
        error = types.SimpleNamespace(
            status_code=status, error=types.SimpleNamespace(code=code, message=text),
        )
        assert CLEANUP.workspace_identity_conflict(error) is accepted
    assert not CLEANUP.workspace_identity_conflict(types.SimpleNamespace())
    version = {
        "object": "agent.version", "id": "synthetic-version", "name": "customer-care-agent",
        "version": "1", "created_at": 50, "definition": {}, "metadata": {}, "draft": True,
    }
    original = {
        "object": "list", "data": [version], "has_more": False,
        "first_id": version["id"], "last_id": version["id"],
    }
    cases = [("complete page with last cursor", deepcopy(original), True)]
    for label, change in (
        ("another page", {"has_more": True}), ("future page", {"future": "private-response"}),
        ("empty page", {"data": []}), ("wrong bounds", {"last_id": "unlisted"}),
    ):
        cases.append((label, {**deepcopy(original), **change}, False))
    for label, change in (
        ("future version", {"future": "private-response"}), ("current version", {"created_at": 100}),
        ("overlapping second", {"created_at": 99.5}), ("boolean timestamp", {"created_at": False}),
        ("unknown timestamp", {"created_at": "future"}), ("foreign agent", {"name": "other-agent"}),
    ):
        page = deepcopy(original)
        page["data"][0].update(change)
        cases.append((label, page, False))
    page = deepcopy(original)
    del page["data"][0]["created_at"]
    cases.append(("missing timestamp", page, False))
    for label, page, accepted in cases:
        def run(args, **kwargs):
            assert args[:4] == ["az", "rest", "--method", "GET"]
            query = CLEANUP.urllib.parse.parse_qs(
                CLEANUP.urllib.parse.urlsplit(args[args.index("--url") + 1]).query)
            assert query["include_drafts"] == ["true"] and query["limit"] == ["100"]
            assert 0 < kwargs["timeout"] <= 20
            return subprocess.CompletedProcess(args, 0, json.dumps(page), "")

        with patch.object(CLEANUP.subprocess, "run", side_effect=run):
            try:
                versions = CLEANUP.PrivateCalls(CLEANUP.time.monotonic() + 20).agent_versions(
                    "https://synthetic.invalid/api/projects/front-door-project", "customer-care-agent",
                )
                keys = CLEANUP.stale_version_ids(
                    versions, CLEANUP.datetime.fromtimestamp(100, CLEANUP.timezone.utc),
                )
            except CLEANUP.PrivateFailure:
                assert not accepted, label
            else:
                assert accepted and keys == {"synthetic-version"}, label
    print("PASS: recovery filters reject unknown conflicts and incomplete/current/future version evidence.")


def check_demo_teardown():
    environment = "synthetic-demo"
    for mode in ("success", "absent", "Foundry failure", "foreign group", "foreign deployment",
                 "foreign pending deployment"):
        events = []

        def run(args, **kwargs):
            assert 0 < kwargs["timeout"] <= 3300
            if args[:4] == ["azd", "env", "get-values", "-e"]:
                value = {"AZURE_ENV_NAME": environment, "AZURE_RESOURCE_GROUP": f"rg-{environment}",
                         "AZURE_SUBSCRIPTION_ID": "synthetic"}
                if mode == "absent":
                    del value["AZURE_RESOURCE_GROUP"]
            elif args[:2] == ["azd", "down"]:
                assert args == ["azd", "down", "--force", "--purge", "-e", environment]
                events.append("azure")
                return subprocess.CompletedProcess(args, 0, "private-response", "")
            elif args[1:3] == ["group", "exists"]:
                value = mode != "absent"
            elif args[1:3] == ["group", "show"]:
                value = {"tags": {"azd-env-name": "other" if mode == "foreign group" else environment}}
            elif args[1:4] == ["deployment", "sub", "list"]:
                foreign = mode in {"foreign deployment", "foreign pending deployment"}
                value = [] if mode == "absent" else [{
                    "name": environment + ("-other" if foreign else "-1"),
                    "tags": {"azd-env-name": "other" if foreign else environment},
                    "properties": {"provisioningState": (
                        "Running" if mode == "foreign pending deployment" else "Succeeded")},
                }]
            else:
                assert args[:2] == ["az", "rest"] and "graph.microsoft.com" not in repr(args)
                target = CLEANUP.urllib.parse.urlsplit(args[args.index("--url") + 1])
                account = Azure().account(environment)
                if target.path.endswith("/accounts"):
                    value = {"value": [account]}
                elif target.path.endswith("/projects"):
                    value = {"value": [{
                        "id": account["id"] + "/projects/front-door-project",
                        "name": "front-door-project", "type": "Microsoft.CognitiveServices/accounts/projects",
                        "tags": {"azd-env-name": environment},
                    }]}
                elif args[args.index("--method") + 1] == "GET":
                    value = agent_page(["customer-care-agent", "supply-chain-agent"])
                else:
                    events.append("foundry")
                    if mode == "Foundry failure":
                        return subprocess.CompletedProcess(args, 1, "", "private-response")
                    value = {}
            return subprocess.CompletedProcess(args, 0, json.dumps(value), "")

        output = io.StringIO()
        with patch.object(CLEANUP.subprocess, "run", side_effect=run), redirect_stdout(output):
            try:
                CLEANUP.cleanup_demo(environment)
            except CLEANUP.PrivateFailure as error:
                assert mode not in {"success", "absent"}
                assert error.category == (
                    "demo-teardown-foundry-incomplete" if mode == "Foundry failure"
                    else "demo-teardown-ownership-unverified")
            else:
                assert mode in {"success", "absent"}
        assert events == (["foundry", "foundry", "azure"]
                          if mode in {"success", "Foundry failure"} else ["azure"] if mode == "absent" else [])
        assert "private-response" not in output.getvalue()
    print("PASS: demo teardown reuses scoped Foundry deletion; failures cannot skip Azure destruction.")


def main():
    check_runner_boundary()
    check_runtime_bypasses()
    check_io_frontdoors()
    check_agent_operations()
    check_foundry_recovery_filters()
    check_demo_teardown()
    check_discovery_shapes()
    check_discovery_mutations()
    check_streamed_graph()
    check_page_loop()
    check_agent_mutations()
    check_command_failures()
    check_silent_non_deletion()
    check_selection_error()
    check_initialization_deadline()
    check_generated_invariants()
    check_azd_purge_budget()
    check_deadline()
    check_combined_stage_fairness()
    check_combined_stage_fairness(60)
    check_discovery_deadline()
    check_async_deletion()
    check_failure_recovery()
    check_persistent_failures()
    for state in ("Succeeded", "Canceled", "Canceled before group tagging", "Earlier attempt",
                  "Foreign substring candidate", "Untagged substring candidate"):
        azure = Azure()
        environment = "ci-123-run-1" if state == "Earlier attempt" else "ci-123-run"
        azure.groups = {name: group for name, group in azure.groups.items()
                        if name in {f"rg-{environment}", "rg-ci-1234-run", "rg-ci-1230-run"}}
        azure.deployments = [deployment for deployment in azure.deployments
                             if deployment["name"] in (environment, "ci-1234-run", "ci-1230-run")]
        azure.deployments[0]["properties"]["provisioningState"] = (
            "Succeeded" if state == "Succeeded" else "Canceled")
        if state.startswith("Canceled"):
            azure.deployments[0]["tags"] = {}
        if state == "Canceled before group tagging":
            azure.groups[f"rg-{environment}"]["tags"] = {}
        if state in ("Foreign substring candidate", "Untagged substring candidate"):
            azure.deployments.append({
                "name": f"foreign-{environment}-12345",
                "tags": {"azd-env-name": "ci-1234-run"} if state.startswith("Foreign") else {},
                "properties": {"provisioningState": "Succeeded"},
            })
        azure.deleted = []
        unrelated = deepcopy({name: group for name, group in azure.groups.items()
                              if name != f"rg-{environment}" or state == "Canceled before group tagging"})
        try:
            azure.invoke()
        except RuntimeError:
            assert state == "Canceled before group tagging"
        else:
            assert state != "Canceled before group tagging", "Untagged group cleanup must fail closed."
        assert azure.groups == unrelated, "Cleanup deleted a prefix-sharing concurrent run."
        assert not {"rg-ci-1234-run", "rg-ci-1230-run"}.intersection(azure.deleted_groups)
        if state != "Succeeded":
            assert not azure.downs, "Unsafe or absent completed deployment must not reach azd down."
        print(f"PASS: {state} provisioning preserves both prefix-sharing concurrent runs.")
    azure = Azure()
    for environment in ("ci-123", "ci-123-1", "ci-1234", "ci-1230"):
        azure.groups[f"rg-{environment}"] = {
            "name": f"rg-{environment}", "tags": {"azd-env-name": environment}}
        azure.deployments.append({
            "name": environment, "tags": {"azd-env-name": environment},
            "properties": {"provisioningState": "Succeeded"},
        })
        azure.deleted.append(azure.account(environment))
    original_groups, original_deleted = deepcopy(azure.groups), deepcopy(azure.deleted)
    try:
        azure.invoke(environment_override="ci-123")
    except RuntimeError:
        pass
    else:
        raise AssertionError("An undelimited legacy environment must be refused.")
    azure.verify(original_groups, original_deleted)
    assert not azure.downs and not azure.deleted_groups
    print("PASS: legacy ci-123 cleanup is refused before any deletion or purge.")
    assert WORKFLOW.index("scripts/ci-azure-command.py initialize") < WORKFLOW.index(
        "scripts/ci-azure-command.py deploy")
    uploads = re.findall(r"^          operation: (upload-[a-z]+)$", WORKFLOW, re.MULTILINE)
    assert len(uploads) == 3 and set(uploads) == {"upload-smoke", "upload-pre", "upload-failure"}
    wrapper = (ROOT / "scripts/ci-azure-command.py").read_text()
    assert 'script("ci-cleanup.py"), "--before-deploy"' in wrapper
    assert '["azd", "up", "--environment"' in wrapper
    assert '"INPUT_PATH": f"ci-diagnostics/{kinds[operation]}.log"' in wrapper
    for path in ("cleanup only", "all jobs", "failed jobs after deploy failure"):
        azure = Azure()
        unrelated_groups = deepcopy({name: group for name, group in azure.groups.items()
                                     if name not in {"rg-ci-123-run", "rg-ci-123-run-1", "rg-ci-123-run-2"}})
        unrelated_deleted = deepcopy([azure.deleted[1]])
        if path == "failed jobs after deploy failure":
            azure.deployments[0]["properties"]["provisioningState"] = "Failed"
        if path != "cleanup only":
            azure.invoke(before_deploy=True)
            azure.verify(unrelated_groups, unrelated_deleted)
            assert azure.selected == "ci-123-run"
            # A fresh deployment, including a partial failed one, reuses the same run name.
            azure.groups["rg-ci-123-run"] = {
                "name": "rg-ci-123-run", "tags": {"azd-env-name": "ci-123-run"}}
        azure.invoke()
        azure.verify(unrelated_groups, unrelated_deleted)
        assert {"rg-ci-123-run", "rg-ci-123-run-1", "rg-ci-123-run-2"}.issubset(azure.deleted_groups)
        azure.invoke()
        azure.verify(unrelated_groups, unrelated_deleted)
        print(f"PASS: {path}; all attempts removed, unrelated resources preserved, retry idempotent.")
    azure = Azure()
    azure.groups.clear()
    azure.deployments.clear()
    azure.deleted.clear()
    azure.invoke()
    assert not azure.groups and not azure.deleted
    assert not azure.downs and not azure.contexts
    print("PASS: environment never existed; cleanup returns normally (CLI exit 0), without deletion.")
    print("PASS: artifact uploads contain only smoke-check, deploy-failures and pre-destroy output.")
    for directory_success in (True, False):
        azure = Azure()
        try:
            azure.invoke(foundry_success=False, directory_success=directory_success)
        except RuntimeError:
            assert {"rg-ci-123-run", "rg-ci-123-run-1", "rg-ci-123-run-2"}.issubset(azure.deleted_groups)
            assert azure.events[0] == "foundry" and azure.events[-1] == "directory"
        else:
            raise AssertionError("A Foundry deletion failure must remain red even after empty Graph reads.")
    print("PASS: failed Foundry attempt and directory verification cannot skip Azure destruction.")
    directory_checks()


def directory_checks():
    owner, other, key = (str(UUID(int=n)) for n in (1, 2, 3))
    claims = {"tid": "synthetic-tenant", "appid": "synthetic-client", "oid": owner}
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    token = "header." + encoded + ".signature"
    values = {"AZURE_TENANT_ID": claims["tid"], "AZURE_CLIENT_ID": claims["appid"]}
    identity_path = "servicePrincipals/microsoft.graph.agentIdentity"
    blueprint_path = "applications/microsoft.graph.agentIdentityBlueprint"

    def invoke(record=None, object_owner=owner, malformed=False, late=False, page=None, cached=False):
        requests = []
        output = io.StringIO()

        def request(url, *args, **kwargs):
            path = url.removeprefix(CLEANUP.GRAPH)
            requests.append(path)
            if "/owners?" in path:
                return {"value": [{"id": object_owner}]}
            if path.startswith("directory/deletedItems/"):
                return {"value": []}
            if path.startswith(identity_path):
                if malformed:
                    return {"value": None}
                if page and "$skiptoken" not in path:
                    return {"value": [], "@odata.nextLink": page}
                visible = record if not late or sum(
                    r.startswith(identity_path) for r in requests) > 1 else None
                return {"value": [visible] if visible else []}
            if path.startswith(blueprint_path):
                return {"value": []}
            raise AssertionError("Unexpected synthetic Graph request.")

        with patch.dict(os.environ, values), \
                patch.object(CLEANUP.PrivateCalls, "cli", return_value=token) as cli, \
                patch.object(CLEANUP.PrivateCalls, "request", side_effect=request), \
                redirect_stdout(output):
            result = CLEANUP.verify_directory(
                "123", CLEANUP.time.monotonic() + 120, token=token if cached else None)
            if cached:
                cli.assert_not_called()
        text = output.getvalue()
        assert key not in text and owner not in text and token not in text
        assert "ai-ci-" not in text and "https:" not in text
        return result, text, requests

    record = {"id": key, "displayName": "ai-ci-123-run-synthetic"}
    assert not invoke(record)[0]
    assert not invoke({**record, "displayName": "ai-ci-123-run-2-synthetic"})[0]
    assert invoke(record, object_owner=other)[0]
    assert invoke({**record, "displayName": "ai-ci-1234-run-synthetic"})[0]
    assert invoke({**record, "displayName": "ai-ci-1230-run-synthetic"})[0]
    assert not invoke(malformed=True)[0]
    assert not invoke(record, late=True)[0]
    assert not invoke(record, page="https://invalid.example/steal")[0]
    assert not invoke({**record, "future": {"private": "unrecognized"}})[0]
    assert not invoke({**record, "displayName": "ai-ci-123-%73ynthetic"})[0]
    assert invoke(page=CLEANUP.GRAPH + identity_path + "?$skiptoken=next")[0]
    assert invoke(cached=True)[0]
    print("PASS: directory selection verifies owner and run; malformed/late/paginated reads fail safely.")

    output = io.StringIO()
    error = subprocess.TimeoutExpired(["private-token"], 20, output="private-response")
    with patch.object(CLEANUP.subprocess, "run", side_effect=error), redirect_stdout(output):
        assert not CLEANUP.cleanup_foundry({"ci-123-run"}, "synthetic", CLEANUP.time.monotonic() + 20)
    assert "private-token" not in output.getvalue() and "private-response" not in output.getvalue()
    assert '"category": "timeout"' in output.getvalue()
    with patch.object(CLEANUP.subprocess, "run") as process, redirect_stdout(io.StringIO()):
        assert not CLEANUP.cleanup_foundry({"ci-123-run"}, "synthetic", CLEANUP.time.monotonic() - 1)
        process.assert_not_called()
    commands = []

    def foundry_command(args, **kwargs):
        commands.append(args)
        assert 0 < kwargs["timeout"] <= 20
        if args[1:3] == ["group", "exists"]:
            value = True
        elif args[1:3] == ["group", "show"]:
            value = {"tags": {"azd-env-name": "ci-123-run"}}
        elif args[1] == "rest":
            target = CLEANUP.urllib.parse.urlsplit(args[args.index("--url") + 1])
            assert target.scheme == "https"
            account = Azure().account("ci-123-run")
            if target.hostname == "management.azure.com":
                assert args[args.index("--method") + 1] == "GET"
                if target.path.endswith("/accounts"):
                    value = {"value": [account]}
                else:
                    assert target.path == account["id"] + "/projects"
                    value = {"value": [{"id": account["id"] + "/projects/front-door-project",
                                        "name": "front-door-project",
                                        "type": "Microsoft.CognitiveServices/accounts/projects",
                                        "tags": {"azd-env-name": "ci-123-run"}}]}
            elif args[args.index("--method") + 1] == "GET":
                assert target.hostname.split(".")[0] == "ai-ci-123-run-synthetic"
                assert target.path == "/api/projects/front-door-project/agents"
                value = agent_page(["customer-care-agent", "supply-chain-agent"])
            else:
                assert args[args.index("--method") + 1] == "DELETE"
                assert target.path.startswith("/api/projects/front-door-project/agents/")
                value = {}
        else:
            raise AssertionError("Unexpected synthetic Foundry operation.")
        return subprocess.CompletedProcess(args, 0, json.dumps(value), "")

    with patch.object(CLEANUP.subprocess, "run", side_effect=foundry_command), \
            redirect_stdout(io.StringIO()):
        assert CLEANUP.cleanup_foundry({"ci-123-run"}, "synthetic", CLEANUP.time.monotonic() + 20)
    assert sum(args[1] == "rest" and args[args.index("--method") + 1] == "DELETE"
               for args in commands) == 2
    print("PASS: Foundry deadline clips every call and private subprocess errors never reach output.")


def checked_main():
    with SANDBOX.no_io():
        main()


if __name__ == "__main__":
    from public_output import quiet_check
    quiet_check(checked_main)
