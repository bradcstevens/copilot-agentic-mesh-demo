#!/usr/bin/env python3.12
"""Exercise the source-publication boundary with synthetic values only."""

import importlib.util
import copy
import io
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import unittest
from uuid import uuid4
import uuid
import warnings
import zipfile


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("front_door_snapshot", ROOT / "scripts/front-door-snapshot.py")
SNAPSHOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SNAPSHOT)
SCALAR_STRINGS = [
    "null", "~", "true", "false", "yes", "no", "on", "off", "1", "1.0", "0x1F", "1e3",
    ".inf", ".nan", "2026-12-06", "12:30", "", " surrounded ", "!!str null", "!!int 1",
    "0", "0x10", "!!str", " leading", "trailing ", " ", '\x5cud800',
    "!future value", 'line\x85break', 'line\U00002028break', 'line\U00002029break', "emoji \U0001f600",
]


def payloads(manifest):
    result = []

    def embedded(schema, index, path):
        if isinstance(schema, dict):
            if set(schema) == {"$json"}:
                root = path + ("$json", "schema")
                result.append((index, root))
            for key, value in schema.items():
                embedded(value, index, path + (key,))
        elif isinstance(schema, list):
            for key, value in enumerate(schema):
                embedded(value, index, path + (key,))

    for index, entry in enumerate(manifest["files"]):
        if entry["format"] in {"json", "yaml"}:
            result.append((index, ("$yaml", "fields") if entry["format"] == "yaml" else ()))
        if entry["format"] != "asset":
            embedded(entry["schema"], index, ())
    return result


def at(value, path):
    for key in path:
        value = value[key]
    return value


def scalar_path(schema):
    if isinstance(schema, dict) and set(schema) == {"$scalar"}:
        return ()
    if isinstance(schema, dict) and set(schema) in ({"$slot"}, {"$derive"}, {"$json"}, {"$yaml"}):
        return None
    for key, value in schema.items() if isinstance(schema, dict) else enumerate(schema):
        found = scalar_path(value)
        if found is not None:
            return (key,) + found
    return None


def semantic_steps(path):
    steps, index = [], 0
    while index < len(path):
        if path[index] == "$yaml":
            index += 2
        elif path[index] == "$json":
            steps.append({"json": True})
            index += 2
        else:
            steps.append(path[index])
            index += 1
    return steps


