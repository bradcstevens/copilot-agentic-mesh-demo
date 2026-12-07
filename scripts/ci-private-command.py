#!/usr/bin/env python3
"""Run approved CI operations without publishing either child-output stream."""

import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
TOOLS = (
    Path.home() / ".copilot/tools/pac-1.52.1" if sys.platform == "darwin" else
    ROOT / ".ci-power-platform-tools"
)
SETTINGS = (
    "POWER_PLATFORM_APP_ID", "POWER_PLATFORM_TENANT_ID",
    "POWER_PLATFORM_ENVIRONMENT_URL",
)
DEPLOYMENT_SETTINGS = SETTINGS + (
    "POWER_PLATFORM_CONNECTION_BINDINGS", "POWER_PLATFORM_COMPONENT_IDENTITIES",
    "ORDER_TOOLS_MCP_URL", "LOGISTICS_AGENT_CARD_URL", "FOUNDRY_PROJECT_ENDPOINT",
)
STATUS_SPEC = importlib.util.spec_from_file_location("snapshot_status", ROOT / "scripts/ci-snapshot-status.py")
SNAPSHOT_STATUS = importlib.util.module_from_spec(STATUS_SPEC)
STATUS_SPEC.loader.exec_module(SNAPSHOT_STATUS)
DEPLOY_STATUS_SPEC = importlib.util.spec_from_file_location("deployment_status", ROOT / "scripts/ci-deployment-status.py")
DEPLOYMENT_STATUS = importlib.util.module_from_spec(DEPLOY_STATUS_SPEC)
DEPLOY_STATUS_SPEC.loader.exec_module(DEPLOYMENT_STATUS)
LABELS = {
    "check": "configuration checked",
    "install": "tools installed",
    "authenticate": "authenticated",
    "whoami": "environment reachable",
    "solutions": "solutions listed",
    "snapshot": "snapshot completed",
    "deployment-check": "deployment inputs checked",
    "deployment-pack": "deployment package verified",
    "deployment-deploy": "deployment imported",
    "deployment-publish": "deployment published",
    "deployment-recover": "deployment draft restored",
    "clear": "authentication cleared",
}
ERROR_CATEGORIES = (
    ("authentication", re.compile(
        b'\x5cbaadsts[0-9]+\x5cb|\x5cbinvalid_client\x5cb|\x5cbinteractionrequired\x5cb', re.I,
    )),
    ("authorization", re.compile(b'\x5cbforbidden\x5cb|\x5cbinsufficient privileges\x5cb', re.I)),
    ("network", re.compile(b'\x5cbconnection refused\x5cb|\x5cbname resolution\x5cb', re.I)),
)
SAFE_ERROR_CATEGORIES = frozenset({
    "authentication", "authorization", "network", "configuration",
    "tool-unavailable", "timeout", "interrupted", "internal",
})
CHILD_ENVIRONMENT = frozenset({
    "PATH", "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
    "LANG", "LC_ALL", "SYSTEMROOT", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "DOTNET_ROOT", "DOTNET_CLI_HOME", "NUGET_PACKAGES", "NUGET_HTTP_CACHE_PATH",
    "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX_URL",
    "NPM_CONFIG_REGISTRY", "npm_config_registry",
    "ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "GITHUB_ACTIONS", "GITHUB_TOKEN", "GITHUB_REF", "GITHUB_EVENT_NAME",
    "GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_SHA",
    "GITHUB_EVENT_PATH", "GITHUB_RUN_ATTEMPT",
}) | frozenset(DEPLOYMENT_SETTINGS)


def status(operation, code, category=None):
    label = LABELS.get(operation, LABELS["check"])
    code = code if type(code) is int and 0 <= code <= 255 else 1
    outcome = "success" if code == 0 else "failure"
    suffix = f"; category {category}" if category in SAFE_ERROR_CATEGORIES else ""
    print(f"{label}: {outcome} (exit {code}{suffix})")
    return code


def clean_private_staging():
    for name in (".ci-front-door-private", ".ci-front-door-deploy-private"):
        private = ROOT / name
        if private.is_symlink():
            raise ValueError("invalid private staging")
        if private.exists():
            shutil.rmtree(private)


