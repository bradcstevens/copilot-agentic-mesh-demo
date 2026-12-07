#!/usr/bin/env python3.12
"""Check CI diagnostic and capacity boundaries without contacting Azure."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import types
from textwrap import dedent
from unittest.mock import patch
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
ADDRESSES = json.loads((ROOT / ".github/fixtures/ci-diagnostic-addresses.json").read_text())
ADDRESS_SAMPLES = [context.replace("<address>", address["value"])
                   for address in ADDRESSES["addresses"] for context in ADDRESSES["contexts"]]


def check_workflow():
    workflow = (ROOT / ".github/workflows/deploy-destroy.yml").read_text()
    cleanup = workflow.split("\n  cleanup:\n", 1)[1]
    assert re.search(r"^    if: \$\{\{ always\(\) \}\}$", cleanup, re.MULTILINE)
    steps = re.split(r"^      - ", cleanup, flags=re.MULTILINE)[1:]
    capture = next(step for step in steps if "\n        id: pre_destroy\n" in step)
    redact = next(step for step in steps if "\n        id: redact_cleanup\n" in step)
    upload = next(step for step in steps if "\n        id: pre_destroy_upload\n" in step)
    destroy = next(step for step in steps if "\n        id: destroy\n" in step)
    report = next(step for step in steps if step.startswith("name: Report cleanup result\n"))
    budgets = []
    for step in steps:
        timeout = re.search(r"^        timeout-minutes: ([0-9]+)$", step, re.MULTILINE)
        assert timeout, "Every cleanup step needs an explicit bounded timeout."
        assert int(timeout[1]) > 0
        budgets.append(int(timeout[1]))
    job_timeout = int(re.search(r"^    timeout-minutes: ([0-9]+)$", cleanup, re.MULTILINE)[1])
    assert budgets[steps.index(destroy)] >= 60, "Preserve the full destruction allowance."
    assert sum(budgets) + 10 <= job_timeout, "Reserve ten minutes for action hooks and runner overhead."
    assert steps.index(capture) < steps.index(redact) < steps.index(upload) < steps.index(destroy)
    for step in (capture, redact, upload, destroy):
        assert "\n        if: ${{ always() }}\n" in step
    for step in (capture, redact, upload):
        assert "\n        continue-on-error: true\n" in step
        assert "\n        timeout-minutes:" in step
    wrapper = (ROOT / "scripts/ci-azure-command.py").read_text()
    assert "scripts/ci-azure-command.py diagnostics" in capture
    assert 'script("ci-diagnostics.py")' in wrapper and 'output="pre-destroy.log"' in wrapper
    for step in steps:
        if "scripts/ci-diagnostics.py" in step or "scripts/deploy-failures.py" in step:
            assert "2>&1" not in step, "Private failure stderr must never enter an artifact."
    assert "scripts/ci-azure-command.py publish-cleanup" in redact
    assert '("deploy-failures", "pre-destroy")' in wrapper
    assert "operation: upload-pre" in upload
    assert steps.index(destroy) < steps.index(report)
    assert "\n        if: ${{ always() }}\n" in report
    assert "continue-on-error:" not in report
    script = report.split("        run: ", 1)[1].strip()
    for failed in (None, "PROVISIONING_RESULT", "CAPTURE_RESULT", "CAPTURE_UPLOAD_RESULT", "REDACTION_RESULT"):
        for outcome in ("failure", "cancelled", "skipped"):
            env = {**os.environ, "GITHUB_STEP_SUMMARY": os.devnull,
                   "AZURE_ENV_NAME": "synthetic", "CLEANUP_RESULT": "success",
                   "CAPTURE_RESULT": "success", "CAPTURE_UPLOAD_RESULT": "success",
                   "REDACTION_RESULT": "success", "PROVISIONING_RESULT": "success"}
            if failed:
                env[failed] = outcome
            result = subprocess.run(["bash", "-e", "-c", script], env=env,
                                    capture_output=True, text=True, check=False)
            assert result.returncode == (1 if failed else 0), (failed, outcome)
            if failed:
                assert "azure report: failure" in result.stdout
    deploy = workflow.split("\n  deploy:\n", 1)[1].split("\n  cleanup:\n", 1)[0]
    assert deploy.index("scripts/ci-azure-command.py prepare") < deploy.index(
        "scripts/ci-azure-command.py authenticate")
    assert deploy.index("scripts/ci-azure-command.py publish-smoke") < deploy.index(
        "uses: ./.github/actions/quiet-azure-upload")
    assert not re.search(r"(?:>|tee )\s*ci-diagnostics/", workflow)
    print("PASS: diagnostic failures fail the report only after unconditional destruction; input validates first.")


def check_capacity():
    cases = [
        ("workflow_dispatch", "1", True),
        ("workflow_dispatch", "20", True),
        ("workflow_dispatch", "100", True),
        ("workflow_dispatch", "0", False),
        ("workflow_dispatch", "101", False),
        ("workflow_dispatch", "-1", False),
        ("workflow_dispatch", "1.5", False),
        ("workflow_dispatch", "", False),
        ("workflow_dispatch", "1\nUNEXPECTED=value", False),
        ("push", "ignored", True),
    ]
    for event, value, valid in cases:
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/ci-capacity.py")],
            env={**os.environ, "GITHUB_EVENT_NAME": event,
                 "REQUESTED_MODEL_CAPACITY": value, "AZURE_AI_MODEL_CAPACITY": "1"},
            capture_output=True, text=True, check=False,
        )
        assert (result.returncode == 0) == valid, (event, value, result.stderr)
        expected = value if event == "workflow_dispatch" else "1"
        assert result.stdout == (f"AZURE_AI_MODEL_CAPACITY={expected}\n" if valid else "")
    print("PASS: capacity input accepts only integers 1–100; pushes use the CI default.")


def check_metrics():
    module = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    diagnostics = importlib.util.module_from_spec(module)
    module.loader.exec_module(diagnostics)
    response = {"value": [{
        "name": {"value": "AzureOpenAIRequests"}, "errorCode": "Success",
        "timeseries": [{
            "metadatavalues": [
                {"name": {"value": "modeldeploymentname", "localizedValue": "modeldeploymentname"},
                 "value": "synthetic-model"},
                {"name": {"value": "statuscode", "localizedValue": "statuscode"}, "value": "429"},
            ],
            "data": [{"timeStamp": "2026-01-01T00:00:00Z", "total": 3}],
        }],
    }]}
    capture = diagnostics.Capture("synthetic")
    output = io.StringIO()
    with redirect_stdout(output):
        diagnostics.emit_metrics(capture, "status requests", response, ["AzureOpenAIRequests"])
    assert capture.failures == 0
    records = [json.loads(line)["record"] for line in output.getvalue().splitlines()]
    assert records == [{
        "metric": "AzureOpenAIRequests.HTTP429", "aggregation": "Total",
        "time_bucket": "2026-01-01T00:00:00+00:00", "value": 3,
    }]
    print("PASS: actual Azure dimension names preserve HTTP status labels.")
    malformed = [None, [], {}, {"value": {}}, {"value": []}, {"value": [None]}]
    for path, replacement in (
        (("value", 0, "name"), None),
        (("value", 0, "timeseries"), None),
        (("value", 0, "timeseries", 0, "metadatavalues"), {}),
        (("value", 0, "timeseries", 0, "metadatavalues"), []),
        (("value", 0, "timeseries", 0, "metadatavalues", 1, "name"), {}),
        (("value", 0, "timeseries", 0, "metadatavalues", 1, "value"), "private-marker"),
        (("value", 0, "timeseries", 0, "data"), None),
        (("value", 0, "timeseries", 0, "data", 0), "private-marker"),
        (("value", 0, "timeseries", 0, "data", 0, "timeStamp"), "private-marker"),
        (("value", 0, "timeseries", 0, "data", 0, "total"), "private-marker"),
        (("value", 0, "timeseries", 0, "unknown"), {"message": "192.0.2.10"}),
        (("value", 0, "unknown"), {"message": "2001:db8::1"}),
        (("value", 0, "name", "value"), "AzureOpenAIRequests " + "x" * 8193),
    ):
        case = deepcopy(response)
        target = case
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = replacement
        malformed.append(case)
    for case in malformed:
        capture = diagnostics.Capture("synthetic")
        output = io.StringIO()
        with redirect_stdout(output):
            diagnostics.emit_metrics(capture, "status requests", case,
                                     ["AzureOpenAIRequests"], require_status=True)
        assert capture.failures, "Unrecognized metric shape must fail capture."
        assert "private-marker" not in output.getvalue()
    empty = deepcopy(response)
    empty["value"][0]["timeseries"] = []
    capture = diagnostics.Capture("synthetic")
    with redirect_stdout(io.StringIO()):
        diagnostics.emit_metrics(capture, "status requests", empty,
                                 ["AzureOpenAIRequests"], require_status=True)
    assert capture.failures == 0, "Recognized empty series can occur during ingestion lag."
    private_id = str(uuid4())
    identities = [
        "192.0.2.10", "2001:db8::1", private_id,
        f"/subscriptions/{private_id}/resourceGroups/synthetic",
        "https://service.private.invalid", "@".join(("fixture", "example.invalid")),
        *ADDRESS_SAMPLES,
    ]
    for identity in identities:
        case = deepcopy(response)
        case["value"][0]["errorMessage"] = identity
        output = io.StringIO()
        capture = diagnostics.Capture("synthetic")
        with redirect_stdout(output):
            diagnostics.emit_metrics(capture, "status requests", case,
                                     ["AzureOpenAIRequests"], require_status=True)
        assert capture.failures == 0 and identity not in output.getvalue()
        case["value"][0]["timeseries"][0]["data"][0]["total"] = identity
        capture = diagnostics.Capture("synthetic")
        with redirect_stdout(io.StringIO()):
            diagnostics.emit_metrics(capture, "status requests", case,
                                     ["AzureOpenAIRequests"], require_status=True)
        assert capture.failures
    print("PASS: unrecognized metric shapes fail closed; recognized empty series remain valid.")


def check_provisioning():
    spec = importlib.util.spec_from_file_location("deploy_failures", ROOT / "scripts/deploy-failures.py")
    diagnostics = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostics)

    def cli(args, **kwargs):
        assert 0 < kwargs["timeout"] <= 20
        return subprocess.CompletedProcess(args, 0, "synthetic output", "")

    with patch.object(diagnostics.subprocess, "run", cli):
        assert diagnostics.command(["az", "deployment", "sub", "list"]) == "synthetic output"
    with patch.object(diagnostics.subprocess, "run", side_effect=subprocess.TimeoutExpired("az", 20)), \
            patch.object(diagnostics.time, "sleep"):
        try:
            diagnostics.command(["az", "deployment", "sub", "list"])
        except diagnostics.DiagnosticError:
            pass
        else:
            raise AssertionError("A hung diagnostic read must fail.")
    for malformed in (
        {"unknown": "192.0.2.10"},
        {"message": {"nested": "2001:db8::1"}},
        {"details": [{"unknown": "private-marker"}]},
        {"code": "Failure", "message": "x" * 8193},
    ):
        output = io.StringIO()
        try:
            with redirect_stdout(output):
                diagnostics.print_error(malformed, "Failure")
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown provisioning error shapes must fail capture.")
        assert not output.getvalue(), "Invalid provisioning error emitted partial content."
    private_id = str(uuid4())
    account = "ai-ci-123-synthetic"
    resource = (f"/subscriptions/{private_id}/resourceGroups/rg-ci-123/"
                f"providers/Microsoft.CognitiveServices/accounts/{account}")
    identities = [private_id, resource, "192.0.2.10", "2001:db8::1",
                  "https://service.private.invalid", "@".join(("fixture", "example.invalid")),
                  *ADDRESS_SAMPLES]
    operation_response = [{"properties": {
        "provisioningState": "Failed", "statusCode": "BadRequest",
        "targetResource": {"id": resource, "resourceName": account,
                           "resourceType": "Microsoft.CognitiveServices/accounts"},
        "statusMessage": {"error": {"code": "SyntheticFailure", "message": " ".join(identities)}},
    }}]
    deployment_state = "Failed"

    def provisioning_cli(args, **kwargs):
        assert 0 < kwargs["timeout"] <= 20
        if args == ["azd", "env", "get-values"]:
            output = f'AZURE_ENV_NAME="ci-123"\nAZURE_SUBSCRIPTION_ID="{private_id}"\n'
        elif args[:4] == ["az", "deployment", "sub", "list"]:
            output = json.dumps([{
                "id": f"/subscriptions/{private_id}/providers/Microsoft.Resources/deployments/synthetic",
                "tags": {"azd-env-name": "ci-123"},
                "properties": {"timestamp": "2026-01-01T00:00:00+00:00",
                               "provisioningState": deployment_state},
            }])
        else:
            assert args[:5] == ["az", "deployment", "operation", "sub", "list"]
            output = json.dumps(operation_response)
        return subprocess.CompletedProcess(args, 0, output, "")

    output = io.StringIO()
    with patch.object(diagnostics.subprocess, "run", provisioning_cli), redirect_stdout(output):
        assert diagnostics.main(["--json"]) == 1, "Failed operations are captured successfully."
    artifact_spec = importlib.util.spec_from_file_location("ci_artifacts", ROOT / "scripts/ci-artifacts.py")
    publisher = importlib.util.module_from_spec(artifact_spec)
    artifact_spec.loader.exec_module(publisher)
    redacted = publisher.redact_artifact(output.getvalue(), [account], "deploy-failures")
    assert "SyntheticFailure" in redacted
    assert all(identity not in redacted for identity in identities)
    for unknown in (
        {}, [None], [{}], [{"unexpected": {"ip": "2001:db8::37"}}],
        [{"properties": {}}],
        [{"properties": {"provisioningState": "Unrecognized",
                         "statusMessage": {"unknown": {"ip": "2001:db8::37"}}}}],
        [{"properties": {"provisioningState": "Succeeded",
                         "statusMessage": {"unknown": {"ip": "2001:db8::37"}}}}],
        [{"properties": {"provisioningState": "Succeeded", "unknown": {"ip": "2001:db8::37"}}}],
        [{"properties": {"provisioningState": "Succeeded", "targetResource": {"unknown": "private"}}}],
        [{"properties": {"provisioningState": "Succeeded", "provisioningOperation": "Unrecognized"}}],
        [{"properties": {"provisioningState": "Succeeded"}, "unknown": {"ip": "2001:db8::37"}}],
    ):
        operation_response = unknown
        output = io.StringIO()
        with patch.object(diagnostics.subprocess, "run", provisioning_cli), redirect_stdout(output):
            assert diagnostics.main(["--json"]) == 2, "Unknown operation responses must fail capture."
        assert "No failed operations" not in output.getvalue()
        assert "2001:db8::37" not in output.getvalue()
    deployment_state = "Succeeded"
    for operation_response, expected in (
        ([], 0),
        ([{"properties": {"provisioningState": "Succeeded"}}], 0),
        ([{"properties": {"provisioningState": "Running"}}], 3),
    ):
        with patch.object(diagnostics.subprocess, "run", provisioning_cli), redirect_stdout(io.StringIO()):
            assert diagnostics.main(["--json"]) == expected
    deployment_state = "Unrecognized"
    with patch.object(diagnostics.subprocess, "run", provisioning_cli), redirect_stdout(io.StringIO()):
        assert diagnostics.main(["--json"]) == 2
    for args in (
        ("deployment", "sub", "list"), ("deployment", "sub", "show"),
        ("deployment", "operation", "sub", "list"), ("role", "assignment", "list"),
        ("identity", "list"), ("resource", "show"),
    ):
        for value in ({}, [{"unexpected": {"ip": "2001:db8::37"}}]):
            response = subprocess.CompletedProcess("az", 0, json.dumps(value), "")
            reader = diagnostics.Diagnostics({"AZURE_SUBSCRIPTION_ID": private_id})
            with patch.object(diagnostics.subprocess, "run", return_value=response):
                try:
                    reader.az(*args)
                except diagnostics.DiagnosticError:
                    pass
                else:
                    raise AssertionError("Unknown discovery responses must not become empty results.")
    print("PASS: provisioning diagnostic reads have bounded timeouts.")
    print("PASS: provisioning parser emits JSON records and its messages use shared identity redaction.")
    print("PASS: unknown operations fail before filtering; recognized pending operations are not success.")
    print("PASS: provisioning discovery and identity reads reject unknown collection/object shapes.")


def check_log_shapes():
    spec = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    diagnostics = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostics)
    for source, key in (("system", "Msg"), ("console", "Log")):
        event = {"TimeStamp": "2026-01-01T00:00:00Z", key: "safe log"}
        invalid = [
            "", "  \n",
            "not JSON private-marker",
            json.dumps({**event, "unknown": "192.0.2.10"}),
            json.dumps({**event, key: {"nested": "2001:db8::1"}}),
            json.dumps({**event, key: "private-marker" + "x" * 8193}),
        ]
        for value in invalid:
            capture = diagnostics.Capture("synthetic")
            output = io.StringIO()
            with redirect_stdout(output):
                capture.logs(source, value)
            assert capture.failures
            assert "private-marker" not in output.getvalue()
            assert "192.0.2.10" not in output.getvalue() and "2001:db8::1" not in output.getvalue()
        if source == "console":
            output = io.StringIO()
            capture = diagnostics.Capture("synthetic")
            with redirect_stdout(output):
                capture.logs(source, json.dumps({
                    "TimeStamp": "2026-01-01T00:00:00",
                    "Log": "\x1b[32mConnecting to a container\x1b[0m",
                }))
            assert capture.failures == 0
            assert "\x1b" not in output.getvalue() and '\x5cu001b' not in output.getvalue()
            assert json.loads(output.getvalue())["record"]["TimeStamp"] == "2026-01-01T00:00:00"
        print(f"PASS: {source} capture rejects invalid, unknown, nested and oversized source lines.")


def check_capture(case=None, module=None):
    spec = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    diagnostics = module or importlib.util.module_from_spec(spec)
    if module is None:
        spec.loader.exec_module(diagnostics)
    artifact_spec = importlib.util.spec_from_file_location("ci_artifacts", ROOT / "scripts/ci-artifacts.py")
    publisher = importlib.util.module_from_spec(artifact_spec)
    artifact_spec.loader.exec_module(publisher)
    private_id = str(uuid4())
    suffix = uuid4().hex[:12]
    account_name = f"ai-ci-123-run-{suffix}"
    resource_names = [account_name, f"crci123{suffix}", f"logs-ci-123-run-{suffix}",
                      "ca-ci-123-run-a2a-agent", "ca-ci-123-run-mcp-server"]
    fqdn = f"ca-ci-123-run-a2a-agent.{suffix}.azurecontainerapps.io"
    endpoint = f"{account_name}.services.ai.azure.com"
    account_id = (
        f"/subscriptions/{private_id}/resourceGroups/rg-ci-123-run/"
        f"providers/Microsoft.CognitiveServices/accounts/{account_name}"
    )
    log = (f"ARM target {account_id} completed; revision ca-ci-123-run-a2a-agent--unique-revision\n"
           f"resources {' '.join(resource_names)} {' '.join(name.upper() for name in resource_names)}\n"
           f"host {fqdn}; endpoint {endpoint}; external host service.private.invalid\n"
           f"escaped ARM {account_id.replace('/', r'\/')}\n"
           + "\n".join(ADDRESS_SAMPLES) + "\n")
    modes = ("success", "bootstrap", "mixed bootstrap", "invalid revision", "no revision",
                 "missing revision", "no replicas", "malformed replicas",
                 "placeholder replica", "unready replica", "stopped replica",
                 "invalid replica", "replica read error",
                 "console timeout", "console failed", "console transient",
                 "metrics rejected", "invalid capacity",
                 "unknown system", "unknown console", "unknown metrics", "empty system", "empty console",
                 "unknown discovery", "unknown apps", "unknown accounts", "unknown deployments",
                 "discovery timeout", "never existed")
    for mode in ((case,) if case else modes):
        calls = []

        def cli(args, **kwargs):
            calls.append(args)
            assert 0 < kwargs["timeout"] <= 20
            assert "--follow" not in args
            output = None
            if args[:2] == ["gh", "api"]:
                assert args[-2:] == ["--jq", "{created_at: .created_at}"]
                output = {"created_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()}
            elif args[:3] == ["az", "group", "list"]:
                if mode == "discovery timeout":
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"],
                                                    output=b"unrelated discovery payload")
                output = [] if mode == "never existed" else [
                    {"name": "rg-ci-123-run", "tags": {"azd-env-name": "ci-123-run"}},
                    {"name": "rg-ci-1234-run", "tags": {"azd-env-name": "ci-1234-run"}},
                    {"name": "rg-ci-123-run-8", "tags": {}},
                ]
                if mode == "unknown discovery":
                    output = [{"unexpected": {"ip": "2001:db8::37"}}]
            elif args[:3] == ["az", "containerapp", "list"]:
                image = ("mcr.microsoft.com/azuredocs/containerapps-helloworld:latest"
                         if mode in ("bootstrap", "placeholder replica")
                         else "example.invalid/synthetic:latest")
                output = [{"name": f"ca-ci-123-run-{service}", "tags": {"azd-env-name": "ci-123-run"},
                           "images": [image], "properties": {
                               "latestRevisionName": f"ca-ci-123-run-{service}--synthetic",
                               "template": {"containers": [{"name": service, "image": image}]},
                           }}
                          for service in ("a2a-agent", "mcp-server")]
                if mode == "mixed bootstrap":
                    for app in output:
                        app["images"].append("mcr.microsoft.com/azuredocs/containerapps-helloworld:latest")
                if mode == "invalid revision":
                    for app in output:
                        app["properties"] = {"latestRevisionName": {"unknown": "private-marker"}}
                if mode == "no revision":
                    for app in output:
                        app["properties"]["latestRevisionName"] = None
                if mode == "missing revision":
                    for app in output:
                        del app["properties"]["latestRevisionName"]
                if mode == "unknown apps":
                    output = [{"unexpected": {"ip": "2001:db8::37"}}]
            elif args[:4] == ["az", "containerapp", "replica", "list"]:
                revision = args[args.index("--revision") + 1]
                app = args[args.index("--name") + 1]
                assert revision == app + "--synthetic"
                if mode == "replica read error":
                    return subprocess.CompletedProcess(args, 1, "", "private replica denial")
                output = [] if mode in ("bootstrap", "no replicas") else [{
                    "id": (f"/subscriptions/{private_id}/resourceGroups/rg-ci-123-run/providers/"
                           f"Microsoft.App/containerApps/{app}/revisions/{revision}/"
                           f"replicas/{revision}-replica"),
                    "name": revision + "-replica", "properties": {
                        "runningState": "Stopped" if mode == "stopped replica" else "Running",
                        "containers": [{
                            "name": "synthetic-container", "runningState": "Running",
                            "ready": mode != "unready replica", "started": True,
                        }],
                    },
                }]
                if mode == "invalid replica":
                    output[0]["properties"]["containers"][0]["ready"] = "private-marker"
                if mode == "malformed replicas":
                    output = {"unexpected": []}
            elif args[:4] == ["az", "containerapp", "logs", "show"]:
                assert args[args.index("--tail") + 1] == "300"
                log_type = args[args.index("--type") + 1]
                assert args[args.index("--format") + 1] == "json"
                if log_type == "console":
                    if mode in ("bootstrap", "no replicas", "unready replica", "stopped replica"):
                        raise subprocess.TimeoutExpired(args, kwargs["timeout"])
                    assert args[args.index("--replica") + 1] == args[args.index("--revision") + 1] + "-replica"
                    assert args[args.index("--container") + 1] == "synthetic-container"
                    if mode == "console failed":
                        return subprocess.CompletedProcess(args, 1, "", "private diagnostic denial")
                    if mode == "console transient" and calls.count(args) == 1:
                        return subprocess.CompletedProcess(args, 1, "", "connection reset: private-marker")
                event = {"TimeStamp": "2026-01-01T00:00:00Z"}
                event["Msg" if log_type == "system" else "Log"] = (
                    f"recent log https://example.invalid/path {private_id} "
                    f"{private_id.replace('-', '')}\n{log}"
                )
                if log_type == "system":
                    event.update({"ContainerAppName": "unlisted-app",
                                  "ReplicaName": "unlisted-replica", "RevisionName": "unlisted-revision"})
                if mode == f"unknown {log_type}":
                    event = {"unexpected": {"ip": "2001:db8::37"}}
                if mode == f"empty {log_type}":
                    return subprocess.CompletedProcess(args, 0, "", "")
                if mode == "console timeout" and args[args.index("--type") + 1] == "console":
                    event["Log"] = "partial console log\n" + log
                    raise subprocess.TimeoutExpired(args, kwargs["timeout"],
                                                    output=json.dumps(event).encode())
                return subprocess.CompletedProcess(args, 0, json.dumps(event), "")
            elif args[:4] == ["az", "cognitiveservices", "account", "list"]:
                output = [{"name": account_name, "id": account_id,
                           "tags": {"azd-env-name": "ci-123-run"}}]
                if mode == "unknown accounts":
                    output = {}
            elif args[:5] == ["az", "cognitiveservices", "account", "deployment", "list"]:
                capacity = "private-marker" if mode == "invalid capacity" else 1
                output = [{"name": "gpt-5-mini", "sku": {"capacity": capacity},
                           "properties": {"model": {"name": "gpt-5-mini"}}}]
                if mode == "unknown deployments":
                    output = [{"name": None}]
            elif args[:4] == ["az", "monitor", "metrics", "list"]:
                assert args[args.index("--resource") + 1] == account_id
                assert "ModelDeploymentName eq 'gpt-5-mini'" in args[args.index("--filter") + 1]
                assert "--start-time" in args and "--end-time" in args
                metric_names = args[args.index("--metrics") + 1:args.index("--aggregation")]
                output = {"value": [{
                    "id": account_id + "/providers/Microsoft.Insights/metrics/" + metric,
                    "name": {"value": metric, "localizedValue": "structured-private-marker"},
                    "timeseries": [{"metadatavalues": [
                        {"name": {"value": "modeldeploymentname"}, "value": "gpt-5-mini"},
                        *([{"name": {"value": "StatusCode"}, "value": "429"}]
                          if metric == "AzureOpenAIRequests" else [])],
                        "data": [{"timeStamp": "2026-01-01T00:00:00Z", "total": 2},
                                 {"timeStamp": "2026-01-01T00:01:00Z", "total": None},
                                 {"timeStamp": "2026-01-01T00:02:00Z"}]}],
                } for metric in metric_names]}
                if mode == "metrics rejected":
                    output["value"][0]["errorCode"] = "BadArgument"
                    output["value"][0]["errorMessage"] = f"Synthetic rejection at {account_id} {endpoint}"
                if mode == "unknown metrics":
                    output = {"unexpected": {"ip": "2001:db8::37"}}
            else:
                raise AssertionError(f"Unexpected or mutating diagnostic command: {args}")
            if args[0] == "az" and args[:3] != ["az", "containerapp", "list"] \
                    and args[:4] != ["az", "containerapp", "replica", "list"]:
                assert "--query" in args, "Structured responses must be projected at the source."
            if "--resource-group" in args:
                assert args[args.index("--resource-group") + 1] == "rg-ci-123-run"
            return subprocess.CompletedProcess(args, 0, json.dumps(output), "")

        output, errors = io.StringIO(), io.StringIO()
        private_stderr = ROOT / "ci-private/diagnostic-stderr.log"
        private_stderr.unlink(missing_ok=True)
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "AZURE_ENV_NAME": "ci-123-run",
                                    "AZURE_SUBSCRIPTION_ID": private_id,
                                    "GITHUB_REPOSITORY": "example/demo"}), \
                patch.object(diagnostics.subprocess, "run", cli), \
                redirect_stdout(output), redirect_stderr(errors):
            with patch.object(diagnostics.time, "sleep"):
                status = diagnostics.main()
        failed = mode in ("console timeout", "console failed", "metrics rejected", "invalid capacity",
                          "invalid revision", "missing revision", "malformed replicas",
                          "invalid replica", "replica read error",
                          "discovery timeout",
                          "unknown system", "unknown console", "unknown metrics", "empty system", "empty console",
                          "unknown discovery", "unknown apps", "unknown accounts", "unknown deployments")
        assert status == (1 if failed else 0), f"Unexpected capture result in {mode}."
        logs = [args for args in calls if args[:4] == ["az", "containerapp", "logs", "show"]]
        metrics = [args for args in calls if args[:4] == ["az", "monitor", "metrics", "list"]]
        absent = mode in ("never existed", "discovery timeout", "unknown discovery")
        assert len(logs) == (0 if absent or mode == "unknown apps"
                             else 2 if mode in ("bootstrap", "no replicas", "unready replica",
                                                "stopped replica", "invalid revision", "invalid replica",
                                                "replica read error", "no revision", "missing revision",
                                                "malformed replicas")
                             else 6 if mode in ("console timeout", "console transient") else 4)
        assert len(metrics) == (0 if absent or mode in ("unknown accounts", "unknown deployments") else 4)
        if metrics:
            filters = [args[args.index("--filter") + 1] for args in metrics]
            assert any("StatusCode eq '*'" in value for value in filters)
            assert any("StatusCode eq '429'" in value for value in filters)
            assert any("ProcessedPromptTokens" in args and "GeneratedTokens" in args for args in metrics)
        if mode == "console timeout":
            assert "partial console log" in output.getvalue()
        if mode in ("console transient", "console failed"):
            marker = "private-marker" if mode == "console transient" else "private diagnostic denial"
            assert marker in private_stderr.read_text()
            assert marker not in errors.getvalue() + output.getvalue()
        private_stderr.unlink(missing_ok=True)
        if mode == "success":
            assert not errors.getvalue()
        if failed:
            assert "CAPTURE FAILED" in output.getvalue()
        assert "unrelated discovery payload" not in output.getvalue()
        assert "structured-private-marker" not in output.getvalue(), "Metric response fields leaked."
        assert account_id + "/providers/Microsoft.Insights/metrics" not in output.getvalue()
        if metrics and mode not in ("metrics rejected", "unknown metrics"):
            records = [json.loads(line)["record"] for line in output.getvalue().splitlines()
                       if json.loads(line)["source"] == "metric"]
            assert records, "Expected numeric metric records."
            for record in records:
                assert set(record) == {"metric", "aggregation", "time_bucket", "value"}
                assert type(record["value"]) in (int, float)
            assert any(record["metric"] == "AzureOpenAIRequests.HTTP429"
                       and record["value"] == 2 for record in records)
        redacted = publisher.redact_artifact(output.getvalue(), [*resource_names, "rg-ci-123-run", "ci-123-run"])
        assert "https://" not in redacted and private_id not in redacted
        assert private_id.replace("-", "") not in redacted
        for value in [*resource_names, fqdn, endpoint, account_id, "/subscriptions/",
                      suffix, "unique-revision", "service.private.invalid",
                      *(private for address in ADDRESSES["addresses"] for private in address["private"])]:
            assert value.casefold() not in redacted.casefold(), f"Diagnostic identifier survived: {value}"
        print(f"PASS: diagnostic capture ({mode}); bounded, read-only, scoped and redacted.")
    with patch.object(diagnostics.time, "monotonic", side_effect=[0, 151]), \
            patch.object(diagnostics.subprocess, "run") as command, redirect_stdout(io.StringIO()):
        capture = diagnostics.Capture("synthetic")
        assert capture.run("expired budget", ["az", "group", "list"]) is None
        assert capture.failures == 1
        command.assert_not_called()
    print("PASS: exhausted overall read budget starts no further commands.")


def check_source_mutations():
    path = ROOT / "scripts/ci-diagnostics.py"
    source = path.read_text()
    before = "sources = capture.consoles(label, name, app)"
    assert source.count(before) == 1
    probes = (
        ("console without a replica",
         'sources = [(app["name"] + "--synthetic", app["name"] + "--synthetic-replica", '
         '"synthetic-container")]', "no replicas"),
        ("placeholder suppresses a ready source",
         'sources = [] if all(c["image"] == '
         '"mcr.microsoft.com/azuredocs/containerapps-helloworld:latest" '
         'for c in app["properties"]["template"]["containers"]) '
         'else capture.consoles(label, name, app)', "placeholder replica"),
        ("required console omitted", "sources = []", "success"),
    )
    for label, after, case in probes:
        module = types.ModuleType("mutated_diagnostics")
        module.__file__ = str(path)
        exec(compile(source.replace(before, after), "<source mutation>", "exec"), module.__dict__)
        try:
            with redirect_stdout(io.StringIO()):
                check_capture(case, module)
        except AssertionError:
            pass
        else:
            raise AssertionError(f"Removed {label} protection was not rejected.")
        print(f"PASS: diagnostic source replay rejects {label}.")


def check_read_boundary():
    spec = importlib.util.spec_from_file_location("diagnostic_read", ROOT / "scripts/ci-diagnostic-read.py")
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    for outcomes, attempts, expected_stderr in (
        ([subprocess.CompletedProcess([], 0, "safe response", "success warning")], 1, ""),
        ([subprocess.CompletedProcess([], 1, "private stdout", "permanent denial")], 1, "permanent denial"),
        ([subprocess.CompletedProcess([], 1, "", "connection reset"),
          subprocess.CompletedProcess([], 0, "safe response", "")], 2, "connection reset"),
        ([subprocess.CompletedProcess([], 1, "", "connection " + "x" * 3000)] * 2,
         2, "connection " + "x" * 2037),
        ([subprocess.TimeoutExpired([], 20, stderr=b"timeout detail")] * 2,
         2, "timeout detailtimeout detail"),
    ):
        private_stderr = ROOT / "ci-private/diagnostic-stderr.log"
        private_stderr.unlink(missing_ok=True)
        errors, output = io.StringIO(), io.StringIO()
        with patch.object(reader.subprocess, "run", side_effect=outcomes) as command, \
                patch.object(reader.time, "monotonic", return_value=0), \
                patch.object(reader.time, "sleep") as pause, \
                redirect_stderr(errors), redirect_stdout(output):
            try:
                reader.read(["az", "synthetic"], 45)
            except subprocess.TimeoutExpired:
                assert isinstance(outcomes[-1], subprocess.TimeoutExpired)
            assert command.call_count == attempts
            assert pause.call_count == attempts - 1
            assert errors.getvalue() == ""
            captured = private_stderr.read_text() if private_stderr.exists() else ""
            assert captured == expected_stderr
            assert len(captured.encode()) <= 2048
            assert output.getvalue() == ""
    errors = io.StringIO()
    private_stderr.unlink(missing_ok=True)
    with patch.object(reader.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 1, "", "connection " + "x" * 2037),
            subprocess.CompletedProcess([], 0, "safe response", "unexpected error output"),
    ]), patch.object(reader.time, "monotonic", return_value=0), \
            patch.object(reader.time, "sleep"), redirect_stderr(errors):
        reader.read(["az", "synthetic"], 45, reject_stderr=True)
    assert errors.getvalue() == ""
    assert private_stderr.stat().st_size == 2048, "Retries share one private stderr budget."
    private_stderr.unlink()
    with patch.object(reader.time, "monotonic", return_value=45), \
            patch.object(reader.time, "sleep") as pause, \
            patch.object(reader.subprocess, "run") as command:
        try:
            reader.read(["az", "synthetic"], 45)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise AssertionError("An exhausted deadline must fail.")
        command.assert_not_called()
        pause.assert_not_called()
    spec = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    diagnostics = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostics)
    capture = diagnostics.Capture("synthetic")
    compact = json.dumps([{"name": f"resource-{index}"} for index in range(1000)])
    assert len(compact.encode()) > 8192
    assert len(capture.parse("compact response", compact, {"name": str})) == 1000
    with redirect_stdout(io.StringIO()):
        assert capture.parse("oversized response", " " * (256 * 1024 + 1)) is None
        capture.logs("console", json.dumps({"TimeStamp": "2026-01-01T00:00:00Z", "Log": "x" * 8192}))
    assert capture.failures == 2, "Transport headroom must not relax event limits."
    print("PASS: reads project responses, bound private failure stderr, retry once, and preserve event limits.")


def check_event_timestamps():
    spec = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    diagnostics = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostics)
    spec = importlib.util.spec_from_file_location("ci_artifacts", ROOT / "scripts/ci-artifacts.py")
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    for source in ("system", "console"):
        for timestamp, expected in (
            ("2026-01-01 14:35:23 +0000 UTC", "2026-01-01T14:35:23+00:00"),
            ("2026-01-01 14:35:23.6763393 +0000 UTC", "2026-01-01T14:35:23.676339+00:00"),
            ("2026-01-01 14:35:23.676339321 +0000 UTC", "2026-01-01T14:35:23.676339+00:00"),
        ):
            event = {"TimeStamp": timestamp, "Msg" if source == "system" else "Log": "event message"}
            capture, output = diagnostics.Capture("synthetic"), io.StringIO()
            with redirect_stdout(output):
                capture.logs(source, json.dumps(event))
            assert capture.failures == 0, "Azure Go UTC event timestamps must normalize, not drop the stream."
            published = publisher.redact_artifact(output.getvalue(), ["synthetic"])
            assert json.loads(published)["record"]["TimeStamp"] == expected
        for timestamp in (
            "2026-01-01 14:35:23.6763393 +0100 UTC",
            "2026-01-01 14:35:23.6763393 +0000 UNKNOWN",
            "2026-01-01 14:35:23.6763393210 +0000 UTC",
            "2026-13-01 14:35:23.6763393 +0000 UTC",
        ):
            capture = diagnostics.Capture("synthetic")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                capture.logs(source, json.dumps({
                    "TimeStamp": timestamp, "Msg" if source == "system" else "Log": "event message",
                }))
            assert capture.failures == 1, "Unknown timestamp forms must still fail closed."
    print("PASS: Go UTC event clocks normalize through capture and publication; unknown forms fail.")


def main():
    check_workflow()
    check_capacity()
    # Finish host CLI replays before importing any protected diagnostic module.
    from ci_test_io import SANDBOX

    with SANDBOX.no_io():
        check_metrics()
        check_provisioning()
        check_log_shapes()
        check_event_timestamps()
        check_read_boundary()
        check_capture()
        check_source_mutations()


if __name__ == "__main__":
    from public_output import quiet_check
    quiet_check(main)
