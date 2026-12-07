#!/usr/bin/env python3.12
"""Exercise every artifact publisher with synthetic adversarial identities."""

from contextlib import chdir, redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ("smoke-checks", "deploy-failures", "pre-destroy")


def address_fixtures():
    text = (ROOT / ".github/fixtures/ci-diagnostic-addresses.json").read_text()
    for marker, value in {
        "<fullwidth-colon>": chr(0xFF1A),
        "<fixture-backslash>": chr(92),
        "<percent-ca>": "%" + "ca",
        "<fixture-c>": "c",
        "<double-colon-entity>": "&" + "Colon;",
    }.items():
        text = text.replace(marker, json.dumps(value)[1:-1])
    return json.loads(text)


def fixtures():
    identifier = str(uuid4())
    suffix = uuid4().hex[:12]
    account = f"ai-ci-123-run-{suffix}"
    registry = f"crfrontdoor{suffix}"
    legacy = f"ai-ci-123-run-1-{suffix}"
    app = "ca-ci-123-run-a2a-agent"
    fqdn = f"{app}.{suffix}.azurecontainerapps.io"
    host = f"{account}.services.ai.azure.com"
    email = "@".join(("fixture-local-part", "example.invalid"))
    arm = (f"/subscriptions/{identifier}/resourceGroups/rg-ci-123-run/"
           f"providers/Microsoft.CognitiveServices/accounts/{account}")
    base = [
        account, registry, r"\u002F" + identifier, "%2F" + identifier, "_" + identifier,
        arm.replace("/", r"\u002F"), arm.replace("/", "%2F"), arm.replace("/", r"\/"),
        email.replace("@", "%40"), email.replace("@", r"\u0040"),
        fqdn, host, fqdn.replace(".", "%2E"), legacy.replace("-", r"\u002D"),
        f"https://{host}/models", "_" + identifier.replace("-", ""), arm.upper(),
        "@".join(("fïxture-unicode-local", "example.invalid")), account.upper(), "service.private.invalid",
        "@".join((f"leak-local-{identifier}", "example.invalid")),
        "192.0.2.10", "2001:db8::1", "::ffff:192.0.2.10", "fe80::1234%eth0",
        "source192.0.2.10 and peer 2001:db8::1.",
    ]
    addresses = address_fixtures()
    base.extend(context.replace("<address>", address["value"])
                for address in addresses["addresses"] for context in addresses["contexts"])
    base.extend(case["value"] for case in addresses["normalization_cases"])

    def unicode_escape(text):
        return "".join(f"\\u{ord(character):04x}" for character in text)

    transforms = (
        ("literal", lambda text: text),
        ("percent", lambda text: "".join(f"%{byte:02X}" for byte in text.encode())),
        ("double-percent", lambda text: quote(quote(text, safe=""), safe="")),
        ("unicode", unicode_escape),
        ("mixed", lambda text: quote(unicode_escape(quote(text, safe="")), safe="")),
        ("json", lambda text: json.dumps(json.dumps(text))),
    )
    limits = {case["value"]: case.get("over_budget_transforms", [])
              for case in addresses["normalization_cases"]}
    samples, rejected = [], []
    for label, transform in transforms:
        for sample in base:
            target = rejected if label in limits.get(sample, []) else samples
            target.append(transform(sample))
    html_separator = "&" + "amp;" * 3 + "colon;"
    over_budget = {
        "<over-budget-html>": html_separator.join(("2001", "db8", "", "C0DE", "BABE")),
        "<over-budget-percent>": "%" + "25" * 4 + "41",
        "<over-budget-json>": "\\u005c" + "u005c" * 3 + "u003a",
        "<over-budget-mixed>": "%26" + "amp%3b" * 3 + "colon%3b",
    }
    rejected.extend(over_budget[case["value"]] for case in addresses["over_budget_cases"])
    forbidden = [identifier, identifier.replace("-", ""), suffix, account, registry, legacy,
                 fqdn, host, email, "fixture-local-part", "fïxture-unicode-local",
                 "leak-local-", "/subscriptions/", "service.private.invalid"]
    forbidden.extend(["192.0.2.10", "2001:db8::1", "::ffff:192.0.2.10", "fe80::1234"])
    forbidden.extend(private for address in addresses["addresses"] for private in address["private"])
    forbidden.extend(["liC0DE", "vice"])
    return samples, forbidden, [account, registry, legacy, app], rejected


