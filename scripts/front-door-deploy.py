#!/usr/bin/env python3
"""Prepare private deployment inputs; no import or publication operation."""

import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("snapshot", ROOT / "scripts/front-door-snapshot.py")
SNAPSHOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SNAPSHOT)
SETTINGS = (
    "POWER_PLATFORM_APP_ID", "POWER_PLATFORM_TENANT_ID",
    "POWER_PLATFORM_ENVIRONMENT_URL", "POWER_PLATFORM_COMPONENT_IDENTITIES",
    "POWER_PLATFORM_CONNECTION_BINDINGS", "ORDER_TOOLS_MCP_URL",
    "LOGISTICS_AGENT_CARD_URL", "FOUNDRY_PROJECT_ENDPOINT",
)
VARIABLE_INPUTS = (
    ("fd_OrderToolsMcpUrl", "ORDER_TOOLS_MCP_URL"),
    ("fd_LogisticsAgentCardUrl", "LOGISTICS_AGENT_CARD_URL"),
    ("fd_FoundryProjectEndpoint", "FOUNDRY_PROJECT_ENDPOINT"),
)
REFERENCES = ("fd_Foundry", "fd_OrderTools", "fd_Logistics")
PRIVATE = ".ci-front-door-deploy-private"
STATUS_SPEC = importlib.util.spec_from_file_location("deployment_status", ROOT / "scripts/ci-deployment-status.py")
STATUS = importlib.util.module_from_spec(STATUS_SPEC)
STATUS_SPEC.loader.exec_module(STATUS)


def require(condition):
    SNAPSHOT.require(condition, "configuration")


def https_url(value, host, path):
    require(type(value) is str and len(value) < 2048)
    parsed = urlsplit(value)
    require(parsed.scheme == "https" and parsed.hostname is not None
            and parsed.netloc == parsed.hostname
            and re.fullmatch(host, parsed.hostname) is not None
            and re.fullmatch(path, parsed.path) is not None
            and not parsed.query and not parsed.fragment
            and value == "https://" + parsed.hostname + parsed.path)


def validate_inputs(values, manifest):
    require(manifest["pacVersion"] == "1.52.1")
    require(type(values) is dict and set(values) == set(SETTINGS))
    require(all(type(value) is str and 0 < len(value) <= 48 * 1024
                and value == value.strip() for value in values.values()))
    for key in ("POWER_PLATFORM_APP_ID", "POWER_PLATFORM_TENANT_ID"):
        require(str(uuid.UUID(values[key])) == values[key])
    https_url(values["POWER_PLATFORM_ENVIRONMENT_URL"],
              r"[a-z0-9][a-z0-9-]{0,62}\.crm[0-9]*\.dynamics\.com", r"/?")
    app_host = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+azurecontainerapps\.io"
    https_url(values["ORDER_TOOLS_MCP_URL"], app_host, r"/mcp")
    https_url(values["LOGISTICS_AGENT_CARD_URL"], app_host, r"/\.well-known/agent-card\.json")
    https_url(values["FOUNDRY_PROJECT_ENDPOINT"],
              r"[a-z0-9][a-z0-9-]{0,62}\.services\.ai\.azure\.com",
              r"/api/projects/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
    identities = SNAPSHOT.load_json(values["POWER_PLATFORM_COMPONENT_IDENTITIES"])
    schema = SNAPSHOT.binding_schema(manifest)
    require(type(identities) is dict and set(identities) == {
        key for key, policy in schema.items() if policy["kind"] == "identity"
    })
    bindings = dict(identities)
    for variable, name in VARIABLE_INPUTS:
        key = "endpoint." + variable
        if key in schema:
            bindings[key] = values[name]
    SNAPSHOT.validate_bindings(bindings, schema)
    connections = SNAPSHOT.load_json(values["POWER_PLATFORM_CONNECTION_BINDINGS"])
    require(type(connections) is dict and set(connections) == set(REFERENCES))
    reference_rows = []
    for alias in REFERENCES:
        connection = connections[alias]
        require(type(connection) is dict and set(connection) == {"ConnectionId", "ConnectorId"})
        require(all(type(value) is str for value in connection.values()))
        expected = (
            "/providers/Microsoft.PowerApps/apis/shared_azureagentservice"
            if alias == "fd_Foundry" else
            identities["identity.connector." + (
                "order-tools" if alias == "fd_OrderTools" else "logistics"
            ) + ".api"]
        )
        require(connection["ConnectorId"] == expected)
        connection_id = connection["ConnectionId"]
        prefix = expected + "/connections/"
        identifier = connection_id[len(prefix):] if connection_id.startswith(prefix) else connection_id
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,255}", identifier) is not None)
        reference_rows.append({
            "LogicalName": identities["identity.reference." + alias],
            "ConnectionId": connection_id, "ConnectorId": expected,
        })
    require(len({row["ConnectionId"].casefold() for row in reference_rows}) == 3)
    settings = {
        "ConnectionReferences": reference_rows,
        "EnvironmentVariables": [
            {"SchemaName": variable, "Value": values[name]} for variable, name in VARIABLE_INPUTS
        ],
    }
    return bindings, settings


