#!/usr/bin/env python3.12
"""Print the selected azd environment's latest provisioning failures.

Run from the environment's checkout. Read-only; requires azd and signed-in az.
Exit codes: 0 = no failed operations, 1 = failed operations, 2 = diagnostics
unavailable (including no provisioning), 3 = provisioning still in progress.
Only provisioning is covered, not image builds or application revision errors.
"""

import argparse
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import time
from datetime import datetime


GUID = re.compile(r"(?i)[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
COMPACT_GUID = re.compile(r"(?i)[0-9a-f]{32,}")
EMAIL = re.compile(r"(?i)[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9._-]+")
DEPLOYMENT_ID = re.compile(
    r"^/subscriptions/([^/]+)(?:/resourceGroups/([^/]+))?"
    r"/providers/Microsoft.Resources/deployments/([^/]+)$",
    re.IGNORECASE,
)
SCHEMA = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-schema.py")))
READ = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-read.py")))
JSON_OUTPUT = False


class DiagnosticError(Exception):
    """The available evidence cannot establish the provisioning result."""


def emit(message):
    message = GUID.sub("[redacted ID]", str(message))
    message = COMPACT_GUID.sub("[redacted ID]", message)
    message = EMAIL.sub("[redacted address]", message)
    print(SCHEMA["encode"]("deployment", {"message": message}) if JSON_OUTPUT else message)


def command(args, deadline=None):
    remaining = 20 if deadline is None else min(20, deadline - time.monotonic())
    if remaining <= 0:
        raise DiagnosticError("Provisioning diagnostic read budget exhausted.")
    try:
        result = READ["read"](args, deadline if deadline is not None else time.monotonic() + 45)
    except subprocess.TimeoutExpired:
        raise DiagnosticError("Provisioning diagnostic read timed out.") from None
    except OSError:
        raise DiagnosticError(f"Could not start {args[0]}; check that it is installed.") from None
    if result.returncode:
        raise DiagnosticError(f"{args[0]} could not read diagnostic data.")
    return result.stdout


def provisioning_time(deployment):
    timestamp = (deployment.get("properties") or {}).get("timestamp")
    try:
        instant = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        raise DiagnosticError("Cannot determine latest provisioning: invalid timestamp.") from None
    if instant.tzinfo is None:
        raise DiagnosticError("Cannot determine latest provisioning: timestamp lacks a timezone.")
    return instant


class Diagnostics:
    def __init__(self, values, deadline=None):
        self.values = values
        self.deadline = deadline if deadline is not None else time.monotonic() + 45
        self.subscription = values["AZURE_SUBSCRIPTION_ID"]
        self.deployments = []
        self.failures = []
        self.pending = False
        self.visited = set()
        self.principals = None
        self.assignments = None

    def az(self, *args):
        if args[:2] == ("role", "assignment"):
            query = "[].{id:id,name:name,principalId:principalId}"
        elif args[:2] == ("identity", "list"):
            query = "[].{name:name,principalId:principalId}"
        elif args[:2] == ("resource", "show"):
            query = "{id:id,identity:{principalId:identity.principalId}}"
        elif args[:2] == ("deployment", "operation"):
            query = "[].{properties:{provisioningState:properties.provisioningState," \
                    "provisioningOperation:properties.provisioningOperation,statusCode:properties.statusCode," \
                    "statusMessage:properties.statusMessage,targetResource:{" \
                    "id:properties.targetResource.id,resourceType:properties.targetResource.resourceType," \
                    "resourceName:properties.targetResource.resourceName}}}"
        else:
            query = "{id:id,tags:tags,properties:{timestamp:properties.timestamp," \
                    "provisioningState:properties.provisioningState,parameters:{" \
                    "principalId:properties.parameters.principalId," \
                    "demoUserPrincipalId:properties.parameters.demoUserPrincipalId}}}"
            if "list" in args[:4]:
                query = "[]." + query
        output = command([
            "az", *args, "--subscription", self.subscription,
            "--output", "json", "--only-show-errors", "--query", query,
        ], self.deadline)
        try:
            value = SCHEMA["load_response"](output)
            if args[:2] == ("role", "assignment"):
                required = {"id": str, "name": str, "principalId": str}
            elif args[:2] == ("identity", "list"):
                required = {"name": str, "principalId": str}
            elif args[:2] == ("resource", "show"):
                required = {"id": str}
            elif args[:2] == ("deployment", "operation"):
                required = {"properties": dict}
            else:
                required = {"id": str, "properties": dict}
            if "list" in args[:4]:
                return SCHEMA["resource_objects"](value, required)
            return SCHEMA["resource_objects"]([value], required)[0]
        except ValueError:
            raise DiagnosticError("az returned invalid JSON diagnostic data.") from None

    def walk(self, deployment):
        state = SCHEMA["provisioning_state"]((deployment.get("properties") or {}).get("provisioningState"))
        self.pending |= state not in SCHEMA["PROVISIONING_COMPLETE"]
        resource_id = SCHEMA["text"](deployment.get("id"))
        if resource_id.lower() in self.visited:
            return
        self.visited.add(resource_id.lower())
        match = DEPLOYMENT_ID.fullmatch(resource_id)
        if not match or match[1].lower() != self.subscription.lower():
            raise DiagnosticError("Cannot determine the nested deployment's scope.")
        group, name = match[2], match[3]
        scope = "group" if group else "sub"
        options = ["--resource-group", group] if group else []
        self.deployments.append(deployment)
        operations = SCHEMA["provisioning_operations"](
            self.az("deployment", "operation", scope, "list", *options, "--name", name))
        for operation in operations:
            properties = operation["properties"]
            state = properties["provisioningState"]
            self.pending |= state not in SCHEMA["PROVISIONING_COMPLETE"]
            target = properties["targetResource"]
            if state == "failed":
                self.failures.append(properties)
            child_id = target.get("id", "")
            if target.get("resourceType", "").lower() == "microsoft.resources/deployments":
                child = DEPLOYMENT_ID.fullmatch(child_id)
                if not child or child[1].lower() != self.subscription.lower():
                    raise DiagnosticError("Cannot determine the nested deployment's scope.")
                child_scope = "group" if child[2] else "sub"
                child_options = ["--resource-group", child[2]] if child[2] else []
                self.walk(self.az("deployment", child_scope, "show", *child_options,
                                  "--name", child[3]))

    def holder(self, target):
        if self.assignments is None:
            self.assignments = self.az(
                "role", "assignment", "list", "--all", "--fill-principal-name", "false",
                "--fill-role-definition-name", "false",
            )
        assignment = next(
            (item for item in self.assignments
             if item.get("id", "").lower() == target.get("id", "").lower()
             or item.get("name", "").lower() == target.get("resourceName", "").split("/")[-1].lower()),
            None,
        )
        if not assignment or not assignment.get("principalId"):
            return "unavailable (the existing assignment was not found)"
        if self.principals is None:
            self.principals = {}

            def remember(principal, role):
                if principal:
                    self.principals.setdefault(principal.lower(), role)

            # Deployment parameters identify the actual deployer, not today's az account.
            for deployment in self.deployments:
                parameters = (deployment.get("properties") or {}).get("parameters") or {}
                for key, role in (("principalId", "deployer"), ("demoUserPrincipalId", "demo user")):
                    remember((parameters.get(key) or {}).get("value"), role)
            for key, role in (("AZURE_PRINCIPAL_ID", "deployer"),
                              ("DEMO_USER_PRINCIPAL_ID", "demo user")):
                remember(self.values.get(key), role)
            group = self.values.get("AZURE_RESOURCE_GROUP")
            environment = self.values["AZURE_ENV_NAME"]
            if group:
                identities = self.az("identity", "list", "--resource-group", group)
                roles = {
                    f"id-{environment}-a2a-agent": "Logistics agent identity",
                    f"id-{environment}-mcp-server": "Order tools identity",
                }
                for identity in identities:
                    if identity.get("name") in roles:
                        remember(identity.get("principalId"), roles[identity["name"]])
                account = self.values.get("AZURE_AI_ACCOUNT_NAME")
                project = self.values.get("AZURE_AI_PROJECT_NAME")
                if account and project:
                    project_id = (
                        f"/subscriptions/{self.subscription}/resourceGroups/{group}"
                        f"/providers/Microsoft.CognitiveServices/accounts/{account}/projects/{project}"
                    )
                    resource = self.az("resource", "show", "--ids", project_id,
                                       "--api-version", "2025-06-01")
                    remember((resource.get("identity") or {}).get("principalId"),
                             "Foundry project identity")
        return self.principals.get(assignment["principalId"].lower(), "another principal")

    def report(self):
        deployments = [
            item for item in self.az("deployment", "sub", "list")
            if (item.get("tags") or {}).get("azd-env-name") == self.values["AZURE_ENV_NAME"]
            and (item.get("tags") or {}).get("azd-deploy-reason", "").lower() != "down"
        ]
        if not deployments:
            raise DiagnosticError("No provisioning found for the selected environment.")
        latest = max(deployments, key=provisioning_time)
        state = SCHEMA["provisioning_state"]((latest.get("properties") or {}).get("provisioningState"))
        if state not in SCHEMA["PROVISIONING_COMPLETE"]:
            emit("Latest provisioning is still in progress; rerun after it finishes.")
            return 3
        self.walk(latest)
        if not self.failures:
            if self.pending:
                emit("Provisioning operations are still in progress; capture is incomplete.")
                return 3
            emit("No failed operations in the selected environment's latest provisioning.")
            return 0
        for properties in self.failures:
            target = properties.get("targetResource") or {}
            message = properties.get("statusMessage")
            resource_type = target.get("resourceType") or "Unknown resource type"
            emit(resource_type if JSON_OUTPUT else
                 f"{resource_type} {target.get('resourceName') or 'unknown resource name'}")
            print_error(message, properties.get("statusCode") or "Unknown error")
            if target.get("resourceType", "").lower() == "microsoft.authorization/roleassignments":
                emit(f"  Existing assignment holder: {self.holder(target)}")
        return 3 if self.pending else 1


def print_error(error, fallback):
    if error is not None:
        SCHEMA["deployment_error"](error)
    if isinstance(error, dict):
        if "error" in error:
            print_error(error["error"], fallback)
        else:
            emit(f"  {error.get('code') or fallback}: "
                 f"{error.get('message') or 'No error message recorded.'}")
        details = error.get("details") or []
        if not isinstance(details, list):
            details = [details]
        for detail in details:
            print_error(detail, fallback)
    elif isinstance(error, list):
        for detail in error:
            print_error(detail, fallback)
    else:
        emit(f"  {fallback}: {error or 'No error message recorded.'}")


def main(argv=None):
    global JSON_OUTPUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", dest="json_output")
    JSON_OUTPUT = parser.parse_args(argv).json_output
    try:
        deadline = time.monotonic() + 45
        values = {}
        for line in command(["azd", "env", "get-values"], deadline).splitlines():
            key, separator, value = line.partition("=")
            if separator:
                parsed = shlex.split(value)
                values[key.strip()] = parsed[0] if parsed else ""
        if not values.get("AZURE_ENV_NAME") or not values.get("AZURE_SUBSCRIPTION_ID"):
            raise DiagnosticError("Selected environment lacks its name or subscription setting.")
        return Diagnostics(values, deadline).report()
    except (DiagnosticError, ValueError, TypeError, AttributeError, KeyError,
            UnicodeError, RecursionError, OverflowError) as error:
        print(f"Provisioning diagnostics failed: {error}", file=sys.stderr)
        emit("Diagnostics unavailable: response could not be validated or read." if JSON_OUTPUT
             else f"Diagnostics unavailable: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
