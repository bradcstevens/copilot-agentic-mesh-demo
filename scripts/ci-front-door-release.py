#!/usr/bin/env python3
"""Manually deploy, publish or restore reviewed source in the CI sandbox."""

import base64
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment", ROOT / "scripts/front-door-deploy.py")
D = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(D)
S = D.SNAPSHOT
OPERATIONS = frozenset({"deploy", "publish", "recover"})


def require(value):
    S.require(value, "configuration")


def revision(value):
    require(type(value) is str and re.fullmatch(r"[0-9a-f]{40}", value) is not None)
    return value


def dispatch(env, inputs, operation):
    require(operation in OPERATIONS and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and env.get("GITHUB_RUN_ATTEMPT") == "1"
            and env.get("GITHUB_SERVER_URL") == "https://github.com"
            and re.fullmatch(r"refs/heads/(?:main|issue-[A-Za-z0-9._-]+)", env.get("GITHUB_REF", ""))
            and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", env.get("GITHUB_REPOSITORY", ""))
            and bool(env.get("GITHUB_TOKEN", "").strip()))
    require(type(inputs) is dict and set(inputs) == {
        "operation", "source_revision", "baseline_revision",
        "settings_confirmed", "recovery_confirmed",
    })
    require(all(type(value) is str for value in inputs.values()))
    require(inputs["operation"] == operation and inputs["settings_confirmed"] == "true"
            and inputs["recovery_confirmed"] in {"true", "false"})
    require(operation != "recover" or inputs["recovery_confirmed"] == "true")
    head = revision(env.get("GITHUB_SHA"))
    baseline = revision(inputs["baseline_revision"])
    intended = revision(inputs["source_revision"] or head)
    return (baseline if operation == "recover" else intended), baseline


def execute(args, *, root, env):
    result = subprocess.run(args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    S.require(result.returncode == 0, "tool")
    return result.stdout


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, *, bearer=None, form=None):
    headers = {"Accept": "application/json"}
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.build_opener(NoRedirect).open(request, timeout=60) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    require(len(raw) <= 2 * 1024 * 1024)
    return S.load_json(raw)


def federated_reader(env, values):
    url = env.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme == "https" and parsed.hostname is not None
            and parsed.hostname.endswith(".actions.githubusercontent.com")
            and parsed.netloc == parsed.hostname and not parsed.fragment)
    response = request_json(
        url + ("&" if parsed.query else "?") + urllib.parse.urlencode({
            "audience": "api://AzureADTokenExchange",
        }), bearer=env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN"),
    )
    assertion = response["value"]
    require(type(assertion) is str and len(assertion) < 32768 and len(assertion.split(".")) == 3)
    payload = assertion.split(".")[1]
    claims = S.load_json(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    require(claims.get("environment") == "copilot-studio-test"
            and all(claims.get(key) == env[name] for key, name in (
                ("repository", "GITHUB_REPOSITORY"), ("ref", "GITHUB_REF"), ("sha", "GITHUB_SHA"),
            )))
    target = values["POWER_PLATFORM_ENVIRONMENT_URL"].rstrip("/")
    response = request_json(
        "https://login.microsoftonline.com/" + values["POWER_PLATFORM_TENANT_ID"] + "/oauth2/v2.0/token",
        form={"client_id": values["POWER_PLATFORM_APP_ID"], "grant_type": "client_credentials",
              "scope": target + "/.default",
              "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
              "client_assertion": assertion},
    )
    token = response["access_token"]
    require(type(token) is str and 0 < len(token) < 32768)

    def read(path, query=None):
        require(type(path) is str and re.fullmatch(r"[A-Za-z0-9_()/=-]+", path))
        return request_json(target + "/api/data/v9.2/" + path + (
            "?" + urllib.parse.urlencode(query) if query else ""
        ), bearer=token)
    return read


def rows(read, table, select, filter_value=None):
    query = {"$select": select}
    if filter_value is not None:
        query["$filter"] = filter_value
    response = read(table, query)
    require(type(response) is dict and set(response) <= {"@odata.context", "value"}
            and type(response.get("value")) is list and len(response["value"]) <= 64)
    fields = set(select.split(","))
    for row in response["value"]:
        require(type(row) is dict and fields <= set(row) <= fields | {"@odata.etag"})
        for field in fields & {
            "botid", "roleid", "ownerid", "systemuserid", "applicationid", "connectionreferenceid",
            "environmentvariabledefinitionid", "environmentvariablevalueid",
        }:
            require(type(row[field]) is str and str(uuid.UUID(row[field])) == row[field])
    return response["value"]


def publication_record(read, bindings):
    result = rows(read, "bots", "botid,schemaname,publishedon",
                  "schemaname eq '" + bindings["identity.bot"] + "'")
    require(len(result) == 1 and result[0]["schemaname"] == bindings["identity.bot"])
    require(str(uuid.UUID(result[0]["botid"])) == result[0]["botid"])
    marker = result[0]["publishedon"]
    require(marker is None or (
        type(marker) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,7})?Z", marker)
    ))
    return result[0]


