#!/usr/bin/env python3.12
"""Verify deployment preparation and transactions without live changes."""

import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import uuid
import zipfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("deployment", ROOT / "scripts/front-door-deploy.py")
DEPLOY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DEPLOY)
sys.path.insert(0, str(ROOT / ".github/scripts"))
from workflow_rules import workflow_findings
LIVE_SPEC = importlib.util.spec_from_file_location("release", ROOT / "scripts/ci-front-door-release.py")
LIVE = importlib.util.module_from_spec(LIVE_SPEC)
LIVE_SPEC.loader.exec_module(LIVE)


def fixture():
    manifest = json.loads((ROOT / "solutions/front-door/manifest.json").read_bytes())
    identities = {}
    for index, (key, policy) in enumerate(DEPLOY.SNAPSHOT.binding_schema(manifest).items(), 1):
        if policy["kind"] != "identity":
            continue
        identities[key] = (
            str(uuid.UUID(int=index)) if policy["form"] == "guid" else
            "/providers/Microsoft.PowerApps/apis/shared_test_" + str(index)
            if policy["form"] == "api" else "test_component_" + str(index).zfill(2)
        )
    connections = {
        "fd_Foundry": {"ConnectionId": "test_foundry", "ConnectorId":
                       "/providers/Microsoft.PowerApps/apis/shared_azureagentservice"},
        "fd_OrderTools": {"ConnectionId": "test_orders", "ConnectorId":
                          identities["identity.connector.order-tools.api"]},
        "fd_Logistics": {"ConnectionId": "test_logistics", "ConnectorId":
                         identities["identity.connector.logistics.api"]},
    }
    values = {
        "POWER_PLATFORM_APP_ID": str(uuid.UUID(int=101)),
        "POWER_PLATFORM_TENANT_ID": str(uuid.UUID(int=102)),
        "POWER_PLATFORM_ENVIRONMENT_URL": "https://test" + ".crm.dynamics.com",
        "POWER_PLATFORM_COMPONENT_IDENTITIES": json.dumps(identities),
        "POWER_PLATFORM_CONNECTION_BINDINGS": json.dumps(connections),
        "ORDER_TOOLS_MCP_URL": "https://orders.test" + ".azurecontainerapps.io/mcp",
        "LOGISTICS_AGENT_CARD_URL": "https://logistics.test" + ".azurecontainerapps.io/.well-known/agent-card.json",
        "FOUNDRY_PROJECT_ENDPOINT": "https://test." + "services.ai.azure.com/api/projects/test",
    }
    return manifest, DEPLOY.SNAPSHOT.source_tree(manifest), values


class WorkflowPolicyTests(unittest.TestCase):
    workflow = """on:
  workflow_dispatch:
permissions: {}
concurrency:
  group: front-door-deploy-test
  cancel-in-progress: false
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: copilot-studio-test
    permissions:
      contents: read
      id-token: write
    env:
      POWER_PLATFORM_APP_ID: ${{ secrets.POWER_PLATFORM_APP_ID }}
    steps:
      - run: python3 scripts/ci-private-command.py deployment-deploy
      - if: ${{ always() }}
        run: python3 scripts/ci-private-command.py clear
"""

    def test_only_manual_sandbox_mutations_with_unconditional_cleanup_are_admitted(self):
        self.assertEqual(list(workflow_findings(
            self.workflow, job_kinds={"deploy": "quiet-wrapper"},
        )), [])

    def test_automatic_unknown_and_flow_trigger_forms_are_rejected(self):
        for trigger in ("push", "pull_request", "schedule", "workflow_run",
                        "workflow_call", "future_event"):
            for entry in ("on:\n  workflow_dispatch:\n  " + trigger + ":\n",
                          "on: [workflow_dispatch, " + trigger + "]\n"):
                text = self.workflow.replace("on:\n  workflow_dispatch:\n", entry)
                self.assertTrue(any("[workflow-deployment]" in message
                                    for _, message in workflow_findings(
                                        text, job_kinds={"deploy": "quiet-wrapper"},
                                    )), trigger)

    def test_target_cleanup_and_concurrency_cannot_be_weakened(self):
        probes = (
            self.workflow.replace("copilot-studio-test", "copilot-studio"),
            self.workflow.replace("copilot-studio-test", "${{ inputs.target }}"),
            self.workflow.replace("cancel-in-progress: false", "cancel-in-progress: true"),
            self.workflow.replace("if: ${{ always() }}", "if: ${{ success() }}"),
            self.workflow.replace("if: ${{ always() }}", "if: always() && success()"),
            self.workflow.replace("        run: python3 scripts/ci-private-command.py clear\n", ""),
        )
        for text in probes:
            with self.subTest(text=text):
                self.assertTrue(any("[workflow-deployment]" in message
                                    for _, message in workflow_findings(
                                        text, job_kinds={"deploy": "quiet-wrapper"},
                                    )))


