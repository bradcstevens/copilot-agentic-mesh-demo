"""Capture bounded, read-only diagnostics privately; publish only through ci-artifacts.py."""

from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time


SCHEMA = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-schema.py")))
READ = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-read.py")))


class Capture:
    def __init__(self, subscription):
        self.subscription = subscription
        self.deadline = time.monotonic() + 150
        self.failures = 0

    def emit(self, text):
        print(SCHEMA["encode"]("capture", {"message": text}), flush=True)

    def logs(self, source, output):
        try:
            if len(output.encode("utf-8")) > SCHEMA["MAX_SOURCE_BYTES"]:
                raise ValueError("Diagnostic source exceeds its limit.")
            records = [
                SCHEMA["encode"](source, SCHEMA["load_json"](line))
                for line in output.splitlines() if line.strip()
            ]
            if not records:
                raise ValueError("Empty log response.")
        except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError) as error:
            print(f"{source} response validation failed: {error}", file=sys.stderr)
            self.fail(source, "unrecognized or oversized log response")
            return
        for line in records:
            print(line, flush=True)

    def fail(self, title, error):
        self.failures += 1
        self.emit(f"CAPTURE FAILED: {title}: {error}")

    def run(self, title, command, emit=False, source=None):
        if emit:
            self.emit(title)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.fail(title, "overall diagnostic time budget exhausted")
            return None
        try:
            result = READ["read"](command, self.deadline, reject_stderr=emit)
        except subprocess.TimeoutExpired as error:
            if emit and error.stdout:
                partial = error.stdout
                self.logs(source, partial.decode(errors="replace") if isinstance(partial, bytes) else partial)
            self.fail(title, "read-only command timed out")
            return None
        except (OSError, UnicodeError):
            self.fail(title, "read-only command could not be read")
            return None
        if emit and result.stdout.strip():
            self.logs(source, result.stdout)
        elif emit and not result.returncode:
            self.logs(source, result.stdout)
        if emit and result.stderr and not result.returncode:
            self.fail(title, "unexpected diagnostic command error output")
        if result.returncode:
            self.fail(title, f"read-only command exited {result.returncode}")
            return None
        return result.stdout

    def az(self, title, *args, emit=False):
        command = ["az", *args, "--subscription", self.subscription, "--only-show-errors"]
        if args[:3] != ("containerapp", "logs", "show"):
            command += ["--output", "json"]
            query = {
                ("group", "list"): "[].{name:name,tags:tags}",
                ("cognitiveservices", "account", "list"): "[].{name:name,id:id,tags:tags}",
                ("cognitiveservices", "account", "deployment", "list"):
                    "[].{name:name,sku:{capacity:sku.capacity}}",
                ("monitor", "metrics", "list"):
                    "{value:value[].{name:{value:name.value},errorCode:errorCode,"
                    "timeseries:timeseries[].{metadatavalues:metadatavalues[]."
                    "{name:{value:name.value},value:value},data:data[].{timeStamp:timeStamp,total:total}}}}",
            }
            projection = next((value for prefix, value in query.items() if args[:len(prefix)] == prefix), None)
            if projection:
                command += ["--query", projection]
        source = args[args.index("--type") + 1] if emit and "--type" in args else None
        return self.run(title, command, emit, source)

    def consoles(self, label, group, app):
        properties = app["properties"]
        revision = properties.get("latestRevisionName")
        if "latestRevisionName" not in properties or not isinstance(revision, (str, type(None))):
            self.fail(f"{label} revision discovery", "invalid revision response")
            return []
        if not revision:
            return []
        if not re.fullmatch(re.escape(app["name"]) + r"--[a-z0-9-]+", revision):
            self.fail(f"{label} revision discovery", "revision is outside the selected application")
            return []
        replicas = self.parse(f"{label} replica discovery", self.az(
            f"{label} replica discovery", "containerapp", "replica", "list",
            "--resource-group", group, "--name", app["name"], "--revision", revision,
        ), {"id": str, "name": str, "properties": dict})
        sources = []
        for replica in replicas or []:
            expected = (f"/subscriptions/{self.subscription}/resourceGroups/{group}/providers/"
                        f"Microsoft.App/containerApps/{app['name']}/revisions/{revision}/"
                        f"replicas/{replica['name']}")
            state = replica["properties"]
            containers = state.get("containers")
            if (not re.fullmatch(re.escape(revision) + r"-[a-z0-9-]+", replica["name"])
                    or replica["id"].casefold() != expected.casefold()
                    or not isinstance(state.get("runningState"), str) or not isinstance(containers, list)):
                self.fail(f"{label} replica discovery", "invalid replica response")
                return []
            for container in containers:
                if (not isinstance(container, dict) or not isinstance(container.get("name"), str)
                        or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", container["name"])
                        or type(container.get("ready")) is not bool
                        or type(container.get("started")) is not bool
                        or not isinstance(container.get("runningState"), str)):
                    self.fail(f"{label} replica discovery", "invalid container response")
                    return []
                if (state["runningState"] == "Running" and container["runningState"] == "Running"
                        and container["ready"] and container["started"]):
                    sources.append((revision, replica["name"], container["name"]))
        return sources

    def parse(self, title, output, resource_fields=None):
        if output is None:
            return None
        try:
            value = SCHEMA["load_response"](output)
            if resource_fields is not None:
                return SCHEMA["resource_objects"](value, resource_fields)
            if not isinstance(value, dict):
                raise ValueError("Expected a diagnostic response object.")
            return value
        except (ValueError, UnicodeError, RecursionError, OverflowError) as error:
            print(f"{title} response validation failed: {error}", file=sys.stderr)
            self.fail(title, "invalid JSON response")
            return None