def source_cases():
    return {
        "system": ("pre-destroy", {"TimeStamp": "2026-01-01T00:00:00Z", "Msg": "SAFE_KEEP_429_TPM"}),
        "console": ("pre-destroy", {"TimeStamp": "2026-01-01T00:00:00Z", "Log": "SAFE_KEEP_429_TPM"}),
        "deployment": ("deploy-failures", {"message": "SAFE_KEEP_429_TPM"}),
        "metric": ("pre-destroy", {
            "metric": "AzureOpenAIRequests.HTTP429", "aggregation": "Total",
            "time_bucket": "2026-01-01T00:00:00Z", "value": 2,
        }),
    }


def check_address_runs(publisher, names):
    cases = (
        ("leading-compressed", "client:::C0DE:BABE", "client[redacted IP address]"),
        ("leading-compressed-mapped", "client:::FFFF:CB00:714A", "client[redacted IP address]"),
        ("leading-compressed-zone", "client:::C0DE:BABE%en9", "client[redacted IP address]"),
        ("hex-prefix-and-suffix", "dead:::C0DE:BABE:fade", "[redacted IP address]"),
        ("bracketed-zone-and-port", "[::C0DE:BABE%en9]:443", "[redacted IP address]"),
        ("unrecognized-colon-run", ":::BADC0DE", "[redacted IP address]"),
        ("unrecognized-dotted-run", "999.888.777.666", "[redacted IP address]"),
        ("dotted-hex-prefix-and-suffix", "c192.0.2.37beef", "[redacted IP address]"),
        ("clock-hms", "14:35:23", "14:35:23"),
        ("clock-hms-fraction", "14:35:23.6763393", "14:35:23.6763393"),
        ("invalid-clock-hour", "25:35:23", "[redacted IP address]"),
        ("unsupported-clock-precision", "14:35:23.12345678", "[redacted IP address]"),
        ("clock-with-prefix", "dead:14:35:23", "[redacted IP address]"),
        ("clock-with-suffix", "14:35:23:fade", "[redacted IP address]"),
        ("bracketed-clock", "[14:35:23]", "[redacted IP address]"),
        ("http-status", "HTTP 429 AzureOpenAIRequests.HTTP429", "HTTP 429 AzureOpenAIRequests.HTTP429"),
    )
    cases += tuple((f"clock-hms-fraction-{precision}", "14:35:23." + "1234567"[:precision],
                    "14:35:23." + "1234567"[:precision]) for precision in range(1, 8))
    for label, message, expected in cases:
        assert publisher.redact_artifact(message, names, "smoke-checks") == expected, label
        for source, (artifact, value) in source_cases().items():
            if source == "metric":
                continue
            value = {**value, "Msg" if source == "system" else
                     "Log" if source == "console" else "message": message}
            if source in {"system", "console"}:
                value["TimeStamp"] = "2026-01-02T14:35:23.676339+00:00"
            payload = json.dumps({"source": source, "record": value})
            result = json.loads(publisher.redact_artifact(payload, names, artifact))["record"]
            expected_record = {key: expected if key in {"Msg", "Log", "message"} else item
                               for key, item in value.items()}
            assert result == expected_record, (source, label, result)
    metric = {
        "metric": "AzureOpenAIRequests.HTTP429", "aggregation": "Total",
        "time_bucket": "2026-01-02T14:35:23.676339+00:00", "value": 1621,
    }
    payload = json.dumps({"source": "metric", "record": metric})
    assert json.loads(publisher.redact_artifact(payload, names))["record"] == metric
    print("PASS: whole runs are removed across all string sources; named clock forms, status labels and metrics survive.")


