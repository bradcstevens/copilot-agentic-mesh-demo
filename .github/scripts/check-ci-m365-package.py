#!/usr/bin/env python3.12
"""Replay a documented app-package shape with entirely synthetic identities."""

import base64
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest
import uuid
import warnings
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(os.environ.get("M365_PACKAGE_SOURCE", ROOT / "scripts/m365-package.py"))
SPEC = importlib.util.spec_from_file_location("m365_package", SOURCE)
PACKAGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKAGE)


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(
        ">I", zlib.crc32(kind + data),
    )


def png(size, *, signature=b"\x89PNG\r\n\x1a\n", header=b"IHDR", compressed=None,
        native=False, row_filter=0):
    return (
        signature
        + chunk(header, struct.pack(">2I5B", size, size, 8, 6, 0, 0, 0))
        + (chunk(b"sRGB", b"\0") + chunk(b"gAMA", struct.pack(">I", 45455))
           + chunk(b"pHYs", struct.pack(">2IB", *((3779, 3779, 1)
                         if size == 192 else (2834, 2834, 1)))) if native else b"")
        + chunk(b"IDAT", zlib.compress((bytes([row_filter]) + b"\0\0\0\0" * size) * size)
                if compressed is None else compressed)
        + chunk(b"IEND", b"")
    )


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "app_id": str(uuid.uuid4()), "bot_id": str(uuid.uuid4()), "version": "1.0.0",
        }
        source = (ROOT / ".github/fixtures/m365-package/manifest.json").read_text()
        self.manifest = json.loads(
            source.replace("<app-id>", self.expected["app_id"])
            .replace("<bot-id>", self.expected["bot_id"]),
        )
        self.icons = {"color.png": png(192), "outline.png": png(32)}
        self.repository = "https://github.com/bradcstevens/copilot-agentic-mesh-demo"

    def archive(self, manifest=None, members=None, method=zipfile.ZIP_STORED, *, native=False):
        manifest = self.manifest if manifest is None else manifest
        files = {
            "manifest.json": json.dumps(manifest, ensure_ascii=False).encode(),
            **self.icons,
        } if members is None else members
        stream = io.BytesIO()
        with warnings.catch_warnings(), zipfile.ZipFile(stream, "w") as archive:
            warnings.simplefilter("ignore", UserWarning)
            for name, value in files.items():
                info = zipfile.ZipInfo(name)
                info.compress_type = method
                if native:
                    info.create_system = 0
                    info.date_time = (2026, 1, 1, 0, 0, 0)
                archive.writestr(info, value)
        raw = bytearray(stream.getvalue())
        if native:
            cursor = struct.unpack_from("<I", raw, len(raw) - 6)[0]
            for _ in files:
                struct.pack_into("<I", raw, cursor + 38, 0)
                name, extra, comment = struct.unpack_from("<3H", raw, cursor + 28)
                cursor += 46 + name + extra + comment
        return bytes(raw)

    def replay(self, raw=None, **changes):
        inputs = {
            "expected": self.expected, "icons": self.icons,
            "repository_root": self.repository,
        }
        inputs.update(changes)
        return PACKAGE.validate_replay(self.archive() if raw is None else raw, **inputs)

    def rejected(self, raw=None, *, category=None, **changes):
        with self.assertRaises(PACKAGE.PackageRejected) as failure:
            self.replay(raw, **changes)
        if category:
            self.assertEqual(failure.exception.category, category)

    def test_complete_documented_shape_is_offline_evidence_not_upload_authority(self):
        self.assertEqual(self.replay(), (
            "package schema: synthetic-profile-only",
            "package contents: success",
            "package identity: success",
            "package icons: success",
            "package publication: disabled-policy",
        ))

    def native_inputs(self):
        substitutions = {**self.expected, **{
            key: str(uuid.uuid4()) for key in
            ("environment_id", "engine_id", "agent_id", "creator_id", "owner_id")
        }}
        inputs = []
        for name in ("native-manifest.json", "native-metadata.json"):
            source = (ROOT / ".github/fixtures/m365-package" / name).read_text()
            for key, value in substitutions.items():
                source = source.replace("<" + key.replace("_", "-") + ">", value)
            inputs.append(json.loads(source))
        return (*inputs, {name: png(size, native=True, row_filter=4)
                          for name, size in (("color.png", 192), ("outline.png", 32))})

    def native_replay(self, manifest, metadata, icons, *, raw=None, **changes):
        members = {"manifest.json": json.dumps(manifest).encode(),
                   "packageMetadata.json": json.dumps(metadata).encode(), **icons}
        arguments = {
            "expected_bot_id": self.expected["bot_id"], "icons": icons,
            "schema_check": lambda _: None,
        }
        arguments.update(changes)
        return PACKAGE.validate_native_replay(
            self.archive(members=members, native=True, method=zipfile.ZIP_DEFLATED)
            if raw is None else raw, **arguments,
        )

    def test_native_shape_reports_identity_mismatch_without_skipping_other_stages(self):
        manifest, metadata, icons = self.native_inputs()
        checked = []
        self.assertEqual(self.native_replay(
            manifest, metadata, icons, schema_check=lambda value: checked.append(value),
        ), (
            "package schema: success", "package contents: success",
            "package identity: mismatch", "package icons: success",
            "package publication: disabled-policy",
        ))
        self.assertEqual(checked, [manifest])
        for field in ("name", "description"):
            manifest[field] = copy.deepcopy(self.manifest[field])
        manifest["developer"].update(self.manifest["developer"])
        self.assertEqual(self.native_replay(manifest, metadata, icons)[2], "package identity: success")
        self.assertEqual(self.native_replay(
            manifest, metadata, icons, expected_bot_id=str(uuid.uuid4()),
        )[2], "package identity: mismatch")

    def test_native_schema_and_configuration_failures_are_fixed_categories(self):
        def schema_failure(_):
            raise ValueError("PRIVATE-SENTINEL")

        inputs = self.native_inputs()
        for changes, category in (
            ({"schema_check": schema_failure}, "schema"),
            ({"schema_check": None}, "configuration"),
            ({"expected_bot_id": "PRIVATE-SENTINEL"}, "configuration"),
        ):
            with self.subTest(category=category), self.assertRaises(PACKAGE.PackageRejected) as failure:
                self.native_replay(*inputs, **changes)
            self.assertEqual(failure.exception.category, category)
            self.assertNotIn("PRIVATE-SENTINEL", str(failure.exception))

    def test_native_contents_are_closed_even_when_schema_callback_accepts(self):
        original, original_metadata, icons = self.native_inputs()
        mutations = (
            ((), "futureMetadata", "PRIVATE-SENTINEL"),
            (("developer",), "futureField", "PRIVATE-SENTINEL"),
            (("bots", 0), "supportsFiles", False),
            (("bots", 0, "registrationInfo"), "schemaName", "future/PRIVATE-SENTINEL"),
            (("bots", 0, "registrationInfo"), "environment", "PRIVATE-SENTINEL"),
            (("bots", 0, "registrationInfo"), "environment", str(uuid.uuid4())),
            (("copilotAgents", "customEngineAgents", 0), "id", "PRIVATE-SENTINEL"),
            (("name",), "short", "\0"),
            (("name",), "short", '\U0000d800'),
            (("developer",), "mpnId", "PRIVATE-SENTINEL"),
            (("bots", 0), "scopes", ["personal", "futureScope"]),
            ((), "validDomains", ["future.example.invalid"]),
            ((), "manifestVersion", "99.0"),
            ((), "id", self.expected["app_id"].replace("-", "").upper()),
        )
        for location, key, value in mutations:
            manifest = copy.deepcopy(original)
            target = manifest
            for component in location:
                target = target[component]
            target[key] = value
            with self.subTest(location=location, key=key), \
                    self.assertRaises(PACKAGE.PackageRejected) as failure:
                self.native_replay(manifest, original_metadata, icons)
            self.assertEqual(failure.exception.category, "contents")
        for location, key, value in (
            ((), "futureMetadata", "PRIVATE-SENTINEL"),
            (("builderInfo",), "createdOn", "2026-02-31T00:00:00Z"),
            (("builderInfo",), "creatorId", "PRIVATE-SENTINEL"),
            (("builderInfo",), "owners", []),
            (("builderInfo",), "environmentId", "PRIVATE-SENTINEL"),
            ((), "sensitivityLabels", ["PRIVATE-SENTINEL"]),
        ):
            metadata = copy.deepcopy(original_metadata)
            target = metadata
            for component in location:
                target = target[component]
            target[key] = value
            with self.subTest(location=location, key=key), \
                    self.assertRaises(PACKAGE.PackageRejected) as failure:
                self.native_replay(original, metadata, icons)
            self.assertEqual(failure.exception.category, "contents")

    def test_native_zip_and_icon_representations_remain_closed(self):
        manifest, metadata, icons = self.native_inputs()
        members = {"manifest.json": json.dumps(manifest).encode(),
                   "packageMetadata.json": json.dumps(metadata).encode(), **icons}
        raw = bytearray(self.archive(members=members, native=True, method=zipfile.ZIP_DEFLATED))
        first_central = struct.unpack_from("<I", raw, len(raw) - 6)[0]
        for offset, value in ((first_central + 14, 0), (first_central + 38, 1)):
            changed = bytearray(raw)
            struct.pack_into("<H", changed, offset, value)
            with self.subTest(offset=offset), self.assertRaises(PACKAGE.PackageRejected):
                self.native_replay(manifest, metadata, icons, raw=bytes(changed))
        second_local = raw.index(b"PK\x03\x04", 4)
        second_central = raw.index(b"PK\x01\x02", first_central + 4)
        changed = bytearray(raw)
        for offset in (second_local + 10, second_central + 12):
            struct.pack_into("<H", changed, offset, 1)
        with self.assertRaises(PACKAGE.PackageRejected):
            self.native_replay(manifest, metadata, icons, raw=bytes(changed))
        changed_members = {**members, "outline.png": png(32, native=True, row_filter=0)}
        with self.assertRaises(PACKAGE.PackageRejected) as failure:
            self.native_replay(manifest, metadata, icons, raw=self.archive(
                members=changed_members, native=True, method=zipfile.ZIP_DEFLATED,
            ))
        self.assertEqual(failure.exception.category, "icons")
        for size in (32, 192):
            for native, row_filter in ((True, 5), (False, 0)):
                altered = dict(icons)
                altered["color.png" if size == 192 else "outline.png"] = png(
                    size, native=native, row_filter=row_filter,
                )
                with self.subTest(size=size, native=native, row_filter=row_filter), \
                        self.assertRaises(PACKAGE.PackageRejected):
                    self.native_replay(manifest, metadata, altered)

    def test_wrong_public_name_or_description_is_rejected(self):
        for field in ("name", "description"):
            for key in ("short", "full"):
                manifest = copy.deepcopy(self.manifest)
                manifest[field][key] = "PRIVATE-SENTINEL"
                with self.subTest(field=field, key=key), \
                        self.assertRaises(PACKAGE.PackageRejected):
                    self.replay(self.archive(manifest))

    def test_missing_icon_is_rejected(self):
        members = {"manifest.json": json.dumps(self.manifest).encode(), **self.icons}
        del members["outline.png"]
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(self.archive(members=members))

    def test_documented_shape_accepts_declared_compression_and_json_whitespace(self):
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            manifest = json.dumps(self.manifest, ensure_ascii=True, indent=2).replace("\n", "\r\n")
            members = {"manifest.json": manifest.encode(), **self.icons}
            with self.subTest(method=method):
                self.assertEqual(self.replay(self.archive(members=members, method=method))[-1],
                                 "package publication: disabled-policy")

    def test_independent_release_and_bot_app_identities_must_match(self):
        for key in ("app_id", "bot_id", "version"):
            expected = dict(self.expected)
            expected[key] = "2.0.0" if key == "version" else str(uuid.uuid4())
            with self.subTest(key=key), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(expected=expected)

    def test_every_public_identity_and_url_surface_is_closed(self):
        for key in ("name", "websiteUrl", "privacyUrl", "termsOfUseUrl"):
            manifest = copy.deepcopy(self.manifest)
            manifest["developer"][key] += "?PRIVATE-SENTINEL"
            with self.subTest(key=key), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(repository_root="https://example.invalid/unreviewed")

    def test_unknown_nested_and_future_schema_fields_are_not_ignored(self):
        for location in ((), ("developer",), ("name",), ("bots", 0)):
            manifest = copy.deepcopy(self.manifest)
            target = manifest
            for key in location:
                target = target[key]
            target["futureMetadata"] = "PRIVATE-SENTINEL"
            with self.subTest(location=location), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))
        for key, value in (
            ("$schema", "https://example.invalid/PRIVATE-SENTINEL"),
            ("manifestVersion", "99.0"),
            ("validDomains", ["PRIVATE-SENTINEL"]),
            ("permissions", ["futurePermission"]),
            ("localizationInfo", {"defaultLanguageTag": "en-us"}),
            ("copilotAgents", {"declarativeAgents": [{"file": "agent.json"}]}),
            ("webApplicationInfo", {"id": self.expected["app_id"], "resource": "PRIVATE-SENTINEL"}),
        ):
            manifest = copy.deepcopy(self.manifest)
            manifest[key] = value
            with self.subTest(key=key), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))

    def test_exact_scalar_types_and_capability_cardinality_are_enforced(self):
        for value in (0, 0.0, None, "false", [], {}):
            manifest = copy.deepcopy(self.manifest)
            manifest["bots"][0]["supportsFiles"] = value
            with self.subTest(value=value), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))
        for scopes in ([], ["personal", "personal"], ["personal", "team"], ["copilot"]):
            manifest = copy.deepcopy(self.manifest)
            manifest["bots"][0]["scopes"] = scopes
            with self.subTest(scopes=scopes), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))

    def test_encoded_identity_is_never_repaired_into_an_approved_name(self):
        for text in (
            " Agentic Mesh", "Agentic Mesh ", "agentic mesh", 'Agentic\xa0Mesh',
            "Agentic%20Mesh", "Agentic&#32;Mesh", "Agentic&amp;#32;Mesh",
            "Agentic\\u0020Mesh", 'Agentic Mesh\U00002028PRIVATE-SENTINEL',
        ):
            manifest = copy.deepcopy(self.manifest)
            manifest["name"]["short"] = text
            with self.subTest(text=text), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(manifest))

    def test_json_duplicate_keys_invalid_encoding_constants_and_depth_fail_closed(self):
        original = json.dumps(self.manifest).encode()
        for raw in (
            b'{"name": {}, "name": {}}', b'{"future": NaN}', b'{"future": Infinity}',
            b'{"future": 1e999}', b"\xef\xbb\xbf" + original,
            original.replace(b"Agentic Mesh", b"Agentic \xffMesh"),
            b"[" * 2000 + b"0" + b"]" * 2000,
            original + b" PRIVATE-SENTINEL",
        ):
            with self.subTest(raw=raw[:12]), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(members={"manifest.json": raw, **self.icons}))

    def test_otherwise_valid_duplicate_keys_cannot_hide_an_earlier_private_name(self):
        complete = json.dumps(self.manifest).encode()
        for key in (b"name", b"na\\u006de"):
            raw = b'{"' + key + b'":{"short":"PRIVATE-SENTINEL"},' + complete[1:]
            with self.subTest(key=key), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(members={"manifest.json": raw, **self.icons}))

    def test_configuration_rejects_extra_fields_invalid_types_and_noncanonical_values(self):
        self.rejected(expected={**self.expected, "future": "PRIVATE-SENTINEL"},
                      category="configuration")
        for value in (42, "not-an-identity", "A" + self.expected["app_id"][1:],
                      "-".join(("0" * 8, "0" * 4, "0" * 4, "0" * 4, "0" * 12))):
            manifest = copy.deepcopy(self.manifest)
            manifest["id"] = value
            with self.subTest(value=value):
                self.rejected(self.archive(manifest),
                              expected={**self.expected, "app_id": value},
                              category="configuration")
        manifest = copy.deepcopy(self.manifest)
        manifest["version"] = "01.0.0"
        self.rejected(self.archive(manifest), expected={**self.expected, "version": "01.0.0"},
                      category="configuration")
        root = self.repository + "/"
        manifest = copy.deepcopy(self.manifest)
        for key in ("websiteUrl", "privacyUrl", "termsOfUseUrl"):
            manifest["developer"][key] = manifest["developer"][key].replace(self.repository, root)
        self.rejected(self.archive(manifest), repository_root=root, category="configuration")
        self.rejected(icons={**self.icons, "future.png": b"PRIVATE-SENTINEL"},
                      category="configuration")
        self.rejected(bytearray(self.archive()), category="contents")

    def test_malformed_json_is_classified_as_schema_not_identity(self):
        for raw in (b"[]", b'{"value":NaN}', b'{"value":Infinity}'):
            with self.subTest(raw=raw):
                self.rejected(self.archive(members={"manifest.json": raw, **self.icons}),
                              category="schema")

    def test_extra_missing_aliased_and_future_members_are_rejected(self):
        base = {"manifest.json": json.dumps(self.manifest).encode(), **self.icons}
        for name in (
            "../color.png", "/color.png", "Color.png", "color.png/", "color.png\0extra",
            'color.pn\U00000261', "future-agent.json", "runtime-settings.json",
        ):
            members = dict(base)
            members[name] = b"PRIVATE-SENTINEL"
            with self.subTest(name=name), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(members=members))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            stream = io.BytesIO(self.archive())
            with zipfile.ZipFile(stream, "a") as archive:
                archive.writestr("color.png", self.icons["color.png"])
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(stream.getvalue())

    def test_zip_representation_aliases_metadata_and_oversized_headers_are_rejected(self):
        raw = self.archive()
        central = struct.unpack_from("<I", raw, len(raw) - 6)[0]
        variants = [b"PRIVATE-SENTINEL" + raw, raw + b"PRIVATE-SENTINEL", raw[:-1]]
        for offset, fmt, value in (
            (central + 8, "<H", 1),
            (central + 10, "<H", zipfile.ZIP_BZIP2),
            (central + 24, "<I", PACKAGE.MAX_MANIFEST + 1),
            (central + 38, "<I", 0o120777 << 16),
            (central + 12, "<H", 1),
            (18, "<I", 1),
        ):
            altered = bytearray(raw)
            struct.pack_into(fmt, altered, offset, value)
            variants.append(bytes(altered))
        for index, variant in enumerate(variants):
            with self.subTest(index=index), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(variant)
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(b"x" * (PACKAGE.MAX_PACKAGE + 1))

    def test_archive_guards_each_have_an_otherwise_valid_counterexample(self):
        original = self.archive()
        central = struct.unpack_from("<I", original, len(original) - 6)[0]
        for label, offset, fmt, value in (
            ("end-signature", len(original) - 22, "<4s", b"FUTR"),
            ("central-size", len(original) - 10, "<I", 1),
            ("content-crc", 14, "<I", 0),
        ):
            altered = bytearray(original)
            struct.pack_into(fmt, altered, offset, value)
            if label == "content-crc":
                struct.pack_into("<I", altered, central + 16, 0)
            with self.subTest(label=label):
                self.rejected(bytes(altered), category="contents")
        padded = bytearray(original[:central] + b"PRIVATE-SENTINEL" + original[central:])
        struct.pack_into("<I", padded, len(padded) - 6, central + len(b"PRIVATE-SENTINEL"))
        self.rejected(bytes(padded), category="contents")
        raw = json.dumps(self.manifest).encode()
        expanded = raw + b" " * (PACKAGE.MAX_MANIFEST + 1 - len(raw))
        self.rejected(self.archive(members={"manifest.json": expanded, **self.icons}),
                      category="contents")
        short = original[:20] + struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 3, 3, 20, 0, 0)
        self.rejected(short, category="contents")
        unknown = bytearray(original)
        color_header = central + 46 + len("manifest.json")
        color_local = struct.unpack_from("<I", original, color_header + 42)[0]
        unknown[color_local + 30:color_local + 39] = b"alien.png"
        unknown[color_header + 46:color_header + 55] = b"alien.png"
        self.rejected(bytes(unknown), category="contents")
        deflated = self.archive(method=zipfile.ZIP_DEFLATED)
        name_length = struct.unpack_from("<H", deflated, 26)[0]
        corrupted = bytearray(deflated)
        corrupted[30 + name_length:32 + name_length] = b"\xff\xff"
        self.rejected(bytes(corrupted), category="contents")

    def test_unrecognized_bytes_inside_a_deflated_member_are_rejected(self):
        raw = self.archive(method=zipfile.ZIP_DEFLATED)
        central = struct.unpack_from("<I", raw, len(raw) - 6)[0]
        compressed = struct.unpack_from("<I", raw, 18)[0]
        name_length = struct.unpack_from("<H", raw, 26)[0]
        end = 30 + name_length + compressed
        sentinel = b"PRIVATE-SENTINEL"
        altered = bytearray(raw[:end] + sentinel + raw[end:])
        struct.pack_into("<I", altered, 18, compressed + len(sentinel))
        cursor = central + len(sentinel)
        for index in range(3):
            if index == 0:
                struct.pack_into("<I", altered, cursor + 20, compressed + len(sentinel))
            else:
                previous = struct.unpack_from("<I", altered, cursor + 42)[0]
                struct.pack_into("<I", altered, cursor + 42, previous + len(sentinel))
            cursor += 46 + struct.unpack_from("<H", altered, cursor + 28)[0]
        struct.pack_into("<I", altered, len(altered) - 6, central + len(sentinel))
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(bytes(altered))

    def test_wrong_icon_bytes_dimensions_and_unreviewed_metadata_fail(self):
        for replacement in (png(32), self.icons["color.png"] + b"PRIVATE-SENTINEL", b"not-png"):
            icons = dict(self.icons, **{"color.png": replacement})
            members = {"manifest.json": json.dumps(self.manifest).encode(), **icons}
            with self.subTest(size=len(replacement)), self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(members=members))
            with self.assertRaises(PACKAGE.PackageRejected):
                self.replay(self.archive(members=members), icons=icons)
        raw = bytearray(self.icons["color.png"])
        raw[-1] ^= 1
        icons = dict(self.icons, **{"color.png": bytes(raw)})
        with self.assertRaises(PACKAGE.PackageRejected):
            self.replay(icons=icons)

    def test_icon_guards_reject_matching_but_invalid_review_inputs(self):
        crc = bytearray(self.icons["color.png"])
        crc[-1] ^= 1
        header = bytearray(self.icons["color.png"])
        header[12:16] = b"fuTu"
        for label, replacement in (
            ("signature", png(192, signature=b"PRIVATE!")),
            ("truncated-chunk", b"\x89PNG\r\n\x1a\n"),
            ("unknown-chunk", bytes(header)),
            ("crc", bytes(crc)),
            ("invalid-deflate", png(192, compressed=b"not-deflate")),
            ("pixel-count", png(192, compressed=zlib.compress(b""))),
        ):
            icons = {**self.icons, "color.png": replacement}
            members = {"manifest.json": json.dumps(self.manifest).encode(), **icons}
            with self.subTest(label=label):
                self.rejected(self.archive(members=members), icons=icons, category="icons")

    def envelope(self):
        return {
            "package": base64.b64encode(self.archive()).decode(),
            "icons": {name: base64.b64encode(value).decode() for name, value in self.icons.items()},
            "expected": self.expected, "repository_root": self.repository,
        }

    def invoke_cli(self, raw, *arguments):
        return subprocess.run(
            [sys.executable, str(SOURCE), *arguments], input=raw,
            capture_output=True, timeout=10,
            env=dict(os.environ, PRIVATE_SENTINEL="PRIVATE-SENTINEL"),
        )

    def test_cli_guards_preserve_fixed_configuration_failures(self):
        valid = json.dumps(self.envelope()).encode()
        wrong_type = {**self.envelope(), "package": 42}
        wrong_encoding = {**self.envelope(), "package": "%PRIVATE-SENTINEL"}
        for label, raw, arguments in (
            ("argument", valid, ("PRIVATE-SENTINEL",)),
            ("bounded-input", valid + b" " * (4 * PACKAGE.MAX_PACKAGE), ()),
            ("type", json.dumps(wrong_type).encode(), ()),
            ("encoding", json.dumps(wrong_encoding).encode(), ()),
        ):
            result = self.invoke_cli(raw, *arguments)
            with self.subTest(label=label):
                self.assertEqual((result.returncode, result.stdout, result.stderr), (
                    1, b"package validation: failure (configuration)\n", b"",
                ))

    def test_private_cli_emits_only_stage_labels_and_never_a_publication_success(self):
        for raw, code, output in (
            (json.dumps(self.envelope()).encode(), 3, (
                "package schema: synthetic-profile-only\n"
                "package contents: success\n"
                "package identity: success\n"
                "package icons: success\n"
                "package publication: disabled-policy\n"
            )),
            (b'{"PRIVATE-SENTINEL": "unknown"}', 1,
             "package validation: failure (configuration)\n"),
            (b"PRIVATE-SENTINEL\xff", 1, "package validation: failure (schema)\n"),
        ):
            result = self.invoke_cli(raw)
            with self.subTest(code=code):
                self.assertEqual(result.returncode, code)
                self.assertEqual(result.stdout.decode(), output)
                self.assertEqual(result.stderr, b"")
                self.assertNotIn(b"PRIVATE-SENTINEL", result.stdout)
                self.assertNotIn(self.expected["bot_id"].encode(), result.stdout)


if __name__ == "__main__":
    from public_output import suite
    suite(receipt=True)
