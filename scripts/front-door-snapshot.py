#!/usr/bin/env python3
"""Fail closed when converting a reviewed solution schema into portable source."""

import json
import math
from pathlib import Path, PurePosixPath
import re
import stat
import uuid
import xml.etree.ElementTree as ET
import xml.parsers.expat
from urllib.parse import urlsplit
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DEFINITION = ROOT / "solutions/front-door/manifest.json"
LIMIT = 4 * 1024 * 1024
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}")
VARIABLES = frozenset({
    "fd_OrderToolsMcpUrl", "fd_LogisticsAgentCardUrl", "fd_FoundryProjectEndpoint",
})
SCALAR_TYPES = {"string": str, "boolean": bool, "integer": int, "number": float, "null": type(None)}
YAML_ENUMS = frozenset({
    "ConnectorTool", "Invoker", "InvokeAgent", "ValueReference",
    "AgentToAgentTool", "InvokeA2A", "McpTool", "InvokeServer",
})
YAML_IDENTIFIER = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*[./_-][A-Za-z0-9_./-]*|/[A-Za-z][A-Za-z0-9_./-]*)")
YAML_QUOTED = re.compile(
    '"(?:[\\x20-\\x21\\x23-\\x5b\\x5d-\\x7e\x5cu00a0-\x5cu2027\x5cu202a-\x5cud7ff\x5cue000-\x5cufffd\\U00010000-\\U0010ffff]'
    r'|\\(?:["\\/bfnrt]|u(?:[0-9a-cA-Ce-fE-F][0-9a-fA-F]{3}|[dD][0-7][0-9a-fA-F]{2})))*"'
)


class BoundaryError(ValueError):
    """The input is outside the reviewed publication schema."""

    def __init__(self, _message=None, *, category=None):
        super().__init__("snapshot boundary rejected")
        self.category = category


def require(condition, category=None):
    if not condition:
        raise BoundaryError(category=category)


def pairs(values):
    result = {}
    for key, value in values:
        require(key not in result, "unknown-field")
        result[key] = value
    return result


def load_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: require(False, "type"))
    except BoundaryError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise BoundaryError("snapshot boundary rejected") from None


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def yaml_bytes(value):
    serialized = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    result = []
    for character in serialized:
        code = ord(character)
        require(code <= 0xd7ff or 0xe000 <= code <= 0x10ffff)
        result.append(character if code <= 0x7e or code >= 0x10000 else "\\u" + format(code, "04x"))
    return "".join(result).encode()


