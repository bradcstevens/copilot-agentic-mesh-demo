#!/usr/bin/env python3.12
"""Check tracked/staged text and generated setup against repository standards."""

import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import subprocess
import sys

from workflow_rules import workflow_findings, workflow_registry
from public_output import finding, guarded, safe_path


GENERATED_SETUP = "copilot-studio-setup.md"
GUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
PRIVATE_IDENTIFIERS = [
    (re.compile(chr(92) + f"b{GUID}" + chr(92) + "b", re.IGNORECASE), "private GUID"),
    (
        re.compile('\x5cb(?:unq|default)?[0-9a-f]{32}\x5cb', re.IGNORECASE),
        "undashed private GUID",
    ),
    (
        re.compile(
            '\x5cb(?!git@github\\.com:)[a-z0-9._%+-]+@[a-z0-9.-]+\\.[a-z]{2,}\x5cb',
            re.IGNORECASE,
        ),
        "account address",
    ),
    (
        re.compile('\x5cb[a-z0-9-]+\\.onmicrosoft\\.com\x5cb', re.IGNORECASE),
        "tenant account domain",
    ),
    (
        re.compile(
            '\x5cb[a-z0-9-]+\\.crm[0-9]*\\.(?:dynamics\\.(?:com|cn)'
            '|microsoftdynamics\\.(?:us|de)|appsplatform\\.us)\x5cb'
            '|\x5cborg[0-9a-f]{6,}\x5cb',
            re.IGNORECASE,
        ),
        "Dataverse organization",
    ),
    (
        re.compile(
            '\x5cb(?:default)?[0-9a-f]{30}\\.[0-9a-f]{2}\x5cb'
            rf"|/environments/(?:Default-)?{GUID}" + chr(92) + "b",
            re.IGNORECASE,
        ),
        "Power Platform environment identifier",
    ),
    (
        re.compile(rf"/subscriptions/{GUID}(?:/|" + chr(92) + "b)", re.IGNORECASE),
        "Azure subscription resource ID",
    ),
    (
        re.compile(
            '\x5cbMngEnvMCAP[0-9]+\x5cb'
            '|\x5cb(?-i:ME-[A-Za-z][A-Za-z0-9]*[0-9]-[A-Za-z][A-Za-z0-9.-]*-[0-9]+)\x5cb',
            re.IGNORECASE,
        ),
        "tenant or subscription label",
    ),
]
DEPLOYMENT_HOST = re.compile(
    '\x5cb[a-z0-9-]+(?:\\.[a-z0-9-]+)*\\.'
    r"(?:azurecontainerapps\.io|services\.ai\.azure\.com"
    r"|cognitiveservices\.azure\.com|azurecr\.io|openai\.azure\.com"
    '|environment\\.api\\.powerplatform\\.com)\x5cb',
    re.IGNORECASE,
)
# Public built-in Foundry User role, not an identifier from a deployment.
PUBLIC_FOUNDRY_USER_ROLE = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
PUBLIC_METRICS_PUBLISHER_ROLE = "3913510d-42f4-4e42-8a64-420c390055eb"
CODE_SUFFIXES = {".py", ".bicep", ".json", ".yaml", ".yml", ".sh"}
PACKAGE = r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?"
VERSION = (
    r"v?(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*"
    r"(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?"
    r"(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?"
)
PIN = re.compile(
    rf"(?P<name>{PACKAGE})(?:\[{PACKAGE}(?:\s*,\s*{PACKAGE})*\])?"
    rf"\s*==\s*(?P<version>{VERSION})",
    re.IGNORECASE,
)
CONSTRAINT_PIN = re.compile(
    rf"(?P<name>{PACKAGE})\s*==\s*(?P<version>{VERSION})",
    re.IGNORECASE,
)
DOCKER_INDEX = re.compile(
    '--(?:extra-)?index-url\x5cb|\x5cbPIP_INDEX_URL\x5cb|(?<!\\S)-i\\s+https?://',
    re.IGNORECASE,
)
KEY_AUTH = re.compile(
    '\x5cbAzureKey[C]redential\x5cb|\x5cbapi_key\\s*=|\x5cblistKeys\\s*\\('
    '|\x5cb(?:AZURE_)?OPENAI_API_KE[Y]\x5cb|\x5cbapi[-]key\x5cb',
    re.IGNORECASE,
)


def is_dockerfile(path: Path) -> bool:
    name = path.name.lower()
    return (
        name == "dockerfile"
        or name.startswith("dockerfile.")
        or name.endswith(".dockerfile")
    )


