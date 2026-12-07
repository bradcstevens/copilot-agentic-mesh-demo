#!/usr/bin/env python3.12
"""Offline synthetic/private-native replay; never authorizes or uploads a package."""

import base64
import binascii
import datetime
import json
import re
import struct
import sys
import uuid
import zlib


MAX_PACKAGE = 2 * 1024 * 1024
MAX_MANIFEST = 64 * 1024
MAX_ICON = 256 * 1024
MEMBERS = {"manifest.json": MAX_MANIFEST, "color.png": MAX_ICON, "outline.png": MAX_ICON}
NATIVE_MEMBERS = {**MEMBERS, "packageMetadata.json": MAX_MANIFEST}
PUBLIC_REPOSITORY_ROOT = "https://github.com/bradcstevens/copilot-agentic-mesh-demo"
NATIVE_SCHEMA = "https://developer.microsoft.com/en-us/json-schemas/teams/v1.24/MicrosoftTeams.schema.json"
CATEGORIES = frozenset({"configuration", "contents", "schema", "identity", "icons", "internal"})
STAGES = (
    "package schema: synthetic-profile-only",
    "package contents: success",
    "package identity: success",
    "package icons: success",
    "package publication: disabled-policy",
)
DESCRIPTION = (
    "A Microsoft platform demo for multi-agent orchestration, interoperability, and governance. "
    "Agentic Mesh demonstrates how a primary agent in Microsoft 365 Copilot can coordinate "
    "specialized agents and business tools across Copilot Studio/Power Platform, Microsoft "
    "Foundry, and external ecosystems. It combines Microsoft Agent Framework where appropriate "
    "with MCP and A2A integration patterns. The evolving demo goes beyond connecting agents "
    "to show how organizations can evaluate quality, trace execution, observe behavior, manage "
    "identities, and govern their agent ecosystem through Microsoft Foundry and Microsoft "
    "Agent 365—with extension paths to agents hosted on AWS, Google Cloud, and other platforms."
)
URL_PATHS = {
    "websiteUrl": "/blob/main/README.md",
    "privacyUrl": "/blob/main/docs/ci.md#package-privacy-notice",
    "termsOfUseUrl": "/blob/main/docs/ci.md#package-use-terms",
}


class PackageRejected(ValueError):
    """A fixed category is the only permitted rejection detail."""

    def __init__(self, category):
        self.category = category if category in CATEGORIES else "internal"
        super().__init__("package validation rejected")


def require(condition, category):
    if not condition:
        raise PackageRejected(category)


def pairs(values):
    result = {}
    for key, value in values:
        require(key not in result, "schema")
        result[key] = value
    return result


def load_json(raw):
    try:
        return json.loads(
            raw.decode("utf-8", errors="strict"), object_pairs_hook=pairs,
            parse_constant=lambda _: require(False, "schema"),
        )
    except (ValueError, UnicodeError, RecursionError):
        raise PackageRejected("schema") from None


def same(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    return left == right


def public_identity(repository_root):
    require(type(repository_root) is str and repository_root == PUBLIC_REPOSITORY_ROOT,
            "configuration")
    return {
        "developer": {
            "name": "Agentic Mesh",
            **{name: repository_root + path for name, path in URL_PATHS.items()},
        },
        "name": {"short": "Agentic Mesh", "full": "Agentic Mesh"},
        "description": {
            "short": "One conversation. Connected agents. Visibility and control.",
            "full": DESCRIPTION,
        },
    }


def manifest_profile(expected, repository_root):
    require(type(expected) is dict and set(expected) == {"app_id", "bot_id", "version"},
            "configuration")
    for key in ("app_id", "bot_id"):
        value = expected[key]
        require(type(value) is str, "configuration")
        try:
            identity = uuid.UUID(value)
        except ValueError:
            raise PackageRejected("configuration") from None
        require(str(identity) == value and identity.int != 0, "configuration")
    version = expected["version"]
    require(type(version) is str and re.fullmatch(
        r"(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})", version,
    ) and all(int(part) <= 65535 for part in version.split(".")), "configuration")
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.17/MicrosoftTeams.schema.json",
        "manifestVersion": "1.17",
        "version": version,
        "id": expected["app_id"],
        **public_identity(repository_root),
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#FFFFFF",
        "bots": [{
            "botId": expected["bot_id"], "scopes": ["personal"],
            "supportsFiles": False, "isNotificationOnly": False,
        }],
        "permissions": ["identity", "messageTeamMembers"],
        "validDomains": [],
    }


def inflate(raw, size, category, window_bits):
    try:
        decoder = zlib.decompressobj(window_bits)
        content = decoder.decompress(raw, size + 1)
        require(decoder.eof and not decoder.unused_data
                and not decoder.unconsumed_tail, category)
        return content
    except zlib.error:
        raise PackageRejected(category) from None


def zip_time(clock, day):
    try:
        datetime.datetime(
            1980 + (day >> 9), (day >> 5) & 15, day & 31,
            clock >> 11, (clock >> 5) & 63, (clock & 31) * 2,
        )
        return True
    except ValueError:
        return False