def same_tree(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return (left.keys() == right.keys() and all(type(key) is str for key in left)
                and all(same_tree(left[key], right[key]) for key in left))
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(same_tree(a, b) for a, b in zip(left, right))
    return (not isinstance(left, float) or math.isfinite(left)) and left == right


def validate_schema(schema, typed=False, depth=0, yaml=False):
    require(depth < 60)
    if isinstance(schema, dict) and set(schema) == {"$scalar"}:
        policy = schema["$scalar"]
        require(set(policy) == {"type", "value"} and policy["type"] in SCALAR_TYPES)
        require(not yaml or policy["type"] == "string")
        require(type(policy["value"]) is SCALAR_TYPES[policy["type"]]
                and same_tree(policy["value"], policy["value"]))
    elif isinstance(schema, dict) and set(schema) in ({"$slot"}, {"$derive"}):
        require(next(iter(schema.values()))["type"] == "string")
    elif isinstance(schema, dict) and set(schema) == {"$json"}:
        require(set(schema["$json"]) == {"type", "schema"} and schema["$json"]["type"] == "string")
        validate_schema(schema["$json"]["schema"], True, depth + 1)
    elif isinstance(schema, dict) and set(schema) == {"$yaml"}:
        require(set(schema["$yaml"]) == {"fields", "layout"})
        validate_schema(schema["$yaml"]["fields"], True, depth + 1, yaml=True)
    elif isinstance(schema, dict):
        require(all(type(key) is str for key in schema))
        for value in schema.values():
            validate_schema(value, typed, depth + 1, yaml)
    elif isinstance(schema, list):
        for value in schema:
            validate_schema(value, typed, depth + 1, yaml)
    else:
        require(not typed)


def yaml_string(value):
    if value.startswith('"'):
        require(YAML_QUOTED.fullmatch(value), "type")
        decoded = load_json(value)
        require(type(decoded) is str)
        return decoded
    require(value in YAML_ENUMS or YAML_IDENTIFIER.fullmatch(value), "type")
    return value


def load_yaml(raw, policy):
    if raw.lstrip().startswith(("{", "[", '"')):
        for token in re.findall(r'"(?:[^"\\]|\\.)*"', raw):
            yaml_string(token)
        return load_json(raw)
    missing = object()

    def skeleton(schema):
        if isinstance(schema, dict) and any(key.startswith("$") for key in schema):
            return missing
        if isinstance(schema, dict):
            return {key: skeleton(value) for key, value in schema.items()}
        require(isinstance(schema, list))
        return [skeleton(value) for value in schema]

    result, assigned = skeleton(policy["fields"]), set()
    lines = raw.removesuffix("\n").split("\n")
    require(len(lines) == len(policy["layout"]), "unknown-field")
    for line, item in zip(lines, policy["layout"]):
        if set(item) == {"literal"}:
            require(line == item["literal"])
            continue
        require(set(item) == {"path", "prefix"} and line.startswith(item["prefix"]))
        path = tuple(item["path"])
        require(path and path not in assigned)
        assigned.add(path)
        parent = result
        for key in path[:-1]:
            parent = parent[key]
        require(parent[path[-1]] is missing)
        parent[path[-1]] = yaml_string(line[len(item["prefix"]):])

    def complete(value):
        require(value is not missing)
        for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
            complete(item)

    complete(result)
    return result


def text(raw):
    require(len(raw) <= LIMIT)
    try:
        result = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeError:
        raise BoundaryError("snapshot boundary rejected") from None
    require('\x0d' not in result and "\x00" not in result)
    return result


def xml_node(raw, namespaces=None):
    allowed = {} if namespaces is None else namespaces
    depth, declarations = 0, set()

    def start(_name, _attributes):
        nonlocal depth
        depth += 1

    def end(_name):
        nonlocal depth
        depth -= 1

    def namespace(prefix, uri):
        require(depth == 0 and prefix not in declarations and prefix in allowed and allowed[prefix] == uri,
                "namespace")
        declarations.add(prefix)

    def declaration(version, encoding, standalone):
        require(version == "1.0" and encoding in {None, "utf-8", "UTF-8"} and standalone == -1)

    try:
        parser = xml.parsers.expat.ParserCreate(namespace_separator="}")
        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.CharacterDataHandler = lambda _value: None
        parser.StartNamespaceDeclHandler = namespace
        parser.EndNamespaceDeclHandler = lambda _prefix: None
        parser.XmlDeclHandler = declaration
        parser.DefaultHandler = lambda value: require(set(value) <= {" ", '\x09', "\n"})
        decoded = text(raw)
        parser.Parse(decoded, True)
        root = ET.fromstring(decoded)
    except BoundaryError:
        raise
    except (ET.ParseError, xml.parsers.expat.ExpatError, ValueError):
        raise BoundaryError("snapshot boundary rejected") from None

    def convert(node, depth=0):
        require(depth < 40 and len(node) < 200)
        require(not (node.tail or "").strip())
        return {
            "tag": node.tag, "attributes": dict(node.attrib),
            "text": node.text if node.text and node.text.strip() else None,
            "children": [convert(child, depth + 1) for child in node],
        }

    return convert(root)


def endpoint(value, policy, inverse=False):
    require(policy["name"] in VARIABLES)
    projection, path = policy["projection"], policy["path"]
    require(projection in {"url", "host", "origin"})
    require(path.startswith("/") and not path.startswith("//") and "?" not in path and "#" not in path)
    if not inverse and projection == "host":
        require(isinstance(value, str) and re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", value))
        value = "https://" + value + path
    elif not inverse and projection == "origin":
        require(isinstance(value, str) and value.endswith("/"))
        value = value[:-1] + path
    require(isinstance(value, str) and len(value) < 2048)
    parsed = urlsplit(value)
    require(parsed.scheme == "https" and parsed.hostname and not parsed.username
            and not parsed.password and not parsed.query and not parsed.fragment
            and parsed.port in {None, 443} and parsed.path == path)
    require(parsed.netloc == parsed.hostname)
    if not inverse or projection == "url":
        return value
    return parsed.hostname if projection == "host" else "https://" + parsed.hostname + "/"


def identity(value, policy, inverse=False):
    require(isinstance(value, str))
    form = policy.get("form", "logical")
    if form == "guid":
        try:
            normalized = str(uuid.UUID(value.strip("{}")))
        except ValueError:
            raise BoundaryError("snapshot boundary rejected") from None
        require(value.lower() in {normalized, "{" + normalized + "}"})
        return "{" + normalized + "}" if inverse and policy.get("braces") else normalized
    if form == "api":
        require(re.fullmatch(r"/providers/Microsoft\.PowerApps/apis/[A-Za-z0-9_-]{1,255}", value))
    else:
        require(form == "logical" and SEGMENT.fullmatch(value))
    return value


def match(actual, schema, bindings, depth=0, typed=False):
    require(depth < 60)
    if isinstance(schema, dict) and set(schema) == {"$scalar"}:
        policy = schema["$scalar"]
        require(type(actual) is SCALAR_TYPES[policy["type"]], "type")
        require(same_tree(actual, policy["value"]), "literal")
    elif isinstance(schema, dict) and set(schema) == {"$slot"}:
        policy = schema["$slot"]
        require(policy["type"] == "string" and type(actual) is str, "type")
        require(policy["kind"] in {"identity", "endpoint"})
        value = endpoint(actual, policy) if policy["kind"] == "endpoint" else identity(actual, policy)
        if policy["kind"] == "identity":
            require(actual == identity(value, policy, inverse=True))
        name = policy["kind"] + "." + policy["name"]
        require(name not in bindings or bindings[name] == value)
        bindings[name] = value
    elif isinstance(schema, dict) and set(schema) == {"$derive"}:
        derive = schema["$derive"]
        require(derive["type"] == "string" and type(actual) is str, "type")
        require("identity." + derive["name"] in bindings)
        require(actual == derive["prefix"] + bindings["identity." + derive["name"]] + derive["suffix"])
    elif isinstance(schema, dict) and set(schema) == {"$json"}:
        require(schema["$json"]["type"] == "string" and type(actual) is str, "type")
        match(load_json(actual), schema["$json"]["schema"], bindings, depth + 1, True)
    elif isinstance(schema, dict) and set(schema) == {"$yaml"}:
        require(type(actual) is str, "type")
        match(load_yaml(actual, schema["$yaml"]), schema["$yaml"]["fields"], bindings, depth + 1, True)
    elif isinstance(schema, dict):
        require(isinstance(actual, dict), "type")
        require(set(actual) == set(schema), "unknown-field")
        for key in schema:
            match(actual[key], schema[key], bindings, depth + 1, typed)
    elif isinstance(schema, list):
        require(isinstance(actual, list), "type")
        require(len(actual) == len(schema), "unknown-field")
        for value, item in zip(actual, schema):
            match(value, item, bindings, depth + 1, typed)
    else:
        require(not typed and type(actual) is type(schema), "type")
        require(same_tree(actual, schema), "literal")


def render(schema, bindings=None):
    if isinstance(schema, dict) and set(schema) == {"$scalar"}:
        return schema["$scalar"]["value"]
    if isinstance(schema, dict) and set(schema) == {"$slot"}:
        policy = schema["$slot"]
        if bindings is None:
            return {"$runtime": policy}
        key = policy["kind"] + "." + policy["name"]
        require(key in bindings)
        return endpoint(bindings[key], policy, True) if policy["kind"] == "endpoint" else identity(bindings[key], policy, True)
    if isinstance(schema, dict) and set(schema) == {"$derive"}:
        derive = schema["$derive"]
        if bindings is None:
            return {"$runtime": {"kind": "derived", **derive}}
        return derive["prefix"] + bindings["identity." + derive["name"]] + derive["suffix"]
    if isinstance(schema, dict) and set(schema) == {"$json"}:
        return json.dumps(render(schema["$json"]["schema"], bindings), ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False)
    if isinstance(schema, dict) and set(schema) == {"$yaml"}:
        return render(schema["$yaml"]["fields"], bindings)
    if isinstance(schema, dict):
        return {key: render(value, bindings) for key, value in schema.items()}
    if isinstance(schema, list):
        return [render(value, bindings) for value in schema]
    return schema


def scalar(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) if isinstance(value, dict) else value


def encode(entry, bindings=None):
    if entry["format"] == "asset":
        return (DEFINITION.parent / entry["asset"]).read_bytes()
    validate_schema(entry["schema"], entry["format"] == "json")
    value = render(entry["schema"], bindings)
    if entry["format"] == "yaml":
        return yaml_bytes(value)
    if entry["format"] == "json":
        return json_bytes(value)
    require(entry["format"] == "xml")

    def convert(node):
        element = ET.Element(node["tag"], {k: scalar(v) for k, v in node["attributes"].items()})
        element.text = scalar(node["text"]) if node["text"] is not None else None
        for child in node["children"]:
            element.append(convert(child))
        return element

    root = convert(value)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def safe_path(path):
    require(isinstance(path, str) and len(path) <= 1024 and "\\" not in path)
    parts = PurePosixPath(path).parts
    require(parts and not path.startswith("/") and all(part not in {"", ".", ".."} for part in path.split("/")))
    require(len(parts) <= 8)


def path_bindings(path, pattern, bindings):
    names = re.findall(r"\{([a-zA-Z0-9_.-]+)\}", pattern)
    fragments = re.split(r"\{[a-zA-Z0-9_.-]+\}", pattern)
    expression = "([A-Za-z0-9_][A-Za-z0-9_.-]{0,255})".join(re.escape(v) for v in fragments)
    found = re.fullmatch(expression, path)
    require(found is not None)
    for name, value in zip(names, found.groups()):
        key = "identity." + name
        require(key not in bindings or bindings[key] == value)
        bindings[key] = value


def materialized_path(pattern, bindings):
    return re.sub(r"\{([a-zA-Z0-9_.-]+)\}", lambda m: bindings["identity." + m[1]], pattern)


def source_tree(manifest):
    return {entry["output"]: encode(entry) for entry in manifest["files"]}


def expected_payload(schema, bindings):
    if isinstance(schema, dict) and set(schema) == {"$json"}:
        return ("json", expected_payload(schema["$json"]["schema"], bindings))
    if isinstance(schema, dict) and set(schema) == {"$yaml"}:
        return expected_payload(schema["$yaml"]["fields"], bindings)
    if isinstance(schema, dict) and set(schema) in ({"$scalar"}, {"$slot"}, {"$derive"}):
        return render(schema, bindings)
    if isinstance(schema, dict):
        return {key: expected_payload(value, bindings) for key, value in schema.items()}
    if isinstance(schema, list):
        return [expected_payload(value, bindings) for value in schema]
    return schema


def parsed_payload(actual, schema, depth=0):
    require(depth < 60)
    if isinstance(schema, dict) and set(schema) == {"$json"}:
        require(type(actual) is str)
        return ("json", parsed_payload(load_json(actual), schema["$json"]["schema"], depth + 1))
    if isinstance(schema, dict) and set(schema) == {"$yaml"}:
        require(type(actual) is str)
        return parsed_payload(load_yaml(actual, schema["$yaml"]), schema["$yaml"]["fields"], depth + 1)
    if isinstance(schema, dict) and set(schema) in ({"$scalar"}, {"$slot"}, {"$derive"}):
        return actual
    if isinstance(schema, dict):
        require(type(actual) is dict and actual.keys() == schema.keys())
        return {key: parsed_payload(actual[key], value, depth + 1) for key, value in schema.items()}
    if isinstance(schema, list):
        require(type(actual) is list and len(actual) == len(schema))
        return [parsed_payload(value, item, depth + 1) for value, item in zip(actual, schema)]
    return actual


def parse_file(raw, entry):
    actual = (xml_node(raw, entry.get("namespaces")) if entry["format"] == "xml" else
              load_json(text(raw)) if entry["format"] == "json" else text(raw))
    return parsed_payload(actual, entry["schema"])


def verify_round_trip(before, after, manifest, bindings):
    expected = {materialized_path(entry["input"], bindings) for entry in manifest["files"]}
    require(before.keys() == after.keys() == expected)
    for entry in manifest["files"]:
        name = materialized_path(entry["input"], bindings)
        if entry["format"] == "asset":
            require(before[name] == after[name] == encode(entry))
        else:
            require(same_tree(parse_file(before[name], entry), parse_file(after[name], entry)))
            require(same_tree(parse_file(after[name], entry), expected_payload(entry["schema"], bindings)))


def binding_schema(manifest):
    aliases, spellings, variables = {}, {}, set()

    def declare(policy):
        kind, name = policy["kind"], policy["name"]
        require(kind in {"identity", "endpoint"} and isinstance(name, str)
                and re.fullmatch(r"[A-Za-z0-9_.-]+", name))
        key = kind + "." + name
        folded = key.casefold()
        require(folded not in spellings or spellings[folded] == key)
        spellings[folded] = key
        if kind == "identity":
            normalized = {"kind": kind, "name": name, "form": policy.get("form", "logical")}
            require(normalized["form"] in {"logical", "api", "guid"})
        else:
            require(name in VARIABLES)
            normalized = {"kind": kind, "name": name, "projection": "url", "path": policy["path"]}
        require(key not in aliases or aliases[key] == normalized)
        aliases[key] = normalized

    def visit(value, depth=0):
        require(depth < 60)
        if isinstance(value, dict):
            if set(value) == {"$slot"}:
                declare(value["$slot"])
            elif set(value) == {"$derive"}:
                declare({"kind": "identity", "name": value["$derive"]["name"]})
            else:
                for item in value.values():
                    visit(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                visit(item, depth + 1)

    for entry in manifest["files"]:
        for name in re.findall(r"\{([a-zA-Z0-9_.-]+)\}", entry["input"]):
            declare({"kind": "identity", "name": name})
        if entry["format"] != "asset":
            visit(entry["schema"])
        if entry["format"] == "xml" and entry["schema"]["tag"] == "environmentvariabledefinition":
            name = entry["schema"]["attributes"]["schemaname"]
            require(isinstance(name, str) and name in VARIABLES and name not in variables)
            require(entry["input"] == "environmentvariabledefinitions/" + name + "/environmentvariabledefinition.xml")
            variables.add(name)
    return aliases


def validate_bindings(bindings, aliases):
    require(isinstance(bindings, dict) and set(bindings) == set(aliases))
    identities = {name.casefold(): "variable." + name for name in VARIABLES}
    for key, policy in aliases.items():
        value = bindings[key]
        if policy["kind"] == "endpoint":
            require(endpoint(value, policy) == value)
            continue
        require(identity(value, policy) == value)
        normalized = value.rsplit("/", 1)[-1].casefold() if policy["form"] == "api" else value.casefold()
        require(normalized not in identities)
        identities[normalized] = key


def sanitize_tree(files, manifest):
    aliases = binding_schema(manifest)
    require(0 < len(files) <= 100 and sum(map(len, files.values())) <= 16 * LIMIT)
    for path in files:
        safe_path(path)
    require(len({p.casefold() for p in files}) == len(files))
    expected = source_tree(manifest)
    if files == expected:
        return expected, {}
    require(len(files) == len(manifest["files"]), "unknown-file")
    remaining, bindings = dict(files), {}
    for entry in manifest["files"]:
        matches, failures = [], []
        for path, raw in remaining.items():
            trial = dict(bindings)
            path_matched = False
            try:
                path_bindings(path, entry["input"], trial)
                path_matched = True
                require(len(raw) <= LIMIT)
                if entry["format"] == "asset":
                    require(raw == encode(entry))
                else:
                    actual = (
                        xml_node(raw, entry.get("namespaces")) if entry["format"] == "xml" else
                        load_json(text(raw)) if entry["format"] == "json" else text(raw)
                    )
                    match(actual, entry["schema"], trial, typed=entry["format"] == "json")
                matches.append((path, trial))
            except (BoundaryError, ValueError, TypeError, KeyError, RecursionError) as error:
                if path_matched:
                    failures.append(getattr(error, "category", None) or "schema")
                continue
        if not matches:
            category = next((name for name in (
                "namespace", "unknown-field", "type", "literal", "schema",
            ) if name in failures), "unknown-file")
            raise BoundaryError(category=category)
        require(len(matches) == 1, "mapping")
        path, bindings = matches[0]
        del remaining[path]
    require(not remaining)
    try:
        validate_bindings(bindings, aliases)
    except BoundaryError:
        raise BoundaryError(category="mapping") from None
    return expected, bindings


def materialize_tree(source, manifest, bindings):
    require(source == source_tree(manifest))
    try:
        validate_bindings(bindings, binding_schema(manifest))
    except BoundaryError:
        raise BoundaryError(category="mapping") from None
    try:
        result = {materialized_path(entry["input"], bindings): encode(entry, bindings) for entry in manifest["files"]}
    except KeyError:
        raise BoundaryError("snapshot boundary rejected") from None
    _, checked = sanitize_tree(result, manifest)
    require(same_tree(checked, bindings))
    verify_round_trip(result, result, manifest, bindings)
    return result


def read_tree(root):
    result = {}
    for path in root.rglob("*"):
        require(not path.is_symlink())
        require(path.is_file() or path.is_dir())
        if path.is_file():
            require(path.stat().st_size <= LIMIT)
            result[path.relative_to(root).as_posix()] = path.read_bytes()
    return result


def write_tree(root, files):
    require(not root.exists())
    root.mkdir(mode=0o700, parents=True)
    for name, data in files.items():
        safe_path(name)
        path = root / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o600)


def validate_archive(path, manifest=None, bindings=None):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        require(0 < len(entries) <= 100 and sum(v.file_size for v in entries) <= 16 * LIMIT)
        names = []
        for entry in entries:
            safe_path(entry.filename)
            mode = stat.S_IFMT(entry.external_attr >> 16)
            require(not entry.is_dir() and entry.file_size <= LIMIT
                    and not entry.flag_bits & 1 and mode in {0, stat.S_IFREG}
                    and entry.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
            names.append(entry.filename)
            archive.read(entry)
        require(len({v.casefold() for v in names}) == len(names))
        if manifest is not None and bindings is not None:
            require(set(names) == {materialized_path(v, bindings) for v in manifest["archive"]})
        elif manifest is not None:
            require(len(names) == len(manifest["archive"]))
            for name in names:
                matches = 0
                for pattern in manifest["archive"]:
                    try:
                        path_bindings(name, pattern, {})
                        matches += 1
                    except BoundaryError:
                        pass
                require(matches > 0)