def verify_identity(read, values):
    identity = read("WhoAmI")
    fields = {"UserId", "OrganizationId", "BusinessUnitId"}
    require(type(identity) is dict and fields <= set(identity) <= fields | {"@odata.context"})
    require(all(type(identity[key]) is str and str(uuid.UUID(identity[key])) == identity[key]
                for key in fields))
    user = identity["UserId"]
    record = read("systemusers(" + user + ")", {"$select": "ownerid,systemuserid,applicationid"})
    require(type(record) is dict and set(record) <= {
        "@odata.context", "@odata.etag", "ownerid", "systemuserid", "applicationid",
    } and record["ownerid"] == record["systemuserid"] == user
            and record["applicationid"] == values["POWER_PLATFORM_APP_ID"])
    roles = rows(read, "systemusers(" + user + ")/systemuserroles_association", "roleid,name")
    require(len(roles) == 1 and roles[0]["name"] == "System Customizer")


def verify_settings(read, prepared):
    for row in prepared["settings"]["ConnectionReferences"]:
        actual = rows(read, "connectionreferences",
                      "connectionreferenceid,connectionreferencelogicalname,connectionid,connectorid",
                      "connectionreferencelogicalname eq '" + row["LogicalName"] + "'")
        require(len(actual) == 1 and all(actual[0][field] == row[key] for field, key in (
            ("connectionreferencelogicalname", "LogicalName"),
            ("connectionid", "ConnectionId"), ("connectorid", "ConnectorId"),
        )))
    for row in prepared["settings"]["EnvironmentVariables"]:
        definitions = rows(read, "environmentvariabledefinitions", "environmentvariabledefinitionid,schemaname",
                           "schemaname eq '" + row["SchemaName"] + "'")
        require(len(definitions) == 1)
        identifier = definitions[0]["environmentvariabledefinitionid"]
        require(str(uuid.UUID(identifier)) == identifier)
        actual = rows(read, "environmentvariablevalues", "environmentvariablevalueid,value",
                      "_environmentvariabledefinitionid_value eq " + identifier)
        require(len(actual) == 1 and actual[0]["value"] == row["Value"])


def verify_target_tree(files, prepared, *, published=False):
    require(type(published) is bool)
    files = dict(files)
    if published:
        name = "bots/" + prepared["bindings"]["identity.bot"] + "/configuration.json"
        actual = S.load_json(files[name])
        expected = S.load_json(prepared["files"][name])
        require(type(actual) is dict)
        if actual.get("publishOnImport") is True and expected["publishOnImport"] is False:
            actual["publishOnImport"] = False
            require(S.same_tree(actual, expected))
            files[name] = prepared["files"][name]
    name = "Assets/botcomponent_connectionreferenceset.xml"
    entry = next(item for item in prepared["manifest"]["files"] if item["input"] == name)
    actual, expected = S.parse_file(files[name], entry), S.parse_file(prepared["files"][name], entry)
    require(S.same_tree({key: value for key, value in actual.items() if key != "children"},
                        {key: value for key, value in expected.items() if key != "children"}))
    remaining = list(expected["children"])
    for edge in actual["children"]:
        matches = [index for index, value in enumerate(remaining) if S.same_tree(edge, value)]
        require(len(matches) == 1)
        remaining.pop(matches[0])
    require(not remaining)
    # Server exports can reorder this exact, unordered four-edge relation.
    files[name] = prepared["files"][name]
    for alias in ("logistics", "order-tools"):
        pattern = "Connectors/{connector." + alias + "}.xml"
        entry = next(item for item in prepared["manifest"]["files"] if item["input"] == pattern)
        name = S.materialized_path(pattern, prepared["bindings"])
        actual = S.parse_file(files[name], entry)
        expected = S.parse_file(prepared["files"][name], entry)
        colors = [child for child in actual["children"] if child["tag"] == "iconbrandcolor"]
        expected_colors = [child for child in expected["children"] if child["tag"] == "iconbrandcolor"]
        require(len(colors) == len(expected_colors) == 1)
        if expected_colors[0]["text"] is None and colors[0]["text"] == "#007ee5":
            colors[0]["text"] = None
        require(S.same_tree(actual, expected))
        files[name] = prepared["files"][name]
        pattern = "Connectors/{connector." + alias + "}_policytemplateinstances.json"
        entry = next(item for item in prepared["manifest"]["files"] if item["input"] == pattern)
        name = S.materialized_path(pattern, prepared["bindings"])
        if S.parse_file(prepared["files"][name], entry) is None and S.parse_file(files[name], entry) == []:
            files[name] = prepared["files"][name]
    S.verify_round_trip(prepared["files"], files, prepared["manifest"], prepared["bindings"])