def archive_members(raw, *, native=False):
    limits = NATIVE_MEMBERS if native else MEMBERS
    require(type(raw) is bytes and 22 <= len(raw) <= MAX_PACKAGE, "contents")
    end = struct.unpack("<4s4H2IH", raw[-22:])
    require(end[:5] == (b"PK\x05\x06", 0, 0, len(limits), len(limits))
            and end[-1] == 0, "contents")
    central_size, central_offset = end[5:7]
    require(central_offset + central_size == len(raw) - 22, "contents")
    local_offset, cursor, seen, members = 0, central_offset, set(), {}
    first_time = None
    for _ in limits:
        require(cursor + 46 <= len(raw) - 22, "contents")
        header = struct.unpack("<4s6H3I5H2I", raw[cursor:cursor + 46])
        (signature, creator, needed, flags, method, clock, day, crc,
         compressed, expanded, name_length, extra, comment, disk,
         attributes, external, offset) = header
        require(
            signature == b"PK\x01\x02"
            and creator in ({20} if native else {20, 20 | (3 << 8)})
            and needed == 20 and flags == 0 and method in {0, 8}
            and (zip_time(clock, day) and first_time in (None, (clock, day))
                 if native else clock == 0 and day == 33)
            and extra == comment == disk == attributes == 0
            and external == (0 if native else 0o600 << 16) and offset == local_offset
            and offset + 30 + name_length + compressed <= central_offset,
            "contents",
        )
        first_time = (clock, day)
        name = raw[cursor + 46:cursor + 46 + name_length]
        require(name in {key.encode("ascii") for key in limits} and name not in seen,
                "contents")
        seen.add(name)
        require(expanded <= limits[name.decode("ascii")] and compressed <= MAX_PACKAGE,
                "contents")
        local = struct.unpack("<4s5H3I2H", raw[offset:offset + 30])
        require(
            local == (b"PK\x03\x04", needed, flags, method, clock, day, crc,
                      compressed, expanded, name_length, 0)
            and raw[offset + 30:offset + 30 + name_length] == name,
            "contents",
        )
        local_offset = offset + 30 + name_length + compressed
        payload = raw[offset + 30 + name_length:local_offset]
        if method == 0:
            content = payload
        else:
            content = inflate(payload, expanded, "contents", -15)
        require(len(content) == expanded and zlib.crc32(content) == crc, "contents")
        members[name.decode("ascii")] = content
        cursor += 46 + name_length
    require(local_offset == central_offset and cursor == len(raw) - 22, "contents")
    return members


def validate_png(raw, size, *, native=False):
    require(type(raw) is bytes and len(raw) <= MAX_ICON
            and raw.startswith(b"\x89PNG\r\n\x1a\n"), "icons")
    cursor, chunks = 8, []
    sequence = ((b"IHDR", b"sRGB", b"gAMA", b"pHYs", b"IDAT", b"IEND")
                if native else (b"IHDR", b"IDAT", b"IEND"))
    for kind in sequence:
        require(cursor + 12 <= len(raw), "icons")
        length = struct.unpack(">I", raw[cursor:cursor + 4])[0]
        stop = cursor + 12 + length
        require(stop <= len(raw) and raw[cursor + 4:cursor + 8] == kind, "icons")
        payload = raw[cursor + 8:stop - 4]
        require(struct.unpack(">I", raw[stop - 4:stop])[0] == zlib.crc32(kind + payload),
                "icons")
        chunks.append(payload)
        cursor = stop
    require(cursor == len(raw) and chunks[0] == struct.pack(
        ">2I5B", size, size, 8, 6, 0, 0, 0,
    ) and chunks[-1] == b"" and (not native or chunks[1:4] == [
        b"\0", struct.pack(">I", 45455),
        struct.pack(">2IB", *((3779, 3779, 1) if size == 192 else (2834, 2834, 1))),
    ]), "icons")
    expected_size = size * (size * 4 + 1)
    pixels = inflate(chunks[-2], expected_size, "icons", zlib.MAX_WBITS)
    require(len(pixels) == expected_size
            and all(pixels[row * (size * 4 + 1)] in (range(5) if native else (0,))
                    for row in range(size)), "icons")


def validate_icons(members, icons, *, native=False):
    require(type(icons) is dict and set(icons) == {"color.png", "outline.png"}, "configuration")
    for name, size in (("color.png", 192), ("outline.png", 32)):
        validate_png(icons[name], size, native=native)
        require(members[name] == icons[name], "icons")


def validate_replay(raw, *, expected, icons, repository_root):
    """Compare a bounded package with one synthetic, closed v1.17 profile."""
    profile = manifest_profile(expected, repository_root)
    members = archive_members(raw)
    manifest = load_json(members["manifest.json"])
    require(type(manifest) is dict, "schema")
    require(same(manifest, profile), "identity")
    validate_icons(members, icons)
    return STAGES


TEXT, GUID, ENVIRONMENT, AGENT_NAME, TIME, PARTNER = (object() for _ in range(6))


def canonical_guid(value):
    try:
        parsed = uuid.UUID(value)
        return type(value) is str and str(parsed) == value and parsed.int != 0
    except (ValueError, TypeError, AttributeError):
        return False