def run_private(operation, command, required=(), timeout=120, cleanup=None):
    def finish(code, category=None):
        if cleanup is not None:
            try:
                cleanup()
            except Exception:
                code, category = 1, "internal"
        return status(operation, code, category)

    if any(not os.environ.get(name, "").strip() for name in required):
        return finish(2, "configuration")
    if command is None:
        return finish(0)
    try:
        result = subprocess.run(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout, check=False,
            env={**{key: value for key, value in os.environ.items() if key in CHILD_ENVIRONMENT},
                 "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"},
        )
    except FileNotFoundError:
        return finish(127, "tool-unavailable")
    except subprocess.TimeoutExpired:
        return finish(124, "timeout")
    except KeyboardInterrupt:
        return finish(130, "interrupted")
    except (OSError, ValueError):
        return finish(2, "configuration")
    except Exception:
        return finish(1, "internal")
    code = result.returncode if result.returncode >= 0 else 128 - result.returncode
    if operation == "snapshot":
        lines = SNAPSHOT_STATUS.admitted(result.stdout, code)
        if lines is None and not code:
            return finish(1, "internal")
        for line in lines or ():
            print(line)
    if operation in DEPLOYMENT_STATUS.STAGES:
        lines = DEPLOYMENT_STATUS.admitted(result.stdout, code, operation)
        if lines is None and not code:
            return finish(1, "internal")
        for line in lines or ():
            print(line)
    category = None
    if code:
        output = result.stdout + b"\n" + result.stderr
        category = next((name for name, pattern in ERROR_CATEGORIES if pattern.search(output)), None)
    return finish(code, category)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in LABELS:
        return status("check", 2, "configuration")
    operation = args[0]
    pac = str(TOOLS / ("pac.exe" if os.name == "nt" else "pac"))
    commands = {
        "check": None,
        "install": None if Path(pac).exists() else [
            "dotnet", "tool", "install",
            "Microsoft.PowerApps.CLI.Tool", "--version", "1.52.1",
            "--tool-path", str(TOOLS),
        ],
        "authenticate": [
            pac, "auth", "create", "--name", "github", "--githubFederated",
            "--applicationId", os.environ.get("POWER_PLATFORM_APP_ID", ""),
            "--tenant", os.environ.get("POWER_PLATFORM_TENANT_ID", ""),
            "--environment", os.environ.get("POWER_PLATFORM_ENVIRONMENT_URL", ""),
        ],
        "whoami": [pac, "org", "who"],
        "solutions": [
            pac, "solution", "list", "--environment",
            os.environ.get("POWER_PLATFORM_ENVIRONMENT_URL", ""),
        ],
        "clear": [sys.executable, str(ROOT / "scripts/ci-front-door-snapshot.py"), "clear"],
        "snapshot": [sys.executable, str(ROOT / "scripts/ci-front-door-snapshot.py")],
        "deployment-check": [sys.executable, str(ROOT / "scripts/front-door-deploy.py"), "check"],
        "deployment-pack": [sys.executable, str(ROOT / "scripts/front-door-deploy.py"), "pack"],
        **{
            "deployment-" + action: [
                sys.executable, str(ROOT / "scripts/ci-front-door-release.py"), action,
            ] for action in ("deploy", "publish", "recover")
        },
    }
    required = () if operation == "clear" else SETTINGS
    if operation == "snapshot":
        required += ("GITHUB_TOKEN",)
    if operation in DEPLOYMENT_STATUS.STAGES:
        required = DEPLOYMENT_SETTINGS
    if operation in {"deployment-deploy", "deployment-publish", "deployment-recover"}:
        required += ("GITHUB_TOKEN",)
    return run_private(
        operation, commands[operation], required=required,
        timeout=3000 if operation in {"deployment-deploy", "deployment-publish", "deployment-recover"}
        else 1500 if operation == "snapshot" else 900 if operation == "deployment-pack"
        else 300 if operation == "install" else 120,
        cleanup=clean_private_staging if operation == "clear" else None,
    )


if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        code = status("check", 130, "interrupted")
    except Exception:
        code = status("check", 1, "internal")
    sys.exit(code)