class PreparationTests(unittest.TestCase):
    def test_tool_data_uses_native_block_yaml_and_preserves_every_reviewed_field(self):
        manifest, source, values = fixture()
        prepared = DEPLOY.prepare(source, manifest, values)
        for entry in manifest["files"]:
            if entry["format"] != "yaml":
                continue
            with self.subTest(member=entry["input"]):
                path = DEPLOY.SNAPSHOT.materialized_path(entry["input"], prepared["bindings"])
                raw = prepared["files"][path]
                self.assertTrue(raw.startswith(b"kind: "), "JSON-form tool data is not registered")
                self.assertEqual(
                    DEPLOY.SNAPSHOT.parse_file(raw, entry),
                    DEPLOY.SNAPSHOT.parse_file(
                        DEPLOY.SNAPSHOT.encode(entry, prepared["bindings"]), entry,
                    ),
                )

    def test_unknown_native_tool_layout_is_rejected_before_materialization(self):
        manifest, source, values = fixture()
        for change in ({"literal": "!future native tag"},
                       {"prefix": "future: ", "path": ["kind"]}):
            changed = copy.deepcopy(manifest)
            entry = next(item for item in changed["files"] if item["format"] == "yaml")
            entry["schema"]["$yaml"]["layout"][0] = change
            with self.subTest(change=change), self.assertRaises(ValueError):
                DEPLOY.prepare(source, changed, values)

    def test_native_publication_flag_requires_published_readback_and_exact_remaining_fields(self):
        manifest, source, values = fixture()
        prepared = DEPLOY.prepare(source, manifest, values)
        files = dict(prepared["files"])
        name = next(name for name in files if name.endswith("/configuration.json"))
        configuration = json.loads(files[name])
        configuration["publishOnImport"] = True
        files[name] = DEPLOY.SNAPSHOT.json_bytes(configuration)
        with self.assertRaises(ValueError):
            LIVE.verify_target_tree(files, prepared)
        LIVE.verify_target_tree(files, prepared, published=True)
        for field, value in (("publishOnImport", "true"), ("future", True)):
            changed = dict(configuration)
            changed[field] = value
            files[name] = DEPLOY.SNAPSHOT.json_bytes(changed)
            with self.subTest(field=field), self.assertRaises(ValueError):
                LIVE.verify_target_tree(files, prepared, published=True)

    def test_source_control_entity_members_start_with_elements_for_the_importer(self):
        manifest, source, values = fixture()
        prepared = DEPLOY.prepare(source, manifest, values)
        roots = (
            ("bots/", b"<bot "),
            ("botcomponents/", b"<botcomponent "),
            ("environmentvariabledefinitions/", b"<environmentvariabledefinition "),
            ("Assets/", b"<botcomponent_connectionreferenceset>"),
        )
        for prefix, root in roots:
            members = [raw for name, raw in prepared["files"].items()
                       if name.startswith(prefix) and name.endswith(".xml")]
            self.assertTrue(members)
            for raw in members:
                self.assertTrue(raw.startswith(root), prefix)
        self.assertEqual(DEPLOY.SNAPSHOT.sanitize_tree(
            prepared["files"], prepared["manifest"],
        )[1], prepared["bindings"])

    def test_complete_source_is_materialized_without_implicit_publication(self):
        manifest, source, values = fixture()
        original = copy.deepcopy((manifest, source, values))
        prepared = DEPLOY.prepare(source, manifest, values)
        self.assertEqual((manifest, source, values), original)
        configuration = next(raw for name, raw in prepared["files"].items()
                             if name.endswith("/configuration.json"))
        self.assertIs(json.loads(configuration)["publishOnImport"], False)
        variables = prepared["settings"]["EnvironmentVariables"]
        self.assertEqual(variables, [
            {"SchemaName": "fd_OrderToolsMcpUrl", "Value": values["ORDER_TOOLS_MCP_URL"]},
            {"SchemaName": "fd_LogisticsAgentCardUrl", "Value": values["LOGISTICS_AGENT_CARD_URL"]},
            {"SchemaName": "fd_FoundryProjectEndpoint", "Value": values["FOUNDRY_PROJECT_ENDPOINT"]},
        ])
        self.assertEqual(len(prepared["settings"]["ConnectionReferences"]), 3)
        self.assertEqual(DEPLOY.SNAPSHOT.sanitize_tree(
            prepared["files"], prepared["manifest"],
        )[1], prepared["bindings"])

    def test_unknown_missing_duplicate_and_wrong_type_settings_are_rejected(self):
        manifest, source, values = fixture()
        probes = []
        for key in values:
            missing = dict(values)
            del missing[key]
            probes.append(missing)
            for value in ("", " ", None, [], {}, True, values[key] + "\n"):
                probes.append({**values, key: value})
        probes.append({**values, "UNKNOWN_FUTURE_SETTING": "private"})
        for name in ("POWER_PLATFORM_COMPONENT_IDENTITIES", "POWER_PLATFORM_CONNECTION_BINDINGS"):
            probes.extend({**values, name: raw} for raw in (
                "{}", "[]", "null", '{"unknown":"private"}',
                '{"fd_Foundry":{},"fd_Foundry":{}}',
            ))
        for probe in probes:
            with self.subTest(keys=tuple(probe)):
                with self.assertRaises((ValueError, TypeError)):
                    DEPLOY.prepare(source, manifest, probe)

    def test_wrong_connector_alias_collisions_and_unknown_binding_members_fail(self):
        manifest, source, values = fixture()
        original = json.loads(values["POWER_PLATFORM_CONNECTION_BINDINGS"])
        for alias in ("fd_Foundry", "fd_OrderTools", "fd_Logistics"):
            for change in (
                {"ConnectorId": "/providers/Microsoft.PowerApps/apis/shared_future"},
                {"ConnectionId": "private\n::notice::private"},
                {"Unknown": "private"}, {"ConnectionId": "https://private.example.test"},
            ):
                connections = copy.deepcopy(original)
                connections[alias].update(change)
                with self.subTest(alias=alias, fields=tuple(change)), self.assertRaises(ValueError):
                    DEPLOY.prepare(source, manifest, {
                        **values, "POWER_PLATFORM_CONNECTION_BINDINGS": json.dumps(connections),
                    })
        identities = json.loads(values["POWER_PLATFORM_COMPONENT_IDENTITIES"])
        identities["identity.component.order-tools"] = identities["identity.bot"].upper()
        with self.assertRaises(ValueError):
            DEPLOY.prepare(source, manifest, {
                **values, "POWER_PLATFORM_COMPONENT_IDENTITIES": json.dumps(identities),
            })

    def test_endpoint_shape_is_an_allowlist_not_a_sensitive_pattern_filter(self):
        manifest, source, values = fixture()
        for key in ("ORDER_TOOLS_MCP_URL", "LOGISTICS_AGENT_CARD_URL", "FOUNDRY_PROJECT_ENDPOINT"):
            for endpoint in (
                values[key] + "?query=private", values[key] + "#private",
                values[key].replace("https://", "http://"),
                values[key].replace("https://", "https://private@"),
                values[key].replace(".io/", ".io:443/").replace(".com/", ".com:443/"),
                "https://future.example.test/unknown",
                values[key].replace("https://", 'https://\U0000202e'),
            ):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    DEPLOY.prepare(source, manifest, {**values, key: endpoint})

    def test_no_other_literal_override_or_source_drift_is_admitted(self):
        manifest, source, values = fixture()
        for key in ("publishOnImport", "publishOnCreate"):
            changed = copy.deepcopy(manifest)
            entry = next(item for item in changed["files"]
                         if item["input"] == "bots/{bot}/configuration.json")
            entry["schema"][key]["$scalar"]["value"] = "false"
            with self.assertRaises(ValueError):
                DEPLOY.prepare(source, changed, values)
        changed = dict(source)
        name = next(name for name in source if name.endswith("/configuration.json"))
        changed[name] = source[name] + b" "
        with self.assertRaises(ValueError) as rejected:
            DEPLOY.prepare(changed, manifest, values)
        self.assertEqual(rejected.exception.category, "schema")

    def test_recovery_requires_terminal_observed_state_not_command_exit(self):
        baseline, intended = "b" * 40, "a" * 40
        cases = [
            ("import", "failed", baseline, True, "restore-draft"),
            ("verify", "succeeded", baseline, True, "restore-draft"),
            ("import", "failed", intended, True, "operator"),
            ("publish", "failed", intended, True, "verify-intended"),
            ("publish", "succeeded", intended, True, "verify-intended"),
            ("publish", "failed", baseline, True, "restore-and-publish"),
            ("publish", "failed", baseline, False, "operator"),
            ("publish", "unknown", intended, True, "operator"),
            ("import", "pending", baseline, True, "operator"),
            ("publish", "failed", None, True, "operator"),
            ("publish", "failed", "c" * 40, True, "operator"),
        ]
        for stage, state, observed, validated, expected in cases:
            with self.subTest(stage=stage, state=state, expected=expected):
                self.assertEqual(DEPLOY.recovery_action(
                    stage, state, observed, intended, baseline, validated,
                ), expected)
        with self.assertRaises(ValueError):
            DEPLOY.recovery_action("future", "failed", baseline, intended, baseline, True)

    def test_initial_creation_cannot_bypass_separate_publication(self):
        manifest, _, values = fixture()
        entry = next(item for item in manifest["files"]
                     if item["input"] == "bots/{bot}/configuration.json")
        entry["schema"]["publishOnCreate"]["$scalar"]["value"] = True
        with self.assertRaises(ValueError):
            DEPLOY.prepare(DEPLOY.SNAPSHOT.source_tree(manifest), manifest, values)


class OfflinePackagingTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / ("deploy-package-" + uuid.uuid4().hex + ".local")
        self.root.mkdir()
        self.manifest, self.source, self.values = fixture()
        definition = self.root / "solutions/front-door/manifest.json"
        definition.parent.mkdir(parents=True)
        definition.write_bytes(DEPLOY.SNAPSHOT.json_bytes(self.manifest))
        DEPLOY.SNAPSHOT.write_tree(self.root / "solutions/front-door/source", self.source)
        self.calls, self.records = [], []
        self.failure = None

    def tearDown(self):
        shutil.rmtree(self.root)

    def command(self, args):
        self.calls.append(args)
        operation = args[2]
        self.assertIn(operation, ("pack", "unpack"))
        if self.failure == "cancel" and operation == "pack":
            raise KeyboardInterrupt("PRIVATE-ENDPOINT")
        if self.failure == operation:
            raise RuntimeError("PRIVATE-ENDPOINT")
        archive = Path(args[args.index("--zipfile") + 1])
        directory = Path(args[args.index("--folder") + 1])
        if operation == "pack":
            settings = DEPLOY.SNAPSHOT.load_json((archive.parent / "settings.json").read_bytes())
            self.assertEqual(len(settings["ConnectionReferences"]), 3)
            self.assertEqual((archive.parent.stat().st_mode & 0o777), 0o700)
            self.assertEqual(((archive.parent / "settings.json").stat().st_mode & 0o777), 0o600)
            self.assertEqual(DEPLOY.SNAPSHOT.read_tree(directory), self.prepared["files"])
            with zipfile.ZipFile(archive, "w") as packed:
                for entry in self.prepared["manifest"]["archive"]:
                    name = DEPLOY.SNAPSHOT.materialized_path(entry, self.prepared["bindings"])
                    packed.writestr(name, b"synthetic PAC archive member")
        else:
            DEPLOY.SNAPSHOT.write_tree(directory, self.prepared["files"])
            if self.failure == "drift":
                path = next(p for p in directory.rglob("configuration.json"))
                value = json.loads(path.read_bytes())
                value["publishOnImport"] = True
                path.write_bytes(DEPLOY.SNAPSHOT.json_bytes(value))

    def invoke(self):
        self.prepared = DEPLOY.prepare(self.source, self.manifest, self.values)
        DEPLOY.run_offline(self.root, self.values, self.command, self.records.append)

    def test_offline_roundtrip_has_no_live_operation_and_always_removes_inputs(self):
        self.invoke()
        self.invoke()
        self.assertEqual([args[2] for args in self.calls], ["pack", "unpack", "pack", "unpack"])
        self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
        self.assertNotIn("PRIVATE", "\n".join(self.records))

    def test_pack_unpack_and_comparison_failures_never_leave_private_inputs(self):
        for failure in ("pack", "unpack", "drift"):
            self.failure = failure
            with self.subTest(failure=failure):
                with self.assertRaises((ValueError, RuntimeError)):
                    self.invoke()
            self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
            self.assertNotIn("PRIVATE", "\n".join(self.records))

    def test_foreign_staging_and_symlinks_are_not_adopted_or_deleted(self):
        private = self.root / DEPLOY.PRIVATE
        private.mkdir()
        marker = private / "foreign"
        marker.write_text("foreign")
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(marker.read_text(), "foreign")
        shutil.rmtree(private)
        foreign = self.root / "foreign"
        foreign.mkdir()
        private.symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertTrue(private.is_symlink())

    def test_interruption_reports_only_its_stage_and_removes_private_inputs(self):
        self.failure = "cancel"
        with self.assertRaises(KeyboardInterrupt):
            self.invoke()
        self.assertIn("deployment pack: failure (interrupted)", self.records)
        self.assertEqual(self.records[-2:], [
            "deployment cleanup: started", "deployment cleanup: success",
        ])
        self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
        self.assertNotIn("PRIVATE", "\n".join(self.records))


class RuntimeTransactionTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / ("deploy-runtime-" + uuid.uuid4().hex + ".local")
        self.root.mkdir()
        manifest, _, self.values = fixture()
        self.head, self.baseline, self.stale = "a" * 40, "b" * 40, "c" * 40
        self.revisions = {}
        for revision, label in ((self.head, "candidate"), (self.baseline, "baseline"),
                                (self.stale, "stale")):
            version = copy.deepcopy(manifest)
            configuration = next(entry for entry in version["files"]
                                 if entry["input"] == "bots/{bot}/configuration.json")
            configuration["schema"]["agentSettings"]["instructions"]["segments"][0]["value"] = {
                "$scalar": {"type": "string", "value": "Synthetic " + label + " instructions."},
            }
            bot = next(entry for entry in version["files"] if entry["input"] == "bots/{bot}/bot.xml")
            next(child for child in bot["schema"]["children"] if child["tag"] == "name")["text"] = (
                "Front Door " + label
            )
            source = DEPLOY.SNAPSHOT.source_tree(version)
            self.revisions[revision] = version, source, DEPLOY.prepare(source, version, self.values)
        self.manifest, self.source, self.prepared = self.revisions[self.head]
        self.baseline_prepared = self.revisions[self.baseline][2]
        self.target_files = dict(self.baseline_prepared["files"])
        self.target_settings = copy.deepcopy(self.baseline_prepared["settings"])
        self.archives, self.imported_files = {}, []
        self.published_files, self.publish_count = None, 0
        self.event = self.root / "event.json"
        self.inputs = {
            "operation": "deploy", "source_revision": "", "baseline_revision": self.baseline,
            "settings_confirmed": "true", "recovery_confirmed": "false",
        }
        self.env = {
            **self.values, "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REF": "refs/heads/issue-test", "GITHUB_SHA": self.head,
            "GITHUB_REPOSITORY": "example/demo", "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_TOKEN": "synthetic-token", "GITHUB_EVENT_PATH": str(self.event),
        }
        self.calls, self.records = [], []
        self.marker, self.failure = None, None

    def tearDown(self):
        shutil.rmtree(self.root)

    def archive(self, path, files):
        self.archives[path] = dict(files)
        with zipfile.ZipFile(path, "w") as archive:
            for entry in self.prepared["manifest"]["archive"]:
                name = DEPLOY.SNAPSHOT.materialized_path(entry, self.prepared["bindings"])
                archive.writestr(name, files.get(name, b"synthetic member"))

    def command(self, args, **kwargs):
        self.calls.append(args)
        if args[:3] == ["git", "rev-parse", "HEAD"]:
            return self.head.encode()
        if args[:4] == ["git", "remote", "get-url", "origin"]:
            return b"https://github.com/" + b"example/demo"
        if args[:2] == ["git", "fetch"]:
            return b""
        if args[:2] == ["git", "show"]:
            revision, name = args[2].split(":solutions/front-door/", 1)
            manifest, source, _ = self.revisions[revision]
            return (DEPLOY.SNAPSHOT.json_bytes(manifest) if name == "manifest.json"
                    else source[name.removeprefix("source/")])
        operation = args[2]
        if operation == self.failure:
            raise RuntimeError("PRIVATE-ENDPOINT")
        if operation == "pack":
            self.archive(Path(args[args.index("--zipfile") + 1]),
                         DEPLOY.SNAPSHOT.read_tree(Path(args[args.index("--folder") + 1])))
        elif operation == "unpack":
            folder = Path(args[args.index("--folder") + 1])
            files = dict(self.archives[Path(args[args.index("--zipfile") + 1])])
            if folder.name in {"before", "after"} and self.failure in {
                    "server-edge-order", "server-edge-duplicate", "server-native-defaults",
                    "server-future-policy", "server-future-color"}:
                asset = "Assets/botcomponent_connectionreferenceset.xml"
                tree = ET.fromstring(files[asset])
                children = list(tree)
                tree[:] = [children[0]] * 4 if self.failure == "server-edge-duplicate" else children[::-1]
                files[asset] = ET.tostring(tree, encoding="utf-8")
                if self.failure in {"server-native-defaults", "server-future-policy", "server-future-color"}:
                    for entry in self.prepared["manifest"]["files"]:
                        name = DEPLOY.SNAPSHOT.materialized_path(entry["input"], self.prepared["bindings"])
                        if entry["input"] in {"Connectors/{connector.logistics}.xml", "Connectors/{connector.order-tools}.xml"}:
                            tree = ET.fromstring(files[name])
                            tree.find("iconbrandcolor").text = (
                                "#ffffff" if self.failure == "server-future-color" else "#007ee5"
                            )
                            files[name] = ET.tostring(tree, encoding="utf-8")
                        if entry["input"] in {"Connectors/{connector.logistics}_policytemplateinstances.json",
                                              "Connectors/{connector.order-tools}_policytemplateinstances.json"}:
                            files[name] = DEPLOY.SNAPSHOT.json_bytes(
                                [{"future": True}] if self.failure == "server-future-policy" else [],
                            )
            DEPLOY.SNAPSHOT.write_tree(folder, files)
        elif operation == "export":
            self.archive(Path(args[args.index("--path") + 1]), self.target_files)
        elif operation == "import":
            self.assertNotIn("--publish-changes", args)
            self.assertNotIn("--activate-plugins", args)
            self.assertEqual(args[args.index("--environment") + 1],
                             self.values["POWER_PLATFORM_ENVIRONMENT_URL"])
            files = self.archives[Path(args[args.index("--path") + 1])]
            self.imported_files.append(dict(files))
            if self.failure == "partial-import":
                name = next(name for name in files if name.endswith("/configuration.json"))
                self.target_files[name] = files[name]
                raise RuntimeError("PRIVATE-ENDPOINT")
            self.target_files = dict(files)
            self.target_settings = json.loads(Path(args[args.index("--settings-file") + 1]).read_bytes())
            if self.failure == "implicit-publish":
                self.marker = "2026-01-02T03:04:05Z"
            if self.failure == "cancel-import":
                raise KeyboardInterrupt("PRIVATE-ENDPOINT")
        elif operation == "publish":
            self.assertEqual(args[1], "copilot")
            self.assertEqual(args[args.index("--bot") + 1], str(uuid.UUID(int=600)))
            self.publish_count += 1
            self.marker = "2026-01-02T03:04:" + str(self.publish_count).zfill(2) + "Z"
            if self.failure == "server-published-flag":
                name = next(name for name in self.target_files if name.endswith("/configuration.json"))
                configuration = json.loads(self.target_files[name])
                configuration["publishOnImport"] = True
                self.target_files[name] = DEPLOY.SNAPSHOT.json_bytes(configuration)
            if self.failure == "partial-publish":
                self.published_files = dict(self.baseline_prepared["files"])
                name = next(name for name in self.target_files if name.endswith("/configuration.json"))
                self.published_files[name] = self.target_files[name]
                raise RuntimeError("PRIVATE-ENDPOINT")
            self.published_files = dict(self.target_files)
            if self.failure == "publish-timeout":
                raise subprocess.TimeoutExpired(args, 600, output=b"PRIVATE-ENDPOINT")
        else:
            self.fail("unexpected synthetic command")
        return b""

    def reader(self, path, query=None):
        if path == "WhoAmI":
            return {"UserId": str(uuid.UUID(int=500)), "OrganizationId": str(uuid.UUID(int=503)),
                    "BusinessUnitId": str(uuid.UUID(int=504))}
        if path.endswith("/systemuserroles_association"):
            return {"value": [{"roleid": str(uuid.UUID(int=502)), "name": "System Customizer"}]}
        if path.startswith("systemusers("):
            return {"systemuserid": str(uuid.UUID(int=500)),
                    "ownerid": str(uuid.UUID(int=500)),
                    "applicationid": self.values["POWER_PLATFORM_APP_ID"]
                    if self.failure != "wrong-app" else str(uuid.UUID(int=501))}
        if path == "bots":
            return {"value": [{"botid": str(uuid.UUID(int=600)),
                               "schemaname": self.prepared["bindings"]["identity.bot"],
                               "publishedon": self.marker}]}
        if path == "connectionreferences":
            name = query["$filter"].split("'")[1]
            row = next(item for item in self.target_settings["ConnectionReferences"]
                       if item["LogicalName"] == name)
            return {"value": [{"connectionreferenceid": str(uuid.UUID(int=603)),
                               "connectionreferencelogicalname": name,
                               "connectionid": row["ConnectionId"], "connectorid": row["ConnectorId"]}]}
        variables = self.target_settings["EnvironmentVariables"]
        if path == "environmentvariabledefinitions":
            name = query["$filter"].split("'")[1]
            index = next(i for i, row in enumerate(variables) if row["SchemaName"] == name)
            return {"value": [{"environmentvariabledefinitionid": str(uuid.UUID(int=700 + index)),
                               "schemaname": name}]}
        if path == "environmentvariablevalues":
            index = int(uuid.UUID(query["$filter"].split()[-1])) - 700
            return {"value": [{"environmentvariablevalueid": str(uuid.UUID(int=800 + index)),
                               "value": variables[index]["Value"]}]}
        self.fail("unexpected synthetic read")

    def invoke(self, operation="deploy"):
        self.inputs["operation"] = operation
        self.event.write_bytes(DEPLOY.SNAPSHOT.json_bytes({"inputs": self.inputs}))
        LIVE.run(self.root, self.env, operation, self.command, self.reader, self.records.append)

    def test_import_publish_and_recovery_are_separate_and_always_clean(self):
        for operation, mutation in (("deploy", "import"), ("publish", "publish"), ("recover", "import")):
            with self.subTest(operation=operation):
                self.calls, self.records, self.marker = [], [], None
                self.inputs["recovery_confirmed"] = "true"
                self.invoke(operation)
                self.assertEqual([args[2] for args in self.calls if args[0] != "git"
                                  and args[2] in {"import", "publish"}], [mutation])
                self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
                raw = ("\n".join(self.records) + "\n").encode()
                self.assertIsNotNone(DEPLOY.STATUS.admitted(raw, 0, "deployment-" + operation))

    def test_published_native_flag_is_admitted_before_recovery_but_recovery_disables_it(self):
        self.invoke()
        self.failure = "server-published-flag"
        self.invoke("publish")
        self.inputs["recovery_confirmed"] = "true"
        self.invoke("recover")
        self.assertEqual(self.target_files, self.baseline_prepared["files"])

    def test_failure_does_not_publish_retry_or_restore_blindly(self):
        for failure in ("pack", "import", "implicit-publish", "wrong-app", "cancel-import"):
            with self.subTest(failure=failure):
                self.calls, self.records, self.marker = [], [], None
                self.target_files = dict(self.baseline_prepared["files"])
                self.failure = failure
                with self.assertRaises((ValueError, RuntimeError, KeyboardInterrupt)):
                    self.invoke()
                self.assertFalse(any(args[1:3] == ["copilot", "publish"] for args in self.calls))
                self.assertLessEqual(sum(args[1:3] == ["solution", "import"] for args in self.calls), 1)
                self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
                self.assertNotIn("PRIVATE", "\n".join(self.records))
                self.assertIsNotNone(DEPLOY.STATUS.admitted(
                    ("\n".join(self.records) + "\n").encode(), 1, "deployment-deploy",
                ))

    def test_publish_timeout_never_retries_when_the_server_might_already_be_changed(self):
        self.invoke()
        self.failure = "publish-timeout"
        self.calls, self.records = [], []
        with self.assertRaises(subprocess.TimeoutExpired):
            self.invoke("publish")
        self.assertIsNotNone(self.marker)
        self.assertEqual(sum(args[1:3] == ["copilot", "publish"] for args in self.calls), 1)
        self.assertFalse(any(args[1:3] == ["solution", "import"] for args in self.calls))
        self.assertIn("deployment publish: failure (timeout)", self.records)
        self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
        self.assertNotIn("PRIVATE", "\n".join(self.records))

    def test_native_server_edge_order_preserves_exact_graph_but_duplicate_edges_fail(self):
        self.failure = "server-edge-order"
        self.invoke()
        self.assertEqual(sum(args[1:3] == ["solution", "import"] for args in self.calls), 1)
        self.failure, self.calls, self.records = "server-edge-duplicate", [], []
        self.target_files = dict(self.baseline_prepared["files"])
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(any(args[1:3] == ["solution", "import"] for args in self.calls))

    def test_only_observed_empty_native_connector_defaults_are_equivalent(self):
        self.failure = "server-native-defaults"
        self.invoke()
        for failure in ("server-future-policy", "server-future-color"):
            self.failure, self.calls, self.records = failure, [], []
            self.target_files = dict(self.baseline_prepared["files"])
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                self.invoke()
            self.assertFalse(any(args[1:3] == ["solution", "import"] for args in self.calls))

    def assert_recovery_restores_baseline(self, operation):
        baseline = copy.deepcopy(self.baseline_prepared)
        candidate = copy.deepcopy(self.prepared)
        if operation == "publish":
            self.invoke()
        self.failure = "partial-" + operation
        self.calls, self.records = [], []
        with self.assertRaises(RuntimeError):
            self.invoke("deploy" if operation == "import" else "publish")
        damaged = self.target_files if operation == "import" else self.published_files
        self.assertNotEqual(damaged, baseline["files"])
        self.assertNotEqual(damaged, candidate["files"])
        self.assertNotEqual(self.target_files, baseline["files"])
        self.assertEqual(sum(args[1:3] == ["solution", "import"] for args in self.calls),
                         int(operation == "import"))
        self.assertEqual(sum(args[1:3] == ["copilot", "publish"] for args in self.calls),
                         int(operation == "publish"))
        self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
        marker, published = self.marker, copy.deepcopy(self.published_files)
        self.failure = None
        self.inputs["recovery_confirmed"] = "true"
        for _ in range(2):
            self.calls, self.records = [], []
            self.invoke("recover")
            self.assertEqual(self.target_files, baseline["files"])
            self.assertEqual(self.target_settings, baseline["settings"])
            self.assertEqual(self.imported_files[-1], baseline["files"])
            self.assertEqual(self.marker, marker)
            self.assertEqual(self.published_files, published)
            self.assertFalse(any(args[1:3] == ["copilot", "publish"] for args in self.calls))
            self.assertFalse((self.root / DEPLOY.PRIVATE).exists())
        if operation == "publish":
            self.inputs["source_revision"] = self.baseline
            self.invoke("publish")
            self.assertEqual(self.published_files, baseline["files"])
            self.assertNotEqual(self.marker, marker)

    def test_recovery_restores_exact_baseline_after_partial_import(self):
        self.assert_recovery_restores_baseline("import")

    def test_recovery_restores_exact_baseline_after_partial_publish(self):
        self.assert_recovery_restores_baseline("publish")

    def test_unconfirmed_recovery_reruns_automatic_events_and_target_inputs_fail_before_commands(self):
        probes = (
            ("recover", {}, {}),
            ("deploy", {"GITHUB_EVENT_NAME": "push"}, {}),
            ("deploy", {"GITHUB_RUN_ATTEMPT": "2"}, {}),
            ("deploy", {}, {"settings_confirmed": "false"}),
            ("deploy", {}, {"target": "copilot-studio"}),
            ("deploy", {}, {"source_revision": "main; unexpected-command"}),
            ("deploy", {}, {"source_revision": False}),
        )
        for operation, environment, inputs in probes:
            with self.subTest(operation=operation, inputs=inputs):
                original_env, original_inputs = dict(self.env), dict(self.inputs)
                self.calls, self.records = [], []
                self.env.update(environment)
                self.inputs.update(inputs)
                with self.assertRaises(ValueError):
                    self.invoke(operation)
                self.assertEqual(self.calls, [])
                self.env, self.inputs = original_env, original_inputs

    def test_unknown_readback_schemas_missing_fields_and_extra_rows_fail_closed(self):
        for response in (
            {"value": [], "future": "PRIVATE"},
            {"value": [{"botid": str(uuid.UUID(int=1)), "future": "PRIVATE"}]},
            {"value": [{"botid": str(uuid.UUID(int=1))}] * 65},
            {"value": [{"botid": None}]},
            {"value": [{"botid": "future-id"}]},
        ):
            with self.subTest(response=response), self.assertRaises(ValueError):
                LIVE.rows(lambda *args: response, "bots", "botid")


if __name__ == "__main__":
    from public_output import suite
    suite()