def check_normalization_boundary(publisher, names):
    fixture = address_fixtures()
    cases = [(case["name"], case["value"], "[redacted IP address]")
             for case in fixture["normalization_cases"]]
    cases.extend((
        ("ascii-placeholder-and-tab", 'caf\U000000e9 keep\x09ok\\nnext\x7f',
         '[redacted IP address] keep\x09ok[redacted IP address]'),
        ("literal-escape", r"SAFE_KEEP \q and 100% done", r"SAFE_KEEP \q and 100% done"),
        ("quoted-endpoint", 'https://service.private.invalid/"SAFE_KEEP"', '[redacted endpoint]"SAFE_KEEP"'),
        ("ordinary-ampersands-percent", "ready & waiting; progress=75%; mode=fast&state=ready",
         "ready & waiting; progress=75%; mode=fast&state=ready"),
        ("readable-query", "page=1&mode=fast&state=ready&limit=20%", "page=1&mode=fast&state=ready&limit=20%"),
        ("readable-entity-query", "page=1&amp;mode=fast&amp;state=75&percnt;",
         "page=1&mode=fast&state=75%"),
        ("entity-endpoint", "https&colon;&sol;&sol;service&period;private&period;invalid",
         "[redacted endpoint]"),
        ("entity-email", "fixture-local-part&#64;example&period;invalid", "[redacted address]"),
    ))
    for label, message, expected in cases:
        assert publisher.redact_artifact(message, names, "smoke-checks") == expected, label
        for source, key in (("system", "Msg"), ("console", "Log"),
                            ("deployment", "message"), ("capture", "message")):
            record = {key: message}
            if source in {"system", "console"}:
                record["TimeStamp"] = "2026-01-02T14:35:23.123456+00:00"
            artifact = "deploy-failures" if source == "deployment" else "pre-destroy"
            payload = json.dumps({"source": source, "record": record}, ensure_ascii=False)
            result = publisher.redact_artifact(payload, names, artifact)
            published = json.loads(result)["record"]
            assert published[key] == expected, (source, label, published)
            assert all(character == '\x09' or 32 <= ord(character) <= 126
                       for character in published[key]), (source, label)
    stream = subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci-redact.py")],
        input='::C0DE\x5cuff1aBABE\nfe80::1%61device\nHTTP 429 14:35:23.1234567\n',
        capture_output=True, text=True, check=True, timeout=20,
    )
    assert stream.stdout == "[redacted IP address]\n[redacted IP address]\nHTTP 429 14:35:23.1234567\n"
    assert not stream.stderr
    print("PASS: decoded Unicode/lookalikes and encoded zones leave no suffix in any retained string source.")


def check_decoding_budget(publisher, names, rejected):
    spec = importlib.util.spec_from_file_location("ci_diagnostics", ROOT / "scripts/ci-diagnostics.py")
    capture_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(capture_module)
    for message in rejected:
        payloads = [("smoke-checks", message)]
        for source, key in (("system", "Msg"), ("console", "Log"),
                            ("deployment", "message"), ("capture", "message")):
            record = {key: message}
            if source in {"system", "console"}:
                record["TimeStamp"] = "2026-01-02T14:35:23+00:00"
                capture = capture_module.Capture("synthetic")
                with redirect_stdout(io.StringIO()):
                    capture.logs(source, json.dumps(record))
                assert capture.failures, "Over-budget logs must fail capture."
            artifact = "deploy-failures" if source == "deployment" else "pre-destroy"
            payloads.append((artifact, json.dumps({"source": source, "record": record})))
        for artifact, payload in payloads:
            try:
                publisher.redact_artifact(payload, names, artifact)
            except ValueError:
                pass
            else:
                raise AssertionError("Over-budget decoding must fail rather than retain encoded text.")
    print(f"PASS: {len(rejected)} over-budget vectors fail capture/publication; no previous vectors were dropped.")


def check_source_shapes(publisher, cli, names):
    for source, (artifact, value) in source_cases().items():
        envelope = {"source": source, "record": value}
        invalid = ["not JSON", json.dumps(envelope) + " " * 8193,
                   json.dumps({**envelope, "source": "unknown"}),
                   json.dumps({**envelope, "unknown": "192.0.2.10"}),
                   json.dumps({**envelope, "record": {**value, "unknown": {"ip": "192.0.2.10"}}})]
        for field in value:
            nested = deepcopy(envelope)
            nested["record"][field] = {"nested": "2001:db8::1"}
            invalid.append(json.dumps(nested))
        invalid.append(json.dumps(envelope)[:-1])
        invalid.append('{"source":"' + source + '","record":{},"record":{}}')
        for payload in invalid:
            Path(f"ci-private/{artifact}.log").write_text(json.dumps(envelope) + "\n" + payload)
            with patch.object(publisher.subprocess, "run", cli), redirect_stdout(io.StringIO()):
                assert publisher.main(["--artifact", artifact]) == 1, source
            assert Path(f"ci-diagnostics/{artifact}.log").read_text() == publisher.REDACTION_SKIPPED
        if source == "metric":
            for identity in ("192.0.2.10", "2001:db8::1", "/subscriptions/private",
                             str(uuid4()), "https://service.private.invalid",
                             "@".join(("fixture", "example.invalid"))):
                poisoned = deepcopy(envelope)
                poisoned["record"]["value"] = identity
                try:
                    publisher.redact_artifact(json.dumps(poisoned), names, artifact)
                except ValueError:
                    pass
                else:
                    raise AssertionError("Identity-bearing metric must fail publication.")
        print(f"PASS: {source} rejects unknown, nested, non-JSON, duplicate and oversized records.")


