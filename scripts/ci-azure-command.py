#!/usr/bin/env python3
"""Literal Azure CI operations; child output never crosses the public boundary."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "ci-private"
OPERATIONS = frozenset({
    "prepare", "install", "authenticate", "verify", "initialize", "context",
    "deploy", "fail", "provisioning", "diagnostics", "publish-smoke",
    "publish-cleanup", "upload-smoke", "upload-pre", "upload-failure",
    "destroy", "report", "clear",
})
SETTINGS = ("AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID")
RESULTS = ("success", "failure", "cancelled", "skipped")
CATEGORIES = frozenset({"operation", "configuration", "tool-unavailable", "timeout", "interrupted", "internal"})
UPLOAD_URL = "https://raw.githubusercontent.com/actions/upload-artifact/ea165f8d65b6e75b540449e92b4886f43607fa02/dist/upload/index.js"


class Failure(Exception):
    def __init__(self, code=1, category="operation"):
        self.code = code if isinstance(code, int) and 1 <= code <= 255 else 1
        self.category = category


def directory():
    if PRIVATE.is_symlink():
        raise Failure(2, "configuration")
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    PRIVATE.chmod(0o700)


def run(command, *, timeout=120, output=None, accepted=(0,), env=None):
    directory()
    child_env = dict(os.environ if env is None else env)
    for channel in ("SUMMARY", "OUTPUT", "ENV", "PATH", "STATE"):
        key = "GITHUB_STEP_SUMMARY" if channel == "SUMMARY" else "GITHUB_" + channel
        child_env[key] = str(PRIVATE / ("child-" + channel.lower()))
        Path(child_env[key]).touch(mode=0o600)
    with (PRIVATE / (output or "operations.log")).open("wb" if output else "ab") as stdout, \
            (PRIVATE / "operations-stderr.log").open("ab") as stderr:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            timeout=timeout, check=False, env=child_env,
        )
    if result.returncode not in accepted:
        raise Failure(result.returncode)
    return result.returncode


def download(url, destination):
    with urllib.request.urlopen(url, timeout=60) as response, destination.open("wb") as target:
        shutil.copyfileobj(response, target)


def configuration():
    if any(not os.environ.get(key, "").strip() for key in SETTINGS):
        raise Failure(2, "configuration")
    if not re.fullmatch(r"[a-z]{2,20}[0-9]?", os.environ.get("AZURE_LOCATION", "")):
        raise Failure(2, "configuration")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if not re.fullmatch(r"[0-9]+", run_id) or os.environ.get("AZURE_ENV_NAME") != f"ci-{run_id}-run":
        raise Failure(2, "configuration")


def run_environment(run_id):
    if not re.fullmatch(r"[0-9]+", run_id):
        raise Failure(2, "configuration")
    return f"ci-{run_id}-run"


def authenticate():
    configuration()
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise Failure(2, "configuration")
    query = urllib.parse.parse_qsl(parts.query)
    query.append(("audience", "api://AzureADTokenExchange"))
    request = urllib.request.Request(
        urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query))),
        headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        token = json.loads(response.read(1024 * 1024))["value"]
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", token):
        raise Failure(2, "configuration")
    run(["az", "login", "--service-principal", "--username", os.environ["AZURE_CLIENT_ID"],
         "--tenant", os.environ["AZURE_TENANT_ID"], "--federated-token", token,
         "--output", "none"], timeout=60)
    run(["az", "account", "set", "--subscription", os.environ["AZURE_SUBSCRIPTION_ID"]], timeout=30)
    run(["azd", "auth", "login", "--client-id", os.environ["AZURE_CLIENT_ID"],
         "--tenant-id", os.environ["AZURE_TENANT_ID"],
         "--federated-credential-provider", "github", "--no-prompt"], timeout=120)


def report():
    names = ("CLEANUP_RESULT", "PROVISIONING_RESULT", "CAPTURE_RESULT",
             "CAPTURE_UPLOAD_RESULT", "REDACTION_RESULT")
    values = [os.environ.get(name) for name in names]
    if any(value not in RESULTS for value in values):
        raise Failure(2, "configuration")
    lines = ["### Ephemeral Azure cleanup"]
    lines.extend(f"{label}: {value}" for label, value in zip(
        ("Destruction", "Provisioning capture", "Pre-destroy capture", "Diagnostic upload", "Redaction"),
        values,
    ))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        summary.write("\n".join(lines) + "\n")
    if any(value != "success" for value in values[1:]):
        raise Failure()


def upload(operation):
    kinds = {"upload-smoke": "smoke-checks", "upload-pre": "pre-destroy",
             "upload-failure": "deploy-failures"}
    titles = {"upload-smoke": "smoke-checks", "upload-pre": "pre-destroy-diagnostics",
              "upload-failure": "deployment-failures"}
    run_id, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"[0-9]+", run_id) or not re.fullmatch(r"[0-9]+", attempt):
        raise Failure(2, "configuration")
    script = PRIVATE / "upload.cjs"
    download(UPLOAD_URL, script)
    env = {**os.environ,
           "INPUT_NAME": f"{titles[operation]}-{run_id}-{attempt}",
           "INPUT_PATH": f"ci-diagnostics/{kinds[operation]}.log",
           "INPUT_IF-NO-FILES-FOUND": "error", "INPUT_RETENTION-DAYS": "7",
           "INPUT_COMPRESSION-LEVEL": "6", "INPUT_OVERWRITE": "false",
           "INPUT_INCLUDE-HIDDEN-FILES": "false",
           # The action's summary and output files are private, too.
           "GITHUB_STEP_SUMMARY": str(PRIVATE / "upload-summary"),
           "GITHUB_OUTPUT": str(PRIVATE / "upload-output")}
    run(["node", str(script)], timeout=110, env=env)


def execute(operation):
    python = sys.executable
    script = lambda name: str(ROOT / "scripts" / name)
    if operation == "clear":
        failed = False
        for command in (["az", "account", "clear"], ["azd", "auth", "logout"]):
            try:
                run(command, timeout=20)
            except Exception:
                failed = True
        for path in (PRIVATE, ROOT / ".azure", ROOT / "ci-diagnostics"):
            if path.is_symlink():
                path.unlink()
            elif path.exists():
                shutil.rmtree(path)
        if failed:
            raise Failure()
        return
    directory()
    if operation == "prepare":
        configuration()
        capacity = "20"
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            event = Path(os.environ["GITHUB_EVENT_PATH"])
            if event.stat().st_size > 2 * 1024 * 1024:
                raise Failure(2, "configuration")
            inputs = json.loads(event.read_text()).get("inputs", {})
            if not isinstance(inputs, dict):
                raise Failure(2, "configuration")
            capacity = inputs.get("model_capacity", "20")
        if not isinstance(capacity, str) or not re.fullmatch(r"(?:[1-9][0-9]?|100)", capacity):
            raise Failure(2, "configuration")
        with open(os.environ["GITHUB_ENV"], "a") as environment:
            environment.write(f"AZURE_AI_MODEL_CAPACITY={capacity}\n")
        (PRIVATE / "smoke-checks.log").write_text("Deployment did not reach the postdeploy smoke checks.\n")
    elif operation == "install":
        archive = PRIVATE / "azd.tar.gz"
        download("https://github.com/Azure/azure-dev/releases/download/azure-dev-cli_1.33.0/azd-linux-amd64.tar.gz", archive)
        tools = PRIVATE / "bin"
        tools.mkdir(exist_ok=True)
        with tarfile.open(archive, "r:gz") as package:
            member = package.getmember("azd-linux-amd64")
            if not member.isfile():
                raise Failure(2, "configuration")
            with package.extractfile(member) as source, (tools / "azd").open("wb") as target:
                shutil.copyfileobj(source, target)
        (tools / "azd").chmod(0o700)
    elif operation == "authenticate":
        authenticate()
    elif operation == "verify":
        identity = PRIVATE / "identity.json"
        identity.unlink(missing_ok=True)
        run(["az", "account", "show", "--output", "json"], output="identity.json")
        if identity.stat().st_size > 1024 * 1024:
            raise Failure(2, "configuration")
        account = json.loads(identity.read_text())
        if account.get("id") != os.environ["AZURE_SUBSCRIPTION_ID"] \
                or account.get("tenantId") != os.environ["AZURE_TENANT_ID"] \
                or account.get("user", {}).get("type") != "servicePrincipal" \
                or account.get("user", {}).get("name") != os.environ["AZURE_CLIENT_ID"]:
            raise Failure(2, "configuration")
        run(["azd", "auth", "login", "--check-status", "--no-prompt"])
    elif operation == "initialize":
        run([python, script("ci-cleanup.py"), "--before-deploy"], timeout=3605)
        run(["azd", "env", "set", "AZURE_AI_MODEL_CAPACITY", os.environ["AZURE_AI_MODEL_CAPACITY"]])
        run(["azd", "env", "set", "AZURE_PRINCIPAL_TYPE", "ServicePrincipal"])
    elif operation == "context":
        run(["azd", "env", "new", os.environ["AZURE_ENV_NAME"], "--subscription",
             os.environ["AZURE_SUBSCRIPTION_ID"], "--location", os.environ["AZURE_LOCATION"], "--no-prompt"])
        run(["azd", "env", "set", "AZURE_RESOURCE_GROUP", "rg-" + os.environ["AZURE_ENV_NAME"]])
    elif operation == "deploy":
        run(["azd", "up", "--environment", os.environ["AZURE_ENV_NAME"], "--no-prompt"],
            timeout=3605, output="smoke-checks.log")
    elif operation == "fail":
        raise Failure()
    elif operation == "provisioning":
        run([python, script("deploy-failures.py"), "--json"], output="deploy-failures.log",
            timeout=55, accepted=(0, 1))
    elif operation == "diagnostics":
        run([python, script("ci-diagnostics.py")], output="pre-destroy.log", timeout=175)
    elif operation in {"publish-smoke", "publish-cleanup"}:
        artifacts = ("smoke-checks",) if operation == "publish-smoke" else ("deploy-failures", "pre-destroy")
        run([python, script("ci-artifacts.py"), *[
            argument for artifact in artifacts for argument in ("--artifact", artifact)
        ]], timeout=55)
    elif operation.startswith("upload-"):
        upload(operation)
    elif operation == "destroy":
        # The recording runner retains all lifecycle decisions and the full hour.
        run([python, script("ci-cleanup.py")], timeout=3605)
    elif operation == "report":
        report()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    operation = args[0] if len(args) == 1 and args[0] in OPERATIONS else "prepare"
    code, category = 0, None
    os.umask(0o077)
    os.environ.update({
        "AZURE_CONFIG_DIR": str(PRIVATE / "azure"),
        "AZD_CONFIG_DIR": str(PRIVATE / "azd"),
        "AZURE_CORE_ONLY_SHOW_ERRORS": "true", "AZURE_CORE_COLLECT_TELEMETRY": "false",
        "AZURE_CORE_ENABLE_LOG_FILE": "false", "AZD_COLLECT_TELEMETRY": "no",
        "AZURE_DEV_COLLECT_TELEMETRY": "no",
        "AZD_CHECK_VERSION": "false", "NO_COLOR": "1",
    })
    os.environ["PATH"] = str(PRIVATE / "bin") + os.pathsep + os.environ.get("PATH", "")
    try:
        if len(args) != 1 or args[0] not in OPERATIONS:
            raise Failure(2, "configuration")
        if "GITHUB_RUN_ID" in os.environ:
            os.environ["AZURE_ENV_NAME"] = run_environment(os.environ["GITHUB_RUN_ID"])
        execute(operation)
    except Failure as error:
        code = error.code
        category = error.category if error.category in CATEGORIES else "internal"
    except FileNotFoundError:
        code, category = 127, "tool-unavailable"
    except subprocess.TimeoutExpired:
        code, category = 124, "timeout"
    except KeyboardInterrupt:
        code, category = 130, "interrupted"
    except Exception:
        code, category = 1, "internal"
    suffix = f"; category {category}" if category else ""
    print(f"azure {operation}: {'failure' if code else 'success'} (exit {code}{suffix})")
    return code


if __name__ == "__main__":
    sys.exit(main())