def native_match(value, schema):
    if schema is TEXT:
        return (type(value) is str and 0 < len(value) <= 4000
                and all(character != "\0" and not 0xd800 <= ord(character) <= 0xdfff
                        for character in value))
    if schema is GUID:
        return canonical_guid(value)
    if schema is ENVIRONMENT:
        return (type(value) is str and value.startswith("Default-")
                and canonical_guid(value[8:]))
    if schema is AGENT_NAME:
        return type(value) is str and re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]{0,63}/[A-Za-z][A-Za-z0-9_]{0,127}", value,
        ) is not None
    if schema is TIME:
        try:
            return (type(value) is str and datetime.datetime.strptime(
                value, "%Y-%m-%dT%H:%M:%SZ",
            ).strftime("%Y-%m-%dT%H:%M:%SZ") == value)
        except ValueError:
            return False
    if schema is PARTNER:
        return type(value) is str and re.fullmatch(r"[0-9]{7}", value) is not None
    if type(value) is not type(schema):
        return False
    if isinstance(schema, dict):
        return value.keys() == schema.keys() and all(native_match(value[k], schema[k]) for k in schema)
    if isinstance(schema, list):
        return len(value) == len(schema) and all(native_match(a, b) for a, b in zip(value, schema))
    return value == schema


def validate_native_replay(raw, *, icons, expected_bot_id, schema_check):
    """Inspect one private Studio shape; its builder metadata is never publishable."""
    require(canonical_guid(expected_bot_id) and callable(schema_check), "configuration")
    members = archive_members(raw, native=True)
    manifest = load_json(members["manifest.json"])
    metadata = load_json(members["packageMetadata.json"])
    try:
        schema_check(manifest)
    except Exception:
        raise PackageRejected("schema") from None
    shape = {
        "$schema": NATIVE_SCHEMA, "manifestVersion": "1.24", "version": TEXT, "id": GUID,
        "developer": {"name": TEXT, "websiteUrl": TEXT, "privacyUrl": TEXT,
                      "termsOfUseUrl": TEXT, "mpnId": PARTNER},
        "name": {"short": TEXT, "full": TEXT},
        "description": {"short": TEXT, "full": TEXT},
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#07687d",
        "bots": [{
            "botId": GUID, "scopes": ["personal", "copilot"], "supportsFiles": True,
            "isNotificationOnly": False, "supportsCalling": True,
            "registrationInfo": {"source": "microsoftCopilotStudio", "environment": ENVIRONMENT,
                                 "schemaName": AGENT_NAME, "clusterCategory": "prod"},
        }],
        "validDomains": ["*.botframework.com", "*.*.botframework.com",
                         "copilotstudio.microsoft.com", "copilotstudio.preview.microsoft.com"],
        "copilotAgents": {"customEngineAgents": [{"id": GUID, "type": "bot"}]},
    }
    metadata_shape = {
        "sensitivityLabels": [],
        "builderInfo": {
            "environmentId": ENVIRONMENT, "copilotStudioAgentId": GUID,
            "builderName": "CopilotStudio", "creatorId": GUID,
            "owners": [{"entityId": GUID, "entityType": "User"}],
            "realm": "PROD", "createdOn": TIME,
        },
    }
    require(native_match(manifest, shape) and native_match(metadata, metadata_shape), "contents")
    validate_icons(members, icons, native=True)
    public = public_identity(PUBLIC_REPOSITORY_ROOT)
    identity = all((
        manifest["name"] == public["name"], manifest["description"] == public["description"],
        all(manifest["developer"][key] == value for key, value in public["developer"].items()),
        manifest["bots"][0]["botId"] == expected_bot_id,
    ))
    return (
        "package schema: success", "package contents: success",
        "package identity: " + ("success" if identity else "mismatch"),
        "package icons: success", "package publication: disabled-policy",
    )


def main():
    try:
        require(len(sys.argv) == 1, "configuration")
        raw = sys.stdin.buffer.read(4 * MAX_PACKAGE + 1)
        require(len(raw) <= 4 * MAX_PACKAGE, "configuration")
        envelope = load_json(raw)
        require(type(envelope) is dict and set(envelope) == {
            "package", "expected", "icons", "repository_root",
        }, "configuration")
        require(type(envelope["package"]) is str and type(envelope["icons"]) is dict
                and set(envelope["icons"]) == {"color.png", "outline.png"}
                and all(type(value) is str for value in envelope["icons"].values()),
                "configuration")
        try:
            package = base64.b64decode(envelope["package"], validate=True)
            icons = {name: base64.b64decode(value, validate=True)
                     for name, value in envelope["icons"].items()}
        except (ValueError, binascii.Error):
            raise PackageRejected("configuration") from None
        stages = validate_replay(
            package, expected=envelope["expected"], icons=icons,
            repository_root=envelope["repository_root"],
        )
        print("\n".join(stages))
        return 3
    except PackageRejected as error:
        print(f"package validation: failure ({error.category})")
    except Exception:
        print("package validation: failure (internal)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
