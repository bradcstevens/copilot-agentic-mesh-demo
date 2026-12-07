"""Publish only normalized, inventory-redacted CI artifacts."""

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import time


REDACTION = runpy.run_path(str(Path(__file__).with_name("ci-redact.py")))
Redactor = REDACTION["Redactor"]
canonicalize = REDACTION["canonicalize"]
SCHEMA = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-schema.py")))
READ = runpy.run_path(str(Path(__file__).with_name("ci-diagnostic-read.py")))
ARTIFACTS = ("smoke-checks", "deploy-failures", "pre-destroy")
REDACTION_SKIPPED = (
    "Redaction was skipped: the full run resource-name inventory or source output is unavailable.\n"
)


def inventory():
    run = os.environ.get("GITHUB_RUN_ID", "")
    subscription = os.environ.get("AZURE_SUBSCRIPTION_ID")
    if not re.fullmatch(r"[0-9]+", run) or os.environ.get("AZURE_ENV_NAME") != f"ci-{run}-run" \
            or not subscription:
        return None
    deadline = time.monotonic() + 45

    def read(*args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("Inventory budget exhausted.")
        query = "[].{name:name,tags:tags}" if args[:2] == ("group", "list") else "[].{name:name}"
        result = READ["read"](
            ["az", *args, "--subscription", subscription, "--only-show-errors",
             "--output", "json", "--query", query], deadline)
        if result.returncode:
            raise ValueError("Inventory read failed.")
        return SCHEMA["resource_objects"](SCHEMA["load_response"](result.stdout), {"name": str})

    try:
        owned = re.compile(rf"ci-{run}-run(?:-[0-9]+)?")
        groups = [
            group for group in read("group", "list")
            if owned.fullmatch((group.get("tags") or {}).get("azd-env-name", ""))
            and group.get("name") == f"rg-{group['tags']['azd-env-name']}"
        ]
        if not groups:
            return None
        names = set()
        for group in groups:
            resources = read("resource", "list", "--resource-group", group["name"])
            if not resources or not all(
                isinstance(resource, dict) and isinstance(resource.get("name"), str)
                and resource["name"] for resource in resources
            ):
                return None
            names.update((group["name"], group["tags"]["azd-env-name"]))
            names.update(resource["name"] for resource in resources)
        return names
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired):
        return None


def redact_artifact(text, names, artifact="pre-destroy"):
    redactor = Redactor()
    redactor.add_names(names)
    if artifact == "smoke-checks":
        if len(text.encode("utf-8")) > SCHEMA["MAX_SOURCE_BYTES"]:
            raise ValueError("Diagnostic source exceeds its limit.")
        for line in text.splitlines():
            SCHEMA["text"](line)
        document = "\n".join(canonicalize(line) for line in text.split("\n"))
    else:
        records = SCHEMA["decode_lines"](text, SCHEMA["SOURCES"][artifact])
        output = []
        for source, value in records:
            canonical = {
                key: canonicalize(item) if isinstance(item, str) else item
                for key, item in value.items()
            }
            line = json.dumps({"source": source, "record": canonical}, ensure_ascii=True, allow_nan=False)
            if len(line.encode("ascii")) > SCHEMA["MAX_LINE_BYTES"]:
                raise ValueError("Diagnostic line exceeds its limit.")
            output.append(line)
        document = "\n".join(output) + "\n"
    result = redactor.redact(document)
    if len(result.encode("ascii")) > SCHEMA["MAX_SOURCE_BYTES"]:
        raise ValueError("Diagnostic source exceeds its limit.")
    if any(len(line.encode("ascii")) > SCHEMA["MAX_LINE_BYTES"] for line in result.split("\n")):
        raise ValueError("Diagnostic line exceeds its limit.")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", action="append", choices=ARTIFACTS, required=True)
    args = parser.parse_args(argv)
    os.umask(0o077)
    Path("ci-diagnostics").mkdir(exist_ok=True)
    for artifact in args.artifact:
        Path(f"ci-diagnostics/{artifact}.log").write_text(REDACTION_SKIPPED)
    names = inventory()
    if names is None:
        print("::warning::Artifact redaction was skipped: complete inventory is unavailable.")
        return 1
    failed = False
    for artifact in args.artifact:
        try:
            source = Path(f"ci-private/{artifact}.log")
            if source.stat().st_size > SCHEMA["MAX_SOURCE_BYTES"]:
                raise ValueError("Diagnostic source exceeds its limit.")
            text = source.read_text()
            redacted = redact_artifact(text, names, artifact)
            pending = Path(f"ci-private/{artifact}.redacted")
            pending.write_bytes(redacted.encode("ascii"))
            pending.replace(f"ci-diagnostics/{artifact}.log")
        except (OSError, UnicodeError, ValueError, RecursionError, OverflowError):
            failed = True
            print("::warning::Artifact redaction was skipped: source output could not be processed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