def replace_scalar(value, steps, replacement):
    if not steps:
        return replacement
    key, *remaining = steps
    if isinstance(key, dict):
        return json.dumps(replace_scalar(json.loads(value), remaining, replacement))
    result = copy.deepcopy(value)
    result[key] = replace_scalar(result[key], remaining, replacement)
    return result


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / f"snapshot-selftest-{uuid4().hex}.local"
        self.root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.root)

    def graph(self):
        reference = {"$slot": {"kind": "identity", "name": "reference.shared", "type": "string"}}
        card = {"$slot": {
            "kind": "endpoint", "name": "fd_LogisticsAgentCardUrl",
            "projection": "url", "path": "/card", "type": "string",
        }}
        manifest = {"files": [
            {"input": "bots/{bot}/configuration.json", "output": "bots/front-door/configuration.json",
             "format": "json", "schema": {
                 "name": {"$scalar": {"type": "string", "value": "Front Door"}}, "reference": reference,
                 "card": {"$json": {"type": "string", "schema": {"url": card}}},
                 "publishOnImport": {"$scalar": {"type": "boolean", "value": True}},
             }},
            {"input": "botcomponents/{component.logistics}/data",
             "output": "botcomponents/logistics/data", "format": "yaml",
             "schema": {"$yaml": {
                 "fields": {
                     "kind": {"$scalar": {"type": "string", "value": "AgentToAgentTool"}},
                     "connectionReference": reference,
                     "operationId": {"$scalar": {"type": "string", "value": "InvokeA2A"}},
                 },
                 "layout": [
                     {"prefix": "kind: ", "path": ["kind"]},
                     {"prefix": "connectionReference: ", "path": ["connectionReference"]},
                     {"prefix": "operationId: ", "path": ["operationId"]},
                 ],
             }}},
        ]}
        files = {
            "bots/private_bot/configuration.json": json.dumps({
                "name": "Front Door", "reference": "private_reference",
                "card": '{"url":"https://runtime.example.test/card"}', "publishOnImport": True,
            }).encode(),
            "botcomponents/private_component/data": (
                b"kind: AgentToAgentTool\nconnectionReference: private_reference\noperationId: InvokeA2A\n"
            ),
        }
        return manifest, files

    def complete_graph(self):
        manifest = SNAPSHOT.load_json(SNAPSHOT.DEFINITION.read_bytes())
        bindings = {}

        def visit(value):
            if isinstance(value, dict):
                if "$slot" in value:
                    policy = value["$slot"]
                    key = policy["kind"] + "." + policy["name"]
                    label = "synthetic_" + re.sub(r"[^A-Za-z0-9_]", "_", policy["name"])
                    if policy["kind"] == "endpoint":
                        binding = "https://" + label.lower().replace("_", "-") + ".example.test" + policy["path"]
                    elif policy.get("form") == "guid":
                        binding = str(uuid.uuid5(uuid.NAMESPACE_DNS, key))
                    elif policy.get("form") == "api":
                        binding = "/providers/Microsoft.PowerApps/apis/" + label
                    else:
                        binding = label
                    bindings[key] = binding
                for item in value.values():
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)

        visit(manifest)
        source = SNAPSHOT.source_tree(manifest)
        raw = SNAPSHOT.materialize_tree(source, manifest, bindings)
        return manifest, source, bindings, raw

    def test_materialized_yaml_runtime_strings_are_quoted_and_type_preserved(self):
        manifest, source, bindings, _ = self.complete_graph()
        documents, expected = [], []
        for value in ["null", "true", "false", "yes", "no", "on", "off", "0", "1", "1.0", "0x10", "0x1F", "1e3"]:
            raw = SNAPSHOT.materialize_tree(source, manifest, {**bindings, "identity.reference.fd_Foundry": value})
            for entry in manifest["files"]:
                if entry["format"] == "yaml":
                    documents.append(raw[SNAPSHOT.materialized_path(entry["input"], bindings)].decode())
                    expected.append(value if "customer-care" in entry["output"] or "supply-chain" in entry["output"]
                                    else bindings["identity.reference.fd_Logistics"] if "logistics" in entry["output"]
                                    else bindings["identity.reference.fd_OrderTools"])
        result = subprocess.run([
            "ruby", "-rjson", "-ryaml", "-e",
            'docs = JSON.parse(STDIN.read); puts JSON.generate(docs.map { |s| '
            'v = YAML.safe_load(s).fetch("connectionReference"); [v.class.name, v] })',
        ], input=json.dumps(documents), capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), [["String", value] for value in expected])
        for document in documents:
            self.assertTrue(document.lstrip().startswith("{"))

    def test_every_yaml_json_and_embedded_payload_preserves_string_types(self):
        manifest, _, bindings, _ = self.complete_graph()
        probes, expected = [], []
        for index, root in payloads(manifest):
            target = root + scalar_path(at(manifest["files"][index]["schema"], root))
            steps = semantic_steps(target)
            for value in SCALAR_STRINGS:
                changed = copy.deepcopy(manifest)
                at(changed["files"][index]["schema"], target)["$scalar"] = {"type": "string", "value": value}
                entry = changed["files"][index]
                with self.subTest(payload=entry["output"], layer=root, value=value):
                    try:
                        source = SNAPSHOT.source_tree(changed)
                        raw = SNAPSHOT.materialize_tree(source, changed, bindings)
                        self.assertEqual(SNAPSHOT.sanitize_tree(raw, changed), (source, bindings))
                        SNAPSHOT.verify_round_trip(raw, raw, changed, bindings)
                    except SNAPSHOT.BoundaryError:
                        self.fail("a declared string could not be preserved")
                    document = raw[SNAPSHOT.materialized_path(entry["input"], bindings)].decode()
                    probes.append({"format": entry["format"], "document": document, "steps": steps})
                    expected.append(["String", value])
        result = subprocess.run([
            "ruby", "-rjson", "-ryaml", "-e",
            'puts JSON.generate(JSON.parse(STDIN.read).map { |p| begin; '
            'v = p["format"] == "yaml" ? YAML.safe_load(p["document"]) : JSON.parse(p["document"]); '
            'p["steps"].each { |k| v = k.is_a?(Hash) ? JSON.parse(v) : v.fetch(k) }; '
            '[v.class.name, v.is_a?(String) ? v : v.inspect]; '
            'rescue StandardError => e; ["Rejected", e.class.name]; end })',
        ], input=json.dumps(probes), capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), expected)

    def test_every_yaml_string_key_and_value_is_explicitly_double_quoted(self):
        manifest, source, _, raw = self.complete_graph()
        documents = [raw[name].decode() for name in raw if name.endswith("/data")]
        documents += [source[entry["output"]].decode() for entry in manifest["files"]
                      if entry["format"] == "yaml"]
        result = subprocess.run([
            "ruby", "-rjson", "-ryaml", "-e",
            'def styles(n); return [n.style] if n.is_a?(Psych::Nodes::Scalar); '
            '(n.children || []).flat_map { |c| styles(c) }; end; '
            'puts JSON.generate(JSON.parse(STDIN.read).map { |s| '
            'styles(Psych.parse(s)).map { |i| i == Psych::Nodes::Scalar::DOUBLE_QUOTED } })',
        ], input=json.dumps(documents), capture_output=True, text=True, check=True)
        for styles in json.loads(result.stdout):
            self.assertTrue(styles)
            self.assertEqual(set(styles), {True})

    def test_native_yaml_implicit_scalars_and_tags_are_not_strings(self):
        for value in SCALAR_STRINGS:
            if not value.isascii():
                continue
            manifest, raw = self.graph()
            fields = manifest["files"][1]["schema"]["$yaml"]["fields"]
            fields["kind"]["$scalar"]["value"] = value
            name = "botcomponents/private_component/data"
            quoted = raw[name].replace(b"AgentToAgentTool", json.dumps(value).encode())
            SNAPSHOT.sanitize_tree({**raw, name: quoted}, manifest)
            plain = raw[name].replace(b"AgentToAgentTool", value.encode())
            with self.subTest(value=value), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({**raw, name: plain}, manifest)

    def test_every_payload_rejects_wrong_scalar_types_on_capture_and_round_trip(self):
        manifest, _, bindings, _ = self.complete_graph()
        for index, root in payloads(manifest):
            target = root + scalar_path(at(manifest["files"][index]["schema"], root))
            steps = semantic_steps(target)
            cases = [("string", "true", True), ("string", "null", None),
                     ("string", "1", 1), ("string", "1.0", 1.0),
                     ("string", "false", False), ("string", "", []), ("string", "", {})]
            if manifest["files"][index]["format"] == "json" or root[-2:] == ("$json", "schema"):
                cases += [("boolean", True, 1), ("boolean", False, 0), ("integer", 1, True),
                          ("integer", 1, 1.0), ("number", 1.0, 1), ("null", None, "null")]
            for declared, value, wrong in cases:
                changed = copy.deepcopy(manifest)
                at(changed["files"][index]["schema"], target)["$scalar"] = {"type": declared, "value": value}
                entry = changed["files"][index]
                source = SNAPSHOT.source_tree(changed)
                raw = SNAPSHOT.materialize_tree(source, changed, bindings)
                name = SNAPSHOT.materialized_path(entry["input"], bindings)
                document = replace_scalar(json.loads(raw[name]), steps, wrong)
                poisoned = {**raw, name: (json.dumps(document, indent=2) + "\n").encode()}
                with self.subTest(payload=entry["output"], layer=root, declared=declared, wrong=wrong):
                    with self.assertRaises(SNAPSHOT.BoundaryError):
                        SNAPSHOT.sanitize_tree(poisoned, changed)
                    with self.assertRaises(SNAPSHOT.BoundaryError):
                        SNAPSHOT.verify_round_trip(raw, poisoned, changed, bindings)

    def test_complete_solution_rejects_unused_namespace_declaration(self):
        manifest, _, _, raw = self.complete_graph()
        original = raw["Other/Solution.xml"]
        poisoned = original.replace(
            b"<ImportExportXml ",
            b'<ImportExportXml xmlns:future="https://private.example.test/namespace" ', 1,
        )
        self.assertNotEqual(poisoned, original)
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.sanitize_tree({**raw, "Other/Solution.xml": poisoned}, manifest)

    def test_native_export_namespace_is_admitted_only_at_reviewed_roots(self):
        manifest, source, bindings, raw = self.complete_graph()
        reviewed = {
            "Connectors/connector-logistics.xml", "Connectors/connector-order-tools.xml",
            "Other/Customizations.xml",
        }
        for entry in manifest["files"]:
            if entry["output"] not in reviewed:
                continue
            name = SNAPSHOT.materialized_path(entry["input"], bindings)
            original = raw[name]
            start = original.index(b"<", original.index(b"?>") + 2)
            root_end = original.index(b">", start)
            injected = original[:root_end] + (
                b' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            ) + original[root_end:]
            try:
                self.assertEqual(SNAPSHOT.sanitize_tree({**raw, name: injected}, manifest), (source, bindings))
            except SNAPSHOT.BoundaryError:
                self.fail("the reviewed native-export namespace was rejected")
            for poisoned in [
                injected.replace(b"xmlns:xsi=", b"xmlns:future="),
                injected.replace(b"http://www.w3.org/2001/XMLSchema-instance",
                                 b"https://future.example.test/namespace"),
                injected.replace(b"xmlns:xsi=", b"xmlns="),
            ]:
                with self.subTest(file=entry["output"]), self.assertRaises(SNAPSHOT.BoundaryError):
                    SNAPSHOT.sanitize_tree({**raw, name: poisoned}, manifest)

    def test_capture_failures_have_data_free_categories(self):
        manifest, raw = self.graph()
        name = "bots/private_bot/configuration.json"
        for changed, category in [
            ({**raw, "future.json": b"{}"}, "unknown-file"),
            ({**raw, name: raw[name].replace(b'"Front Door"', b"1")}, "type"),
            ({**raw, name: raw[name].replace(b'"Front Door"', b'"PRIVATE"')}, "literal"),
            ({**raw, name: raw[name].replace(b'"name":', b'"PRIVATE":')}, "unknown-field"),
        ]:
            with self.subTest(category=category), self.assertRaises(SNAPSHOT.BoundaryError) as caught:
                SNAPSHOT.sanitize_tree(changed, manifest)
            self.assertEqual(caught.exception.category, category)
            self.assertEqual(str(caught.exception), "snapshot boundary rejected")
        source, bindings = SNAPSHOT.sanitize_tree(raw, manifest)
        with self.assertRaises(SNAPSHOT.BoundaryError) as caught:
            SNAPSHOT.materialize_tree(source, manifest, {})
        self.assertEqual(caught.exception.category, "mapping")

    def test_complete_solution_rejects_conflicting_reference_identities(self):
        manifest, source, bindings, _ = self.complete_graph()
        collapsed = {
            **bindings,
            "identity.reference.fd_Logistics": bindings["identity.reference.fd_Foundry"],
        }
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.materialize_tree(source, manifest, collapsed)
        for key in bindings:
            missing = {name: value for name, value in bindings.items() if name != key}
            with self.subTest(missing=key), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.materialize_tree(source, manifest, missing)
        for key in ["identity.future", "identity.reference.FD_FOUNDRY",
                    "identity.reference.fd_Foundry "]:
            with self.subTest(extra=key), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.materialize_tree(source, manifest, {**bindings, key: "future_identity"})
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.materialize_tree(source, manifest, SNAPSHOT.load_json(
                '{"identity.reference.fd_Foundry":"first","identity.reference.fd_Foundry":"second"}',
            ))

    def test_complete_solution_rejects_collisions_across_types_and_spellings(self):
        manifest, source, bindings, _ = self.complete_graph()
        for target, value in [
            ("identity.reference.fd_Logistics", bindings["identity.reference.fd_Foundry"].swapcase()),
            ("identity.reference.fd_Logistics", " " + bindings["identity.reference.fd_Foundry"]),
            ("identity.component.customer-care", bindings["identity.bot"]),
            ("identity.component.customer-care", bindings["identity.reference.fd_Foundry"]),
            ("identity.reference.fd_Logistics", bindings["identity.component.logistics"]),
            ("identity.connector.logistics.guid", bindings["identity.connector.order-tools.guid"]),
            ("identity.connector.logistics.api",
             "/providers/Microsoft.PowerApps/apis/" + bindings["identity.component.customer-care"]),
            ("identity.component.customer-care", "fd_OrderToolsMcpUrl"),
            ("identity.bot", "FD_ORDERTOOLSMCPURL"),
            ("identity.bot", "fd_OrderToolsMcpUrl "),
        ]:
            with self.subTest(target=target, value=value), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.materialize_tree(source, manifest, {**bindings, target: value})

        collapsed_raw = dict(self.complete_graph()[3])
        first = bindings["identity.reference.fd_Foundry"].encode()
        second = bindings["identity.reference.fd_Logistics"].encode()
        collapsed_raw = {name: data.replace(second, first) for name, data in collapsed_raw.items()}
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.sanitize_tree(collapsed_raw, manifest)

    def test_identity_alias_names_have_one_exact_spelling_and_type(self):
        for other_name, other_form in [
            ("reference.Shared", "logical"),
            ("reference.shared ", "logical"),
            ("reference.shared", "api"),
        ]:
            manifest = {"files": [{
                "input": "graph.json", "output": "graph.json", "format": "json",
                "schema": {
                    "first": {"$slot": {"kind": "identity", "name": "reference.shared", "type": "string"}},
                    "second": {"$slot": {
                        "kind": "identity", "name": other_name, "form": other_form, "type": "string",
                    }},
                },
            }]}
            bindings = {"identity.reference.shared": "first_identity", "identity." + other_name: "second_identity"}
            if other_form == "api":
                bindings["identity." + other_name] = "/providers/Microsoft.PowerApps/apis/second_identity"
            with self.subTest(alias=other_name, form=other_form), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.materialize_tree(SNAPSHOT.source_tree(manifest), manifest, bindings)

    def test_variable_schema_declarations_are_unique_exact_and_cross_type_safe(self):
        manifest, _, bindings, _ = self.complete_graph()
        for replacement in ["fd_FoundryProjectEndpoint", "FD_ORDERTOOLSMCPURL",
                            " fd_OrderToolsMcpUrl", "fd_FutureEndpoint"]:
            changed = copy.deepcopy(manifest)
            entry = next(item for item in changed["files"] if item["input"].startswith(
                "environmentvariabledefinitions/fd_OrderToolsMcpUrl/"))
            entry["schema"]["attributes"]["schemaname"] = replacement
            with self.subTest(name=replacement), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.materialize_tree(SNAPSHOT.source_tree(changed), changed, bindings)

    def test_guid_occurrences_cannot_hide_case_or_whitespace_disagreement(self):
        guid = "-".join(("aaaaaaaa", "aaaa", "aaaa", "aaaa", "aaaaaaaaaaaa"))
        schema = {"$slot": {
            "kind": "identity", "name": "component.shared.guid", "form": "guid", "type": "string",
        }}
        manifest = {"files": [{
            "input": "graph.json", "output": "graph.json", "format": "json",
            "schema": {"first": schema, "second": schema},
        }]}
        valid = {"first": guid, "second": guid}
        SNAPSHOT.sanitize_tree({"graph.json": json.dumps(valid).encode()}, manifest)
        for second in [guid.upper(), "{" + guid + "}", " " + guid, guid.replace("a", "b")]:
            with self.subTest(second=second), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({"graph.json": json.dumps({**valid, "second": second}).encode()}, manifest)

    def test_xml_lexical_constructs_require_explicit_admission(self):
        manifest = {"files": [{
            "input": "solution.xml", "output": "solution.xml", "format": "xml",
            "schema": {
                "tag": "root", "attributes": {"kind": "portable"}, "text": None,
                "children": [{"tag": "name", "attributes": {}, "text": "Front Door", "children": []}],
            },
        }]}
        valid = b'<root kind="portable"><name>Front Door</name></root>'
        SNAPSHOT.sanitize_tree({"solution.xml": valid}, manifest)
        for raw in [
            valid.replace(b"<root ", b'<root xmlns:future="https://private.example.test/namespace" '),
            valid.replace(b"<root ", b'<root xmlns:xsi="https://private.example.test/namespace" '),
            valid.replace(b"<root ", b'<root xmlns:future="http://www.w3.org/2001/XMLSchema-instance" '),
            valid.replace(b"<root ", b'<root xmlns="https://private.example.test/namespace" '),
            valid.replace(b"<root ", b'<root xmlns="" '),
            valid.replace(b"<name>", b"<future:name>").replace(b"</name>", b"</future:name>"),
            valid.replace(b"<name>", b'<name future="PRIVATE">'),
            valid.replace(b"<name>", b'<name xml:lang="PRIVATE">'),
            valid.replace(b"<name>", b"<!-- PRIVATE --><name>"),
            valid.replace(b"Front Door", b"<![CDATA[Front Door]]>"),
            valid.replace(b"<name>", b"<![CDATA[ ]]><name>"),
            valid.replace(b"Front Door", b" Front Door "),
            b"<?future PRIVATE?>" + valid,
            b"<!DOCTYPE root>" + valid,
            b'<!DOCTYPE root SYSTEM "https://private.example.test/doctype">' + valid,
            b'<!DOCTYPE root [<!ENTITY name "Front Door">]>' + valid.replace(b"Front Door", b"&name;"),
            b'<?xml version="1.1"?>' + valid,
            b'<?xml version="1.0" standalone="yes"?>' + valid,
        ]:
            with self.subTest(raw=raw), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({"solution.xml": raw}, manifest)

        manifest["files"][0]["namespaces"] = {"xsi": "http://www.w3.org/2001/XMLSchema-instance"}
        reviewed = valid.replace(b"<root ", b'<root xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" ')
        SNAPSHOT.sanitize_tree({"solution.xml": reviewed}, manifest)
        misplaced = valid.replace(b"<name>", b'<name xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">')
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.sanitize_tree({"solution.xml": misplaced}, manifest)

    def test_yaml_lexical_lines_never_hide_keys_tags_or_separators(self):
        manifest, raw = self.graph()
        name = "botcomponents/private_component/data"
        for payload in [
            raw[name].replace(b"\n", '\x85'.encode()),
            raw[name].replace(b"\n", '\U00002028'.encode()),
            raw[name].replace(b"\n", b"\v"),
            raw[name].replace(b"\n", b'\x0c'),
            raw[name].replace(b"AgentToAgentTool", b"!future AgentToAgentTool"),
            raw[name].replace(b"private_reference", b"!!str private_reference"),
            raw[name] + b"connectionReference: private_reference\n",
            raw[name] + b"future: PRIVATE\n",
            b"!future\n" + raw[name],
        ]:
            with self.subTest(payload=payload), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({**raw, name: payload}, manifest)

    def test_typed_endpoint_slot_and_identity_round_trip(self):
        manifest = {"files": [{
            "input": "bots/{component.front-door}/configuration.json",
            "output": "bots/front-door/configuration.json",
            "format": "json",
            "schema": {
                "name": {"$scalar": {"type": "string", "value": "Front Door"}},
                "endpoint": {"$slot": {
                    "kind": "endpoint", "name": "fd_LogisticsAgentCardUrl",
                    "projection": "url", "path": "/card", "type": "string",
                }},
            },
        }]}
        raw = {"bots/private_bot/configuration.json":
               b'{"name":"Front Door","endpoint":"https://runtime.example.test/card"}'}
        source, bindings = SNAPSHOT.sanitize_tree(raw, manifest)
        self.assertNotIn(b"runtime.example.test", b"".join(source.values()))
        self.assertIn(b'"$runtime"', b"".join(source.values()))
        restored = SNAPSHOT.materialize_tree(source, manifest, bindings)
        self.assertEqual(__import__("json").loads(next(iter(restored.values()))),
                         {"name": "Front Door", "endpoint": "https://runtime.example.test/card"})
        self.assertEqual(SNAPSHOT.sanitize_tree(source, manifest)[0], source)
        poisoned = dict(raw)
        poisoned["bots/private_bot/configuration.json"] = (
            b'{"name":"Front Door","endpoint":"https://runtime.example.test/card","future":"PRIVATE"}'
        )
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.sanitize_tree(poisoned, manifest)

    def test_complete_graph_rebinds_without_retaining_private_values(self):
        manifest, raw = self.graph()
        source, bindings = SNAPSHOT.sanitize_tree(raw, manifest)
        self.assertEqual(set(source), {
            "bots/front-door/configuration.json", "botcomponents/logistics/data",
        })
        for value in (b"private_bot", b"private_component", b"private_reference", b"runtime.example.test"):
            self.assertNotIn(value, b"".join(source.values()))
        different = {
            "identity.bot": "target_bot",
            "identity.component.logistics": "target_logistics",
            "identity.reference.shared": "target_reference",
            "endpoint.fd_LogisticsAgentCardUrl": "https://target.example.test/card",
        }
        restored = SNAPSHOT.materialize_tree(source, manifest, different)
        definition = json.loads(restored["bots/target_bot/configuration.json"])
        self.assertEqual(definition["reference"], "target_reference")
        self.assertEqual(json.loads(definition["card"]), {"url": "https://target.example.test/card"})
        self.assertEqual(json.loads(restored["botcomponents/target_logistics/data"]), {
            "kind": "AgentToAgentTool", "connectionReference": "target_reference", "operationId": "InvokeA2A",
        })
        self.assertEqual(SNAPSHOT.sanitize_tree(restored, manifest), (source, different))
        self.assertEqual(SNAPSHOT.sanitize_tree(dict(reversed(list(raw.items()))), manifest)[0], source)
        self.assertEqual(SNAPSHOT.sanitize_tree(source, manifest)[0], source)

    def test_unknown_files_fields_kinds_and_encoded_payloads_fail_whole_tree(self):
        manifest, raw = self.graph()
        for poisoned in [
            {**raw, "future/private.json": b"{}"},
            {key: value for key, value in raw.items() if not key.endswith("/data")},
            {key: value.replace(b"AgentToAgentTool", b"FutureTool") for key, value in raw.items()},
            {key: value.replace(b"private_reference", b"another_reference", 1)
             if key.endswith("/data") else value for key, value in raw.items()},
            {key: value + b"connectionReference: private_reference\n"
             if key.endswith("/data") else value for key, value in raw.items()},
        ]:
            with self.subTest(case=list(poisoned)):
                with self.assertRaises(SNAPSHOT.BoundaryError):
                    SNAPSHOT.sanitize_tree(poisoned, manifest)
        name = "bots/private_bot/configuration.json"
        for payload in [
            b'{"name":"Front Door","name":"PRIVATE"}',
            b'{"name":"Front Door","\\u006eame":"PRIVATE"}',
            b'{"name":"Front Door","Name":"PRIVATE"}',
            b'{"name":"Front Door","name ":"PRIVATE"}',
            b'{"unknownEndpoint":"https://private.example.test/"}',
            b'{"name":NaN}',
            b'{"name":"Front Door"} trailing',
            b"\xff",
        ]:
            with self.subTest(payload=payload):
                with self.assertRaises(SNAPSHOT.BoundaryError):
                    SNAPSHOT.sanitize_tree({**raw, name: payload}, manifest)
        for card in ['{"url":"https://runtime.example.test/card","future":"PRIVATE"}',
                     '{"url":"https://runtime.example.test/card","url":"PRIVATE"}',
                     '{"url":"https%3A%2F%2Fprivate.example.test%2Fcard"}',
                     '"eyJ1cmwiOiJQUklWQVRFIn0="']:
            value = json.loads(raw[name])
            value["card"] = card
            with self.subTest(card=card), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({**raw, name: json.dumps(value).encode()}, manifest)

    def test_incomplete_extra_or_invalid_bindings_and_modified_source_fail(self):
        manifest, raw = self.graph()
        source, bindings = SNAPSHOT.sanitize_tree(raw, manifest)
        for changed in [{}, {**bindings, "identity.future": "PRIVATE"},
                        {**bindings, "endpoint.fd_LogisticsAgentCardUrl": "http://target.example.test/card"}]:
            with self.subTest(keys=sorted(changed)), self.assertRaises((SNAPSHOT.BoundaryError, KeyError)):
                SNAPSHOT.materialize_tree(source, manifest, changed)
        changed = dict(source)
        changed["bots/front-door/configuration.json"] += b"\n"
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.materialize_tree(changed, manifest, bindings)

    def test_xml_namespaces_attributes_entities_and_comments_fail_closed(self):
        schema = {
            "tag": "root", "attributes": {"kind": "portable"}, "text": None,
            "children": [{"tag": "name", "attributes": {}, "text": "Front Door", "children": []}],
        }
        manifest = {"files": [{"input": "solution.xml", "output": "solution.xml",
                               "format": "xml", "schema": schema}]}
        valid = b'<root kind="portable"><name>Front Door</name></root>'
        SNAPSHOT.sanitize_tree({"solution.xml": valid}, manifest)
        for raw in [
            valid.replace(b"<root ", b'<root xmlns="future" '),
            valid.replace(b"<root ", b'<root future="PRIVATE" '),
            valid.replace(b"<name>", b"<!-- PRIVATE --><name>"),
            b'<!DOCTYPE root [<!ENTITY x "PRIVATE">]><root kind="portable"><name>&x;</name></root>',
            b'<?future PRIVATE?>' + valid,
            b"<root>",
        ]:
            with self.subTest(raw=raw), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({"solution.xml": raw}, manifest)

    def test_archive_paths_modes_collisions_and_unknown_members_are_rejected(self):
        for names in [
            ["../PRIVATE"], ["/PRIVATE"], ["a\\PRIVATE"], ["a/../PRIVATE"],
            ["a", "A"], ["a", "a"], ["a/" * 9 + "PRIVATE"],
        ]:
            stream = io.BytesIO()
            with warnings.catch_warnings(), zipfile.ZipFile(stream, "w") as archive:
                warnings.simplefilter("ignore", UserWarning)
                for name in names:
                    archive.writestr(name, b"PRIVATE")
            with self.subTest(names=names), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.validate_archive(stream)
        for mode in [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR]:
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                info = zipfile.ZipInfo("portable")
                info.external_attr = (mode | 0o600) << 16
                archive.writestr(info, b"PRIVATE")
            with self.subTest(mode=mode), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.validate_archive(stream)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("future.json", b"PRIVATE")
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.validate_archive(stream, {"archive": ["portable.json"]})

    def test_guid_and_endpoint_projections_preserve_consistent_graph_bindings(self):
        manifest = {"files": [{
            "input": "portable.json", "output": "portable.json", "format": "json",
            "schema": {
                "guid": {"$slot": {"kind": "identity", "name": "bot.guid", "form": "guid", "type": "string"}},
                "braced": {"$slot": {
                    "kind": "identity", "name": "bot.guid", "form": "guid", "braces": True, "type": "string",
                }},
                **{name: {"$slot": {
                    "kind": "endpoint", "name": "fd_LogisticsAgentCardUrl",
                    "projection": projection, "path": "/card", "type": "string",
                }} for name, projection in [("host", "host"), ("card", "url"), ("service", "origin")]},
            },
        }]}
        guid = "-".join(("aaaaaaaa", "aaaa", "aaaa", "aaaa", "aaaaaaaaaaaa"))
        raw = {"portable.json": json.dumps({
            "guid": guid, "braced": "{" + guid + "}", "host": "runtime.example.test",
            "card": "https://runtime.example.test/card", "service": "https://runtime.example.test/",
        }).encode()}
        source, bindings = SNAPSHOT.sanitize_tree(raw, manifest)
        self.assertNotIn(guid.encode(), source["portable.json"])
        self.assertEqual(json.loads(SNAPSHOT.materialize_tree(source, manifest, bindings)["portable.json"]),
                         json.loads(raw["portable.json"]))
        for key, value in [("service", "https://different.example.test/"),
                           ("guid", "not-a-guid"), ("host", "runtime.example.test/path")]:
            changed = json.loads(raw["portable.json"])
            changed[key] = value
            with self.subTest(key=key), self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({"portable.json": json.dumps(changed).encode()}, manifest)

    def test_tree_symlink_and_oversized_or_deep_values_are_rejected(self):
        (self.root / "link").symlink_to(ROOT / "README.md")
        with self.assertRaises(SNAPSHOT.BoundaryError):
            SNAPSHOT.read_tree(self.root)
        manifest, raw = self.graph()
        name = "bots/private_bot/configuration.json"
        for value in [b" " * (SNAPSHOT.LIMIT + 1), b"[" * 1000 + b"]" * 1000]:
            with self.assertRaises(SNAPSHOT.BoundaryError):
                SNAPSHOT.sanitize_tree({**raw, name: value}, manifest)


if __name__ == "__main__":
    from public_output import suite
    suite()