def native_tool_yaml(raw, policy):
    value = SNAPSHOT.load_yaml(raw.decode("utf-8"), policy)
    fields = ("kind", "authMode", "connectionReference", "connectorId", "operationId")
    require(type(value) is dict and value.get("kind") in {
        "ConnectorTool", "McpTool", "AgentToAgentTool",
    })
    require({"kind", "connectionReference", "connectorId", "operationId"} <= set(value)
            <= set(fields) | {"toolInputs"})
    layout = [{"prefix": field + ": ", "path": [field]} for field in fields if field in value]
    if "toolInputs" in value:
        require(value["kind"] == "ConnectorTool" and type(value["toolInputs"]) is list)
        layout.append({"literal": "toolInputs:"})
        for index, item in enumerate(value["toolInputs"]):
            require(type(item) is dict and set(item) == {"name", "value"}
                    and type(item["value"]) is dict
                    and set(item["value"]) == {"kind", "type", "defaultValue"})
            if index:
                layout.append({"literal": ""})
            layout.extend((
                {"prefix": "  - name: ", "path": ["toolInputs", index, "name"]},
                {"literal": "    value:"},
            ))
            layout.extend({"prefix": "      " + field + ": ",
                           "path": ["toolInputs", index, "value", field]}
                          for field in ("kind", "type", "defaultValue"))
    require(SNAPSHOT.same_tree(layout, policy["layout"]))
    lines = []
    for item in layout:
        if "literal" in item:
            lines.append(item["literal"])
            continue
        leaf = value
        for key in item["path"]:
            leaf = leaf[key]
        require(type(leaf) is str)
        lines.append(item["prefix"] + json.dumps(leaf, ensure_ascii=True))
    result = ("\n".join(lines) + "\n").encode()
    require(SNAPSHOT.same_tree(SNAPSHOT.load_yaml(result.decode(), policy), value))
    return result


def prepare(source, manifest, values):
    bindings, settings = validate_inputs(values, manifest)
    SNAPSHOT.require(source == SNAPSHOT.source_tree(manifest), "schema")
    files = SNAPSHOT.materialize_tree(source, manifest, bindings)
    deployment = copy.deepcopy(manifest)
    entries = [entry for entry in deployment["files"]
               if entry["input"] == "bots/{bot}/configuration.json"]
    require(len(entries) == 1 and entries[0]["format"] == "json")
    policy = entries[0]["schema"]["publishOnImport"]
    require(SNAPSHOT.same_tree(policy, {"$scalar": {"type": "boolean", "value": True}}))
    require(SNAPSHOT.same_tree(entries[0]["schema"]["publishOnCreate"], {
        "$scalar": {"type": "boolean", "value": False},
    }))
    path = SNAPSHOT.materialized_path(entries[0]["input"], bindings)
    configuration = SNAPSHOT.load_json(files[path])
    require(configuration["publishOnImport"] is True)
    configuration["publishOnImport"] = False
    files[path] = SNAPSHOT.json_bytes(configuration)
    policy["$scalar"]["value"] = False
    for entry in deployment["files"]:
        if entry["format"] == "yaml":
            path = SNAPSHOT.materialized_path(entry["input"], bindings)
            files[path] = native_tool_yaml(files[path], entry["schema"]["$yaml"])
        if entry["format"] == "xml" and entry["input"].startswith((
                "bots/", "botcomponents/", "environmentvariabledefinitions/", "Assets/")):
            path = SNAPSHOT.materialized_path(entry["input"], bindings)
            declaration = b"<?xml version='1.0' encoding='utf-8'?>\n"
            require(files[path].startswith(declaration))
            # Dataverse appends these entity roots into its customization XML.
            files[path] = files[path][len(declaration):]
    _, checked = SNAPSHOT.sanitize_tree(files, deployment)
    require(SNAPSHOT.same_tree(checked, bindings))
    return {"files": files, "manifest": deployment, "bindings": bindings, "settings": settings}