def main():
    spec = importlib.util.spec_from_file_location("ci_artifacts", ROOT / "scripts/ci-artifacts.py")
    publisher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publisher)
    samples, forbidden, names, rejected = fixtures()
    check_normalization_boundary(publisher, names)
    check_address_runs(publisher, names)
    check_decoding_budget(publisher, names, rejected)
    system = json.dumps({
        "source": "system", "record": {
            "TimeStamp": "2026-01-01T00:00:00Z", "Msg": "Probe from 192.0.2.10 and 2001:db8::1",
            "ContainerAppName": "unlisted-app", "ReplicaName": "unlisted-replica",
            "RevisionName": "unlisted-revision",
        },
    })
    redacted = publisher.redact_artifact(system, names)
    for private in ("192.0.2.10", "2001:db8::1", "unlisted-app", "unlisted-replica", "unlisted-revision"):
        assert private not in redacted, "Identity-bearing event content survived publication."
    scratch = ROOT / "ci-redaction-check.local"
    scratch.mkdir()
    try:
        with chdir(scratch), patch.dict(os.environ, {
            "GITHUB_RUN_ID": "123", "AZURE_ENV_NAME": "ci-123-run",
            "AZURE_SUBSCRIPTION_ID": "synthetic",
        }):
            Path("ci-private").mkdir()
            payload = "SAFE_KEEP_429_TPM\n" + "\n".join(samples) + "\n"
            system_logs = [json.dumps({"source": "system", "record": {
                "ContainerAppName": names[-1],
                "Count": 1,
                "EventSource": "ContainerAppController",
                "Msg": "HTTP 429 " + sample,
                "Reason": "ProbeFailed",
                "ReplicaName": names[-1] + "--private-revision-private-replica",
                "RevisionName": names[-1] + "--private-revision",
                "TimeStamp": "2026-01-01T00:00:00Z",
                "Type": "Warning",
            }}) for sample in samples]
            valid_sources = {}
            for artifact in ARTIFACTS:
                if artifact == "smoke-checks":
                    contents = payload
                else:
                    source = "deployment" if artifact == "deploy-failures" else "console"
                    key = "message" if source == "deployment" else "Log"
                    records = []
                    for sample in ["SAFE_KEEP_429_TPM", *samples]:
                        value = {key: sample}
                        if source == "console":
                            value["TimeStamp"] = "2026-01-01T00:00:00Z"
                        records.append(json.dumps({"source": source, "record": value}))
                    if artifact == "pre-destroy":
                        records.extend(system_logs)
                    contents = "\n".join(records) + "\n"
                Path(f"ci-private/{artifact}.log").write_text(contents)
                valid_sources[artifact] = contents
            for mode in ("success", "group failure", "resource failure", "legacy failure", "missing group",
                         "empty resources", "malformed inventory", "wrong tag"):
                calls = []

                def cli(args, **kwargs):
                    calls.append(args)
                    assert 0 < kwargs["timeout"] <= 20
                    if args[:3] == ["az", "group", "list"]:
                        if mode == "group failure":
                            return subprocess.CompletedProcess(args, 1, payload, payload)
                        groups = [
                            {"name": "rg-ci-123-run", "tags": {"azd-env-name": "ci-123-run"}},
                            {"name": "rg-ci-123-run-1", "tags": {"azd-env-name": "ci-123-run-1"}},
                            {"name": "rg-ci-1234-run", "tags": {"azd-env-name": "ci-1234-run"}},
                        ]
                        if mode == "missing group":
                            groups = []
                        if mode == "wrong tag":
                            groups = [{"name": "rg-ci-123-run", "tags": {"azd-env-name": "demo"}}]
                        return subprocess.CompletedProcess(args, 0, json.dumps(groups), "")
                    assert args[:3] == ["az", "resource", "list"], args
                    assert args[args.index("--resource-group") + 1] in ("rg-ci-123-run", "rg-ci-123-run-1")
                    group = args[args.index("--resource-group") + 1]
                    if mode == "resource failure" or (mode == "legacy failure" and group == "rg-ci-123-run-1"):
                        return subprocess.CompletedProcess(args, 1, payload, payload)
                    group_names = names[:2] + names[3:] if group == "rg-ci-123-run" else names[2:3]
                    resources = [{"name": name} for name in group_names]
                    if mode == "empty resources":
                        resources = []
                    if mode == "malformed inventory":
                        resources = [{"id": forbidden[0]}]
                    return subprocess.CompletedProcess(args, 0, json.dumps(resources), "")

                output = io.StringIO()
                argv = [argument for artifact in ARTIFACTS for argument in ("--artifact", artifact)]
                redactor_outputs = []
                original_redact = publisher.Redactor.redact

                def remember_redaction(self, value):
                    result = original_redact(self, value)
                    redactor_outputs.append(result.encode("ascii"))
                    return result

                with patch.object(publisher.subprocess, "run", cli), \
                        patch.object(publisher.Redactor, "redact", remember_redaction), redirect_stdout(output):
                    status = publisher.main(argv)
                assert status == (0 if mode == "success" else 1), mode
                if mode == "success":
                    assert len(redactor_outputs) == len(ARTIFACTS), "Each artifact is redacted once, last."
                    for artifact, expected in zip(ARTIFACTS, redactor_outputs):
                        assert Path(f"ci-diagnostics/{artifact}.log").read_bytes() == expected
                    print("PASS: published bytes equal the final redactor output for every artifact.")
                for artifact in ARTIFACTS:
                    result = Path(f"ci-diagnostics/{artifact}.log").read_text()
                    if mode == "success":
                        assert "SAFE_KEEP_429_TPM" in result
                        if artifact == "pre-destroy":
                            assert '"Reason": "ProbeFailed"' in result and "HTTP 429" in result
                            assert "private-revision" not in result and "private-replica" not in result
                        for private in forbidden:
                            assert private.casefold() not in result.casefold(), (artifact, private)
                        for sample in samples:
                            assert sample.casefold() not in result.casefold(), (artifact, sample)
                        normalized = "\n".join(
                            str(item) for _, record in publisher.SCHEMA["decode_lines"](
                                result, publisher.SCHEMA["SOURCES"][artifact])
                            for item in record.values()
                        ) if artifact != "smoke-checks" else result
                        assert not re.search(r'%[0-9a-f]{2}|\\(?:u[0-9a-f]{4}|["\\/bfnrt])',
                                             normalized, re.IGNORECASE)
                    else:
                        assert result == publisher.REDACTION_SKIPPED, (mode, artifact)
                expected = "" if mode == "success" else (
                    "::warning::Artifact redaction was skipped: complete inventory is unavailable.\n"
                )
                assert output.getvalue() == expected
                print(f"PASS: artifact redaction ({mode}); all three paths fail closed.")
            mode = "success"
            check_source_shapes(publisher, cli, names)
            for artifact, contents in valid_sources.items():
                poisoned = rejected[0] if artifact == "smoke-checks" else json.dumps({
                    "source": "deployment" if artifact == "deploy-failures" else "capture",
                    "record": {"message": rejected[0]},
                })
                Path(f"ci-private/{artifact}.log").write_text(contents + poisoned)
                with patch.object(publisher.subprocess, "run", cli), redirect_stdout(io.StringIO()):
                    assert publisher.main(["--artifact", artifact]) == 1
                assert Path(f"ci-diagnostics/{artifact}.log").read_text() == publisher.REDACTION_SKIPPED
            print("PASS: over-budget decoding leaves only the fixed fallback in every artifact.")
            for artifact, contents in valid_sources.items():
                Path(f"ci-private/{artifact}.log").write_text(contents)
            for source in (None, b"\xff"):
                raw = Path("ci-private/smoke-checks.log")
                if source is None:
                    raw.unlink()
                else:
                    raw.write_bytes(source)
                with patch.object(publisher.subprocess, "run", cli), redirect_stdout(io.StringIO()):
                    assert publisher.main(argv) == 1
                assert Path("ci-diagnostics/smoke-checks.log").read_text() == publisher.REDACTION_SKIPPED
            print("PASS: missing or invalid source output retains only the fixed message.")
    finally:
        shutil.rmtree(scratch)
    print(f"PASS: {len(samples)} adversarial fixtures across all {len(ARTIFACTS)} artifact paths.")


if __name__ == "__main__":
    from public_output import quiet_check
    quiet_check(main)