def normalized_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def docker_pattern(pattern: str, recursive=False) -> re.Pattern:
    """Translate Docker's slash-separated filepath globs, not shell globs."""
    expression = ""
    index = 0
    while index < len(pattern):
        character = pattern[index]
        index += 1
        if character == "*":
            if recursive and index < len(pattern) and pattern[index] == "*":
                index += 1
                if index < len(pattern) and pattern[index] == "/":
                    index += 1
                    expression += "(?:.*/)?"
                else:
                    expression += ".*"
            else:
                expression += "[^/]*"
        elif character == "?":
            expression += "[^/]"
        elif character == "[":
            end = pattern.find("]", index)
            if end == -1:
                raise ValueError("unclosed glob character class")
            contents = pattern[index:end]
            negate = contents.startswith("^")
            if negate:
                contents = contents[1:]
            expression += (
                "(?!/)[" + ("^" if negate else "")
                + contents.replace("\\", "\\\\") + "]"
            )
            index = end + 1
        elif character == "\\" and index < len(pattern):
            expression += re.escape(pattern[index])
            index += 1
        else:
            expression += re.escape(character)
    return re.compile(expression + r"\Z")


def dockerignore_rules(text: str):
    rules = []
    for line in text.removeprefix('\U0000feff').splitlines():
        if line.startswith("#"):
            continue
        pattern = line.strip()
        if not pattern:
            continue
        include = pattern.startswith("!")
        if include:
            pattern = pattern[1:].strip()
        pattern = posixpath.normpath(pattern).strip("/")
        if pattern in {"", "."}:
            continue
        rules.append((docker_pattern(pattern, recursive=True), include))
    return rules


def docker_sources(text: str):
    escape, pending, start = "\\", "", 1
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            directive = re.fullmatch(r"\s*#\s*escape\s*=\s*([\\`])\s*", line, re.I)
            if directive:
                escape = directive[1]
            continue
        if not pending:
            start = number
        pending += line
        if pending.rstrip().endswith(escape):
            pending = pending.rstrip()[:-1] + " "
            continue
        command, pending = pending, ""
        instruction = re.match(r"\s*(COPY|ADD)\s+(.+)", command, re.I)
        if not instruction:
            continue
        operation, arguments = instruction[1].upper(), instruction[2].lstrip()
        from_stage = False
        while arguments.startswith("--"):
            flag = re.match(r"--([\w-]+)(?:=(\"[^\"]*\"|'[^']*'|\S+))?\s*", arguments)
            if not flag:
                raise ValueError(f"cannot parse {operation} flags at line {start}")
            name, value = flag[1], flag[2]
            arguments = arguments[flag.end():]
            if value is None and name in {"from", "chown", "chmod", "checksum", "exclude"}:
                value_match = re.match(r"(\"[^\"]*\"|'[^']*'|\S+)\s*", arguments)
                if not value_match:
                    raise ValueError(f"cannot parse {operation} flag value at line {start}")
                arguments = arguments[value_match.end():]
            from_stage |= name == "from"
        if from_stage:
            continue
        values = json.loads(arguments) if arguments.startswith("[") else shlex.split(arguments)
        if (
            not isinstance(values, list) or len(values) < 2
            or not all(isinstance(value, str) for value in values)
        ):
            raise ValueError(f"cannot parse {operation} sources at line {start}")
        for value in values[:-1]:
            # Remote ADD and inline COPY content do not come from the build context.
            if re.match(r"(?:[a-z][a-z0-9+.-]*://|git@|<<)", value, re.I):
                continue
            yield start, operation, value


def dockerignore_findings(relative: str, texts: dict[str, str]):
    context = posixpath.dirname(relative)
    ignore = posixpath.join(context, ".dockerignore")
    if ignore not in texts:
        return
    try:
        rules = dockerignore_rules(texts[ignore])
        prefix = context + "/" if context else ""
        files = {path[len(prefix):] for path in texts if path.startswith(prefix)}
        entries = set(files)
        for path in files:
            while "/" in path:
                path = posixpath.dirname(path)
                entries.add(path)

        def included(path):
            parents = [path]
            while "/" in path:
                path = posixpath.dirname(path)
                parents.append(path)
            result = True
            for pattern, include in rules:
                if any(pattern.fullmatch(parent) for parent in parents):
                    result = include
            return result

        for number, operation, source in docker_sources(texts[relative]):
            # Docker removes leading slashes and parent traversal from local sources.
            source = posixpath.normpath("/" + source).lstrip("/") or "."
            pattern = docker_pattern(source)
            matches = {
                path for path in entries
                if source == "." or pattern.fullmatch(path)
            }
            # A directory can be excluded while a descendant is re-included.
            available = any(
                included(path) or any(
                    child.startswith(path + "/") and included(child) for child in files
                )
                for path in matches
            )
            if not available and (matches or not included(source)):
                yield number, f"{operation} source excluded by .dockerignore: {source}"
    except (ValueError, re.error) as error:
        yield 1, f"cannot check Dockerfile sources: {error}"