def recovery_action(stage, operation_state, published, intended, baseline, baseline_validated):
    require(stage in {"import", "verify", "publish"}
            and operation_state in {"succeeded", "failed", "pending", "unknown"}
            and type(baseline_validated) is bool)
    require(all(type(value) is str and re.fullmatch(r"[0-9a-f]{40}", value)
                for value in (intended, baseline)) and intended != baseline)
    require(published is None or (
        type(published) is str and re.fullmatch(r"[0-9a-f]{40}", published)
    ))
    if operation_state in {"pending", "unknown"} or published not in {intended, baseline}:
        return "operator"
    if stage != "publish":
        return "restore-draft" if published == baseline and baseline_validated else "operator"
    if published == intended:
        return "verify-intended"
    return "restore-and-publish" if baseline_validated else "operator"


def execute(args):
    result = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=300, check=False,
    )
    SNAPSHOT.require(result.returncode == 0, "tool")


def run_offline(root, values, command=execute, report=print, *, pack=True):
    root = Path(root)
    stage = STATUS.Reporter(report)
    private, owned = root / PRIVATE, False
    stage.start("preflight")
    try:
        require(not private.exists() and not private.is_symlink())
        manifest = SNAPSHOT.load_json((root / "solutions/front-door/manifest.json").read_bytes())
        require(manifest["pacVersion"] == "1.52.1")
        validate_inputs(values, manifest)
        if not pack:
            return
        stage.start("materialize")
        source = SNAPSHOT.read_tree(root / "solutions/front-door/source")
        prepared = prepare(source, manifest, values)
        private.mkdir(mode=0o700)
        owned = True
        materialized, repeated = private / "materialized", private / "repeated"
        SNAPSHOT.write_tree(materialized, prepared["files"])
        settings = private / "settings.json"
        with os.fdopen(os.open(settings, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(SNAPSHOT.json_bytes(prepared["settings"]))
        pac = (
            Path.home() / ".copilot/tools/pac-1.52.1/pac" if sys.platform == "darwin" else
            root / ".ci-power-platform-tools/pac"
        )
        archive = private / "deployment.zip"
        stage.start("pack")
        command([str(pac), "solution", "pack", "--zipfile", str(archive),
                 "--folder", str(materialized), "--packagetype", "Unmanaged"])
        SNAPSHOT.validate_archive(archive, prepared["manifest"], prepared["bindings"])
        stage.start("roundtrip")
        command([str(pac), "solution", "unpack", "--zipfile", str(archive),
                 "--folder", str(repeated), "--packagetype", "Unmanaged"])
        tree = SNAPSHOT.read_tree(repeated)
        SNAPSHOT.verify_round_trip(prepared["files"], tree, prepared["manifest"], prepared["bindings"])
        require(SNAPSHOT.same_tree(
            SNAPSHOT.sanitize_tree(tree, prepared["manifest"])[1], prepared["bindings"],
        ))
    except BaseException as error:
        stage.failure(error)
        raise
    finally:
        stage.start("cleanup")
        try:
            if owned:
                require(private.is_dir() and not private.is_symlink())
                shutil.rmtree(private)
        except BaseException as error:
            stage.failure(error)
            raise
        stage.success()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args not in (["check"], ["pack"]):
        return 2
    try:
        run_offline(ROOT, {key: os.environ[key] for key in SETTINGS if key in os.environ},
                    pack=args == ["pack"])
        return 0
    except KeyboardInterrupt:
        return 130
    except BaseException:
        return 1


if __name__ == "__main__":
    sys.exit(main())