def run(root, environ, operation, command=execute, reader=None, report=print):
    root, env = Path(root), dict(environ)
    stage = D.STATUS.Reporter(report)
    private, owned = root / D.PRIVATE, False
    stage.start("preflight")
    try:
        require(not private.exists() and not private.is_symlink())
        event = S.load_json(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
        intended, baseline = dispatch(env, event["inputs"], operation)
        values = {key: env[key] for key in D.SETTINGS}
        env.update({
            "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + base64.b64encode(
                ("x-access-token:" + env["GITHUB_TOKEN"]).encode(),
            ).decode(),
            "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": os.devnull,
        })

        def call(*args):
            return command(list(args), root=root, env=env)

        require(call("git", "rev-parse", "HEAD").decode().strip() == env["GITHUB_SHA"])
        require(call("git", "remote", "get-url", "origin").decode().strip().removesuffix(".git")
                == "https://github.com/" + env["GITHUB_REPOSITORY"])
        packages = []
        for label, sha in (("intended", intended), ("baseline", baseline)):
            call("git", "fetch", "--no-tags", "--depth=1", "origin", sha)
            prefix = sha + ":solutions/front-door/"
            manifest = S.load_json(call("git", "show", prefix + "manifest.json"))
            source = {path: call("git", "show", prefix + "source/" + path)
                      for path in S.source_tree(manifest)}
            packages.append((label, D.prepare(source, manifest, values)))
        require(S.same_tree(S.binding_schema(packages[0][1]["manifest"]),
                            S.binding_schema(packages[1][1]["manifest"])))
        require(set(packages[0][1]["files"]) == set(packages[1][1]["files"]))
        private.mkdir(mode=0o700)
        owned = True
        pac = str(Path.home() / ".copilot/tools/pac-1.52.1/pac" if sys.platform == "darwin"
                  else root / ".ci-power-platform-tools/pac")
        stage.start("materialize")
        for label, prepared in packages:
            folder = private / label
            folder.mkdir(mode=0o700)
            S.write_tree(folder / "source", prepared["files"])
            with os.fdopen(os.open(folder / "settings.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(S.json_bytes(prepared["settings"]))
        stage.start("pack")
        for label, prepared in packages:
            folder = private / label
            call(pac, "solution", "pack", "--zipfile", str(folder / "solution.zip"),
                 "--folder", str(folder / "source"), "--packagetype", "Unmanaged")
            S.validate_archive(folder / "solution.zip", prepared["manifest"], prepared["bindings"])
        stage.start("roundtrip")
        for label, prepared in packages:
            folder = private / label
            call(pac, "solution", "unpack", "--zipfile", str(folder / "solution.zip"),
                 "--folder", str(folder / "roundtrip"), "--packagetype", "Unmanaged")
            S.verify_round_trip(prepared["files"], S.read_tree(folder / "roundtrip"),
                                prepared["manifest"], prepared["bindings"])

        stage.start("target")
        read = reader if reader is not None else federated_reader(env, values)
        verify_identity(read, values)
        before = publication_record(read, packages[0][1]["bindings"])
        target = values["POWER_PLATFORM_ENVIRONMENT_URL"]

        def verify_graph(prepared, label):
            archive, folder = private / (label + ".zip"), private / label
            call(pac, "solution", "export", "--environment", target, "--name", "FrontDoor",
                 "--path", str(archive), "--managed", "false", "--overwrite")
            S.validate_archive(archive, prepared["manifest"], prepared["bindings"])
            call(pac, "solution", "unpack", "--zipfile", str(archive),
                 "--folder", str(folder), "--packagetype", "Unmanaged")
            verify_target_tree(S.read_tree(folder), prepared, published=(
                before["publishedon"] is not None if label == "before" else operation == "publish"
            ))
            verify_settings(read, prepared)

        prepared = packages[0][1]
        if operation == "publish":
            verify_graph(prepared, "before")
        elif operation == "deploy":
            verify_graph(packages[1][1], "before")
        stage.start("import" if operation == "deploy" else operation)
        if operation == "publish":
            call(pac, "copilot", "publish", "--environment", target,
                 "--bot", before["botid"])
        else:
            folder = private / "intended"
            call(pac, "solution", "import", "--environment", target,
                 "--path", str(folder / "solution.zip"), "--settings-file", str(folder / "settings.json"))
        stage.start("verify")
        after = publication_record(read, prepared["bindings"])
        require(after["botid"] == before["botid"])
        require((after["publishedon"] is not None and after["publishedon"] != before["publishedon"])
                if operation == "publish" else after["publishedon"] == before["publishedon"])
        verify_graph(prepared, "after")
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


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2 and sys.argv[1] in OPERATIONS)
        run(ROOT, os.environ, sys.argv[1])
    except KeyboardInterrupt:
        sys.exit(130)
    except BaseException:
        sys.exit(1)