def metric_record(name, aggregation, bucket, value):
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        return False
    try:
        timestamp = datetime.fromisoformat(bucket.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return False
        output = SCHEMA["encode"]("metric", {"metric": name, "aggregation": aggregation,
                                            "time_bucket": timestamp.isoformat(), "value": value})
    except (AttributeError, TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        return False
    print(output, flush=True)
    return True


def emit_metrics(capture, title, result, names, require_status=False):
    def field(container, key, kind):
        if not isinstance(container, dict) or not isinstance(container.get(key), kind):
            raise ValueError
        return container[key]

    try:
        SCHEMA["metric_response"](result)
        seen = set()
        for metric in field(result, "value", list):
            name = field(field(metric, "name", dict), "value", str)
            if name not in names or name in seen or metric.get("errorCode") not in (None, "Success"):
                raise ValueError
            seen.add(name)
            for series in field(metric, "timeseries", list):
                statuses = []
                for item in field(series, "metadatavalues", list):
                    dimension = field(field(item, "name", dict), "value", str)
                    value = field(item, "value", str)
                    if dimension.casefold() == "statuscode":
                        if not re.fullmatch(r"[1-5][0-9]{2}", value):
                            raise ValueError
                        statuses.append(value)
                if len(statuses) > 1 or (require_status and not statuses):
                    raise ValueError
                label = name + (f".HTTP{statuses[0]}" if statuses else "")
                for bucket in field(series, "data", list):
                    timestamp = field(bucket, "timeStamp", str)
                    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        raise ValueError
                    # Azure omits Total (or returns null) for unpopulated time buckets.
                    if bucket.get("total") is None:
                        continue
                    if not metric_record(label, "Total", timestamp, bucket["total"]):
                        raise ValueError
        if seen != set(names):
            raise ValueError
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        capture.fail(title, "unrecognized metric response or rejected query")


def main():
    run = os.environ["GITHUB_RUN_ID"]
    environment = f"ci-{run}-run"
    if not re.fullmatch(r"[0-9]+", run) or os.environ["AZURE_ENV_NAME"] != environment:
        print(SCHEMA["encode"]("capture", {
            "message": "CAPTURE FAILED: refusing diagnostics outside this run's environment.",
        }), flush=True)
        return 1
    capture = Capture(os.environ["AZURE_SUBSCRIPTION_ID"])
    metadata = capture.parse("run window", capture.run("run window", [
        "gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run}",
        "--jq", "{created_at: .created_at}",
    ]))
    start = None
    try:
        start = datetime.fromisoformat(metadata["created_at"].replace("Z", "+00:00"))
        if start.tzinfo is None:
            raise ValueError("run creation time lacks a timezone")
        start = start.isoformat()
    except (KeyError, TypeError, ValueError):
        capture.fail("run window", "run creation time is unavailable; metrics cannot be scoped safely")
    end = datetime.now(timezone.utc).isoformat()
    capture.emit(f"Diagnostic run window: {start or 'unavailable'} through {end}")
    capture.emit("Metrics can lag ingestion; an empty series does not prove that no throttling occurred.")

    owned = re.compile(rf"ci-{run}-run(?:-[0-9]+)?")
    groups = capture.parse("resource-group discovery", capture.az(
        "resource-group discovery", "group", "list",
    ), {"name": str})
    targets = [
        group for group in groups or []
        if owned.fullmatch((group.get("tags") or {}).get("azd-env-name", ""))
        and group["name"] == f"rg-{group['tags']['azd-env-name']}"
    ]
    if not targets:
        capture.emit("No run-owned resource group exists; app and model diagnostics are not applicable.")
    for group in targets:
        name = group["name"]
        environment = group["tags"]["azd-env-name"]
        capture.emit(f"Environment {environment}")
        apps = capture.parse("container discovery", capture.az(
            "container discovery", "containerapp", "list", "--resource-group", name,
        ), {"name": str, "properties": dict})
        accounts = capture.parse("model account discovery", capture.az(
            "model account discovery", "cognitiveservices", "account", "list",
            "--resource-group", name,
        ), {"name": str, "id": str})
        accounts = [account for account in accounts or []
                    if account["name"].startswith(f"ai-{environment}-")
                    and (account.get("tags") or {}).get("azd-env-name") == environment]
        for service, label in (("a2a-agent", "Logistics agent"), ("mcp-server", "Order tools")):
            app = next((app for app in apps or []
                        if app["name"] == f"ca-{environment}-{service}"
                        and (app.get("tags") or {}).get("azd-env-name") == environment), None)
            if app is None:
                capture.emit(f"{label} is not present in the run-owned group.")
                continue
            sources = capture.consoles(label, name, app)
            if not sources:
                capture.emit(f"{label} has no discovered ready running console source; system logs follow.")
            for revision, replica, container in sources:
                capture.az(f"{label} console logs (latest revision, tail 300)",
                           "containerapp", "logs", "show", "--resource-group", name,
                           "--name", app["name"], "--type", "console", "--tail", "300",
                           "--revision", revision, "--replica", replica, "--container", container,
                           "--format", "json", emit=True)
            capture.az(f"{label} system logs (tail 300)", "containerapp", "logs", "show",
                       "--resource-group", name, "--name", app["name"], "--type", "system",
                       "--tail", "300", "--format", "json", emit=True)

        if not accounts:
            capture.emit("No run-owned model account is present.")
        for account in accounts:
            deployments = capture.parse("model deployment discovery", capture.az(
                "model deployment discovery", "cognitiveservices", "account", "deployment", "list",
                "--resource-group", name, "--name", account["name"],
            ), {"name": str})
            for deployment in deployments or []:
                if deployment["name"] != "gpt-5-mini":
                    continue
                if not metric_record("ModelCapacity", "Allocation", end,
                                     (deployment.get("sku") or {}).get("capacity")):
                    capture.fail("model capacity", "invalid numeric allocation")
                if start is None:
                    continue
                model_filter = "ModelDeploymentName eq 'gpt-5-mini'"
                queries = [
                    ("Total model requests", ["AzureOpenAIRequests"], model_filter),
                    ("Requests by status, including 429", ["AzureOpenAIRequests"],
                     model_filter + " and StatusCode eq '*'"),
                    ("Explicit 429 request series", ["AzureOpenAIRequests"],
                     model_filter + " and StatusCode eq '429'"),
                    ("Model input/output token usage", ["ProcessedPromptTokens", "GeneratedTokens"],
                     model_filter),
                ]
                for title, metrics, query in queries:
                    result = capture.parse(title, capture.az(
                        title, "monitor", "metrics", "list", "--resource", account["id"],
                        "--namespace", "Microsoft.CognitiveServices/accounts",
                        "--metrics", *metrics, "--aggregation", "Total", "--interval", "PT1M",
                        "--start-time", start, "--end-time", end,
                        "--filter", query, "--top", "1000",
                    ))
                    emit_metrics(capture, title, result, metrics,
                                 require_status="StatusCode eq" in query)
    capture.emit(f"Pre-destroy diagnostic reads failed: {capture.failures}")
    return 1 if capture.failures else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, TypeError, AttributeError, ValueError, OSError, RecursionError, OverflowError):
        print(SCHEMA["encode"]("capture", {
            "message": "CAPTURE FAILED: unrecognized or unavailable diagnostic data.",
        }), flush=True)
        sys.exit(1)