def forbidden_names(root: Path) -> list[tuple[int, str]]:
    result = subprocess.run(
        ["git", "config", "--local", "--get-all", "checkrepo.forbiddenNameHash"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if result.returncode == 1:
        print("Notice: local forbidden-name configuration is absent; that rule is skipped.")
        return []
    if result.returncode != 0:
        raise ValueError("cannot read local forbidden-name configuration")
    values = []
    for value in result.stdout.decode("utf-8", errors="replace").splitlines():
        match = re.fullmatch(r"([1-9][0-9]*):([0-9a-fA-F]{64})", value)
        if not match:
            raise ValueError("local forbidden-name entries must use length:sha256 format")
        values.append((int(match[1]), match[2].lower()))
    return values


def has_forbidden_name(text: str, names: list[tuple[int, str]]) -> bool:
    return any(
        hashlib.sha256(token[start:start + length].encode()).hexdigest() == digest
        for token in re.findall(r"[a-z0-9]+", text.lower())
        for length, digest in names
        for start in range(len(token) - length + 1)
    )


def constraint_pins(text: str) -> dict[str, str]:
    return {
        normalized_name(match["name"]): match["version"]
        for line in text.splitlines()
        if (match := CONSTRAINT_PIN.fullmatch(line.split("#", 1)[0].strip()))
    }


def install_findings(text: str, dockerfile: bool):
    pending = ""
    start = 1
    for number, line in enumerate(text.splitlines(), start=1):
        if dockerfile and line.lstrip().startswith("#"):
            continue
        if not pending:
            start = number
        pending += line
        if pending.endswith("\\"):
            pending = pending[:-1] + " "
            continue
        command, pending = pending, ""
        if dockerfile:
            run = re.match(r"\s*RUN\s+(.+)", command, re.IGNORECASE)
            if not run:
                continue
            command = run[1]
        if not re.search('\x5cbinstall\x5cb', command) or "requirements.txt" not in command:
            continue
        try:
            hook_run = re.match(r"\s*run:\s*(.*)", command)
            if hook_run:
                command = hook_run[1]
                if command.startswith(("'", '"')):
                    values = shlex.split(command, comments=True)
                    if len(values) == 1:
                        command = values[0]
            tokens = None
            if dockerfile and command.startswith("["):
                tokens = json.loads(command)
                if not isinstance(tokens, list) or not all(
                    isinstance(token, str) for token in tokens
                ):
                    raise ValueError("RUN arguments must be strings")
            if tokens is None:
                lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
                lexer.whitespace_split = True
                tokens = list(lexer)
        except (ValueError, TypeError):
            yield start, "cannot parse dependency install command"
            continue
        segments = [[]]
        for token in tokens:
            if token and all(character in ";&|" for character in token):
                segments.append([])
            else:
                segments[-1].append(token)
        for tokens in segments:
            for index in range(len(tokens) - 2):
                if (
                    posixpath.basename(tokens[index]) in {"sh", "bash", "dash", "ash"}
                    and re.fullmatch(r"-[a-z]*c[a-z]*", tokens[index + 1])
                ):
                    for _, message in install_findings(tokens[index + 2], False):
                        yield start, message
            if "install" not in tokens:
                continue
            args = tokens[tokens.index("install") + 1:]
            requirements, constraints = [], []
            for index, token in enumerate(args):
                for short, long, paths in (
                    ("-r", "--requirement", requirements),
                    ("-c", "--constraint", constraints),
                ):
                    if token in {short, long} and index + 1 < len(args):
                        paths.append(posixpath.normpath(args[index + 1]))
                    elif token.startswith(long + "="):
                        paths.append(posixpath.normpath(token[len(long) + 1:]))
                    elif token.startswith(short) and token != short:
                        paths.append(posixpath.normpath(token[len(short):].lstrip("=")))
            for requirement in requirements:
                if posixpath.basename(requirement) != "requirements.txt":
                    continue
                sibling = posixpath.join(posixpath.dirname(requirement), "constraints.txt")
                if sibling not in constraints:
                    yield start, "requirements install must use -c with its sibling constraints.txt"


def private_findings(relative: str, line: str, allow_hosts=False):
    for pattern, rule in PRIVATE_IDENTIFIERS:
        for match in pattern.finditer(line):
            if (
                rule == "private GUID"
                and (
                    (
                        match[0] == PUBLIC_FOUNDRY_USER_ROLE
                        and (
                            (
                                relative == "infra/resources.bicep"
                                and line == (
                                    "var foundryUserRole = subscriptionResourceId("
                                    "'Microsoft.Authorization/roleDefinitions', '" + match[0] + "')"
                                )
                            )
                            or (
                                relative == ".github/scripts/check-repo.py"
                                and line == f'PUBLIC_FOUNDRY_USER_ROLE = "{match[0]}"'
                            )
                        )
                    )
                    or (
                        match[0] == PUBLIC_METRICS_PUBLISHER_ROLE
                        and (
                            (
                                relative == "infra/monitoring.bicep"
                                and line == (
                                    "var metricsPublisherRole = subscriptionResourceId("
                                    "'Microsoft.Authorization/roleDefinitions', '" + match[0] + "')"
                                )
                            )
                            or (
                                relative == ".github/scripts/check-repo.py"
                                and line == f'PUBLIC_METRICS_PUBLISHER_ROLE = "{match[0]}"'
                            )
                        )
                    )
                )
            ):
                continue
            yield f"{rule} is forbidden; use a role description or placeholder"
            break
    # This one local, gitignored handoff must retain its deployment endpoints.
    if not allow_hosts and DEPLOYMENT_HOST.search(line):
        yield "deployment hostname is forbidden; use a placeholder"


def path_findings(relative: str, names):
    yield from private_findings(relative, relative)
    if has_forbidden_name(relative, names):
        yield "locally forbidden name in file path; use a role description"


def display_path(relative: str, names) -> str:
    return safe_path(relative)


def report(relative, number, message, source=""):
    categories = {
        "requirements.txt must have a sibling constraints.txt": "dependency lock",
        "dependency must use an exact name[extras]==version pin": "dependency pin",
        "constraint must use an exact name==version pin (no extras)": "dependency pin",
        "conflicting exact pins for the same normalized name": "dependency pin",
        "direct dependency is missing from sibling constraints.txt": "dependency lock",
        "direct dependency version differs from sibling constraints.txt": "dependency lock",
        "Dockerfiles must use the default package index": "package index",
        "key-based authentication is forbidden (ADR 0002)": "key-based authentication",
        "locally forbidden name; use a role description": "locally forbidden name",
        "locally forbidden name in file path; use a role description": "locally forbidden name",
        "requirements install must use -c with its sibling constraints.txt": "dependency install",
        "cannot parse dependency install command": "dependency install",
        "deployment hostname is forbidden; use a placeholder": "deployment hostname",
    }
    category = categories.get(message)
    if category is None:
        category = next((
            rule for _pattern, rule in PRIVATE_IDENTIFIERS
            if message == f"{rule} is forbidden; use a role description or placeholder"
        ), None)
    if category is None:
        tag = re.match(r"\[workflow-(?:action|cleanup|deployment|output|permissions|secret|shell|structure)\]", message)
        category = tag[0] if tag else "[internal]"
    finding(category, relative, number, source)


def check_snapshot(texts: dict[str, str], names, source="", host_exempt_paths=()) -> int:
    findings = 0
    registry, inventory_findings = workflow_registry(texts)
    for relative, message in inventory_findings:
        report(relative, 1, message, source)
        findings += 1
    for relative in sorted(texts):
        path = Path(relative)
        for message in path_findings(relative, names):
            report(relative, 1, message, source)
            findings += 1
        text = texts[relative]
        dockerfile = is_dockerfile(path)
        if path.parent.as_posix() == ".github/workflows" and path.suffix in {".yml", ".yaml"}:
            for number, message in workflow_findings(
                text, texts, job_kinds=registry.get(relative, {}),
            ):
                report(relative, number, message, source)
                findings += 1
        if dockerfile:
            for number, message in dockerignore_findings(relative, texts):
                # Source names can contain private material too.
                finding("[dockerignore]", relative, number, source)
                findings += 1
        code = dockerfile or path.suffix.lower() in CODE_SUFFIXES
        locked = None
        if path.name == "requirements.txt":
            sibling = path.with_name("constraints.txt")
            if sibling.as_posix() in texts:
                locked = constraint_pins(texts[sibling.as_posix()])
            else:
                report(relative, 1, "requirements.txt must have a sibling constraints.txt", source)
                findings += 1
        if (
            dockerfile
            or path.suffix == ".sh"
            or relative.startswith(".githooks/")
            or relative == "azure.yaml"
        ):
            for number, message in install_findings(text, dockerfile):
                report(relative, number, message, source)
                findings += 1
        seen_pins = {}
        for number, line in enumerate(text.splitlines(), start=1):
            messages = list(private_findings(relative, line, relative in host_exempt_paths))
            if has_forbidden_name(line, names):
                messages.append("locally forbidden name; use a role description")
            if path.name in {"requirements.txt", "constraints.txt"}:
                requirement = line.split("#", 1)[0].strip()
                pattern = PIN if path.name == "requirements.txt" else CONSTRAINT_PIN
                match = pattern.fullmatch(requirement)
                if requirement and not match:
                    messages.append(
                        "dependency must use an exact name[extras]==version pin"
                        if path.name == "requirements.txt"
                        else "constraint must use an exact name==version pin (no extras)"
                    )
                if match:
                    name, version = normalized_name(match["name"]), match["version"]
                    if name in seen_pins and seen_pins[name] != version:
                        messages.append("conflicting exact pins for the same normalized name")
                    seen_pins[name] = version
                    if locked is not None:
                        if name not in locked:
                            messages.append("direct dependency is missing from sibling constraints.txt")
                        elif locked[name] != version:
                            messages.append("direct dependency version differs from sibling constraints.txt")
            if dockerfile and DOCKER_INDEX.search(line):
                messages.append("Dockerfiles must use the default package index")
            if code and KEY_AUTH.search(line):
                messages.append("key-based authentication is forbidden (ADR 0002)")
            for message in messages:
                # Never echo source text: it can contain a forbidden name or a secret.
                report(relative, number, message, source)
                findings += 1
    return findings


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    try:
        names = forbidden_names(root)
    except ValueError:
        finding("configuration", ".git/config")
        return 1
    result = subprocess.run(
        ["git", "ls-files", "--stage", "-z"],
        cwd=root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    paths, blobs, conflicts = set(), {}, set()
    for entry in result.stdout.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.split(b'\x09', 1)
        mode, oid, stage = metadata.split()
        relative = os.fsdecode(name)
        paths.add(relative)
        if stage != b"0":
            conflicts.add(relative)
        elif mode != b"160000":
            blobs[relative] = oid
    findings = 0
    for relative in sorted(conflicts):
        finding("unresolved merge conflict", relative, source="[index] ")
        findings += 1
    index = {}
    if blobs:
        batch = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=root, input=b"".join(oid + b"\n" for oid in blobs.values()),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        if batch.returncode:
            finding("staged blob unavailable", "<index>")
            return 1
        stream = io.BytesIO(batch.stdout)
        for relative in blobs:
            header = stream.readline().split()
            if len(header) != 3 or header[1] != b"blob" or not header[2].isdigit():
                finding("staged blob unavailable", relative, source="[index] ")
                return 1
            index[relative] = stream.read(int(header[2])).decode("utf-8", errors="replace")
            stream.read(1)
    working = {}
    for relative in sorted(paths):
        path = root / relative
        try:
            # Read a tracked symlink's target text, never its target's contents.
            working[relative] = (
                os.readlink(path) if path.is_symlink()
                else path.read_bytes().decode("utf-8", errors="replace")
            )
        except (FileNotFoundError, IsADirectoryError):
            working[relative] = ""
    host_exempt_paths = set()
    runtime = root / ".azure"
    if not runtime.is_symlink() and runtime.is_dir():
        for environment in sorted(runtime.iterdir()):
            setup = environment / GENERATED_SETUP
            relative = setup.relative_to(root).as_posix()
            if (relative not in paths and not environment.is_symlink()
                    and not setup.is_symlink() and setup.is_file()):
                working[relative] = setup.read_bytes().decode("utf-8", errors="replace")
                host_exempt_paths.add(relative)
    findings += check_snapshot(working, names, host_exempt_paths=host_exempt_paths)
    if any(index[path] != working.get(path) for path in index):
        findings += check_snapshot(index, names, source="[index] ")
    return int(bool(findings))


if __name__ == "__main__":
    sys.exit(guarded(main))
