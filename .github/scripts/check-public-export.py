#!/usr/bin/env python3.12
"""Scan an explicit export for identifiers, digests and nonportable references."""

import argparse
import html
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from urllib.parse import unquote

from workflow_yaml import continued_scalar
from public_output import finding, guarded


# Hex-escaped backslashes preserve regex boundaries under JSON-style export decoding.
DIGEST = re.compile(
    r"(?<![0-9a-f])[0-9a-f]{32,}(?![0-9a-f])"
    '|\x5cbsha(?:256|384|512)[-_: =]+[a-z0-9+/=.-]{32,}',
    re.IGNORECASE,
)
ACTION_PIN = re.compile(
    r"""^\s*(?:-\s*)?uses:\s+(?P<quote>['"]?)[a-z0-9_.-]+/[a-z0-9_./-]+@"""
    r"(?P<sha>[0-9a-f]{40})(?P=quote)(?=\s*(?:#.*)?$)",
    re.IGNORECASE,
)
INTERNAL_PATHS = (
    "AGENTS.md", "docs/wiki", "docs/agents", "docs/publishing.md", ".github/hooks",
)
TEXT_CHARACTERS = {
    0x00B7: "MIDDLE DOT",
    0x00D7: "MULTIPLICATION SIGN",
    0x00EF: "LATIN SMALL LETTER I WITH DIAERESIS",
    0x2013: "EN DASH",
    0x2014: "EM DASH",
    0x201C: "LEFT DOUBLE QUOTATION MARK",
    0x201D: "RIGHT DOUBLE QUOTATION MARK",
    0x2026: "HORIZONTAL ELLIPSIS",
    0x2192: "RIGHTWARDS ARROW",
    0x2236: "RATIO",
}
PNG_PATHS = frozenset({
    "docs/diagrams/architecture.png",
    "solutions/front-door/connector-icon.png",
    "solutions/front-door/source/Connectors/connector-logistics_iconblob.Png",
    "solutions/front-door/source/Connectors/connector-order-tools_iconblob.Png",
})
PNG_SIGNATURE = bytes((137, 80, 78, 71, 13, 10, 26, 10))
PUBLIC_REPOSITORY = "bradcstevens/copilot-agentic-mesh-demo"
PUBLIC_REPOSITORY_URLS = {
    "https://github.com/bradcstevens/copilot-agentic-mesh-demo",
    "https://github.com/bradcstevens/copilot-agentic-mesh-demo/blob/main/README.md",
    "https://github.com/bradcstevens/copilot-agentic-mesh-demo/blob/main/docs/ci.md#package-privacy-notice",
    "https://github.com/bradcstevens/copilot-agentic-mesh-demo/blob/main/docs/ci.md#package-use-terms",
}
UPSTREAM_CITATIONS = {
    "https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/deployment_manager.go#L79-L158",
    "https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/provisioning/bicep/bicep_provider.go#L1281-L1299",
    "https://github.com/Azure/azure-dev/blob/azure-dev-cli_1.33.0/cli/azd/pkg/infra/provisioning/bicep/bicep_provider.go#L1928-L1949",
    "https://github.com/actions/runner/blob/main/src/Runner.Worker/StepsRunner.cs",
    "https://github.com/actions/runner/blob/main/src/Runner.Listener/JobDispatcher.cs",
}
UPSTREAM_DOWNLOADS = {
    "https://raw.githubusercontent.com/actions/upload-artifact/ea165f8d65b6e75b540449e92b4886f43607fa02/dist/upload/index.js",
    "https://github.com/Azure/azure-dev/releases/download/azure-dev-cli_1.33.0/azd-linux-amd64.tar.gz",
}
PLATFORM_REFERENCES = {
    "github.com", "github.com/", "github.com:",
    "https://github.com", "https://github.com/",
    "http.https://github.com/.extraheader",
    "https://token.actions.githubusercontent.com",
    ".actions.githubusercontent.com",
    "https://docs.github.com/en/actions/reference/workflows-and-actions/variables",
    "https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs",
    "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idtimeout-minutes",
    "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation",
    "https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments",
    "https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/review-deployments",
    "https://docs.github.com/en/actions/reference/limits",
}
APPROVED_REFERENCES = PUBLIC_REPOSITORY_URLS | UPSTREAM_CITATIONS | UPSTREAM_DOWNLOADS | PLATFORM_REFERENCES
HOST_TOKEN = re.compile(
    r"(?:(?:api|gist)[.])?github[.]com|(?:raw[.])?githubusercontent[.]com|github[.]io",
    re.IGNORECASE,
)
REFERENCE_PART = re.compile(r"""(?:\\.|[^\s"'`<>])+""")
HOST_CHARACTER = re.compile(r"[a-z0-9.-]", re.IGNORECASE)
JSON_ESCAPE = re.compile(r'(?:\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))+')
QUALIFIED_ISSUE = re.compile('(?P<repo>[a-z0-9_.-]+/[a-z0-9_.-]+)#[0-9]+\x5cb', re.IGNORECASE)
ISSUE_REFERENCE = re.compile('(?<![\\w/])#[0-9]+\x5cb|/(?:issues|pulls?)/[0-9]+\x5cb')
HTML_CHARACTER_REFERENCE = re.compile(r"&(?:amp;)*#[0-9]+;?")
MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)")
REFERENCE_LINK = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)")
SECRET = re.compile(
    '\x5cbgh[pousr]_[a-z0-9]{20,}|\x5cbgithub_pat_[a-z0-9_]{20,}'
    '|\x5cb(?:AKIA|ASIA)[A-Z0-9]{16}\x5cb|\x5cbsk-[a-z0-9_-]{20,}'
    '|\x5cbAIza[a-z0-9_-]{30,}|\x5cbxox[baprs]-[a-z0-9-]{20,}'
    '|\x5cbeyJ[a-z0-9_-]{10,}\\.[a-z0-9_-]{10,}\\.[a-z0-9_-]{10,}'
    r"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|[?&]sig=[a-z0-9%/+_=.-]{16,}"
    '|\x5cb(?:Bearer|Basic)\\s+[a-z0-9._~+/=-]{16,}'
    '|\x5cb(?:AccountKey|SharedAccessKey|SharedAccessSignature|client_secret'
    r"|api[_-]?key|password|access_token|refresh_token|connection[_-]?string)"
    r"""\s*[:=]\s*['"]?[a-z0-9/+_=.-]{16,}""",
    re.IGNORECASE,
)
PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:\.env(?!\.example(?:/|$))[^/]*"
    r"|COPILOT_STUDIO_SETUP[^/]*\.md|copilot-studio-setup\.md|\.azure|\.playwright-cli"
    r"|\.git-loopy|\.venv[^/]*|node_modules)(?:/|$)"
    r"|\.(?:log|pem|key|pfx|p12)$",
    re.IGNORECASE,
)


def link_is_missing(root: Path, path: Path, target: str) -> bool:
    if re.match(r"[a-z][a-z0-9+.-]*:|#|//", target, re.IGNORECASE):
        return False
    target = unquote(target.split("#", 1)[0].split("?", 1)[0])
    destination = (
        root / target.lstrip("/") if target.startswith("/") else path.parent / target
    ).resolve()
    return not destination.is_relative_to(root) or not destination.exists()


def decode_reference(text: str) -> str:
    for _ in range(4):
        decoded = unquote(text)
        decoded = JSON_ESCAPE.sub(lambda match: json.loads('"' + match[0] + '"'), decoded)
        decoded = html.unescape(decoded)
        if decoded == text:
            return decoded
        text = decoded
    raise ValueError("Reference decoding did not converge.")


def character_findings(text: str):
    lines = text.split("\n")
    for number, line in enumerate(lines, start=1):
        if number < len(lines):
            line += "\n"
        views = [("raw", line)]
        try:
            views.append(("decoded", decode_reference(line)))
        except (ValueError, UnicodeError):
            yield number, "text decoding did not converge"
        for view, content in views:
            for index, character in enumerate(content):
                point = ord(character)
                if (
                    32 <= point <= 126 or point == 10 or point in TEXT_CHARACTERS
                    or (point == 13 and content[index + 1:index + 2] == "\n")
                ):
                    continue
                yield number, f"disallowed text character U+{point:04X} ({view})"


def canonical_reference(text: str) -> str:
    text = re.sub(r"/+", "/", text.replace("\\", "/")).strip()
    for match in reversed(list(HOST_TOKEN.finditer(text))):
        start, end = match.span()
        while start and HOST_CHARACTER.fullmatch(text[start - 1]):
            start -= 1
        while end < len(text) and HOST_CHARACTER.fullmatch(text[end]):
            end += 1
        text = text[:start] + text[start:end].lower() + text[end:]
    return text


APPROVED_REFERENCE_SPANS = frozenset(map(canonical_reference, APPROVED_REFERENCES))


def framed_references(text: str):
    pending = [text]
    while pending:
        part = pending.pop()
        stack, pairs = [], []
        escaped = False
        for index, character in enumerate(part):
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character in "([{":
                stack.append((character, index))
            elif character in ")]}" and stack and stack[-1][0] == {
                ")": "(", "]": "[", "}": "{",
            }[character]:
                _, start = stack.pop()
                if not stack:
                    pairs.append((start, index))
        outside, start = [], 0
        for left, right in pairs:
            outside.extend((part[start:left], " "))
            start = right + 1
        outside.append(part[start:])
        outside = canonical_reference(decode_reference("".join(outside)))
        # A wrapper can frame a reference, but punctuation inside a reference
        # cannot discard its suffix. Unmatched wrappers stay in the span.
        if not pairs or HOST_TOKEN.search(outside) or any(
            part[left - 1:left] in ("/", "\\", ".", ":", "@")
            or part[right + 1:right + 2] in ("/", "\\", ":", "@")
            or (part[right + 1:right + 2] == "." and right + 2 < len(part))
            for left, right in pairs
        ):
            yield canonical_reference(decode_reference(part))
        else:
            pending.extend(part[left + 1:right] for left, right in pairs)


def reference_spans(text: str):
    # Keep decoded delimiters inside their original span: an encoded space or
    # control must not turn a complete reference into an approved prefix.
    spans = []
    for match in REFERENCE_PART.finditer(text):
        start, end = match.span()
        if spans and text[spans[-1][1]:start].isspace():
            previous = text[spans[-1][0]:spans[-1][1]]
            before, after = decode_reference(previous), decode_reference(match[0])
            if (
                previous.endswith(("/", "\\", "@"))
                or match[0].startswith(("/", "\\", ":", "@"))
                or before.endswith(("/", "\\", "@"))
                or after.startswith(("/", "\\", ":", "@"))
                or before[-1:].isspace() or after[:1].isspace()
            ):
                spans[-1] = (spans[-1][0], end)
                continue
        spans.append((start, end))
    for start, end in spans:
        yield from framed_references(text[start:end])


def split_host(text: str) -> bool:
    retained = [(index, character) for index, character in enumerate(text)
                if ord(character) not in (9, 10, 13)]
    view = "".join(character for _, character in retained)
    return any(
        retained[match.end() - 1][0] - retained[match.start()][0] + 1 != len(match[0])
        for match in HOST_TOKEN.finditer(view)
    )


def unreviewed_reference(text: str, profile: str = "public-primary") -> bool:
    try:
        decoded = decode_reference(text)
        if split_host(text) or split_host(decoded):
            return True
        if profile == "source-export":
            return False
        for span in reference_spans(text):
            if HOST_TOKEN.search(span) and span not in APPROVED_REFERENCE_SPANS:
                return True
        return any(match["repo"].lower() != PUBLIC_REPOSITORY
                   for match in QUALIFIED_ISSUE.finditer(decoded))
    except (ValueError, UnicodeError):
        return True


def workflow_action_pins(lines: list[str]):
    parents = []
    scalar_indent = quote = step_indent = step_key_indent = None
    flow_depth = 0
    for number, line in enumerate(lines, start=1):
        if quote or flow_depth:
            quote, flow_depth = continued_scalar(line, quote, flow_depth)
            continue
        content = line.lstrip(" ")
        indent = len(line) - len(content)
        if scalar_indent is not None:
            if not content or indent > scalar_indent:
                continue
            scalar_indent = None
        if not content or content.startswith("#"):
            continue
        item = re.match(r"-(?: +|$)", content)
        # A YAML sequence can start at its parent mapping key's indentation.
        while parents and (
            parents[-1][0] > indent
            or (parents[-1][0] == indent and item is None)
        ):
            parents.pop()
        if step_indent is not None and indent <= step_indent:
            step_indent = step_key_indent = None
        in_steps = (
            len(parents) == 3
            and parents[0] == (0, "jobs")
            and parents[2][1] == "steps"
        )
        key_indent = indent
        if item:
            content = content[item.end():]
            key_indent += item.end()
            if in_steps:
                step_indent = indent
                step_key_indent = key_indent if content else None
        if not content:
            continue
        mapping = re.fullmatch(
            r"""(?P<key>[\w.-]+|'(?:[^']|'')*'|"(?:[^"\\]|\\.)*")"""
            ':(?:[ \x5ct]+(?P<value>.*))?', content,
        )
        if mapping:
            key = mapping["key"].strip("'\"")
            value = mapping["value"] or ""
            if value.startswith("#"):
                value = ""
            if in_steps and step_indent is not None:
                if step_key_indent is None:
                    step_key_indent = key_indent
                if key == "uses" and key_indent == step_key_indent:
                    pin = ACTION_PIN.match(line)
                    if pin:
                        yield number, pin.span("sha")
            if not value:
                parents.append((key_indent, key))
                continue
        else:
            step_indent = step_key_indent = None
            value = content
        # Scalar values own their indented continuation, including block scalars.
        scalar_indent = key_indent
        scalar = re.match(r"""(?:(?:&\S+|!\S+)\s+)*(?=['"\[{])""", value)
        if scalar:
            quote, flow_depth = continued_scalar(value[scalar.end():])


class PublicParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid scanner arguments")


def main() -> int:
    parser = PublicParser(prog="check-public-export", description=__doc__)
    parser.add_argument(
        "--allow-missing-name-config", action="store_true",
        help="allow CI scans without local naming configuration; not for publication",
    )
    parser.add_argument("--profile", choices=("source-export", "public-primary"),
                        default="source-export")
    parser.add_argument("--source-repository", type=Path,
                        help="local repository supplying the strict private configuration")
    parser.add_argument("export_directory", type=Path)
    args = parser.parse_args()
    if not args.export_directory.is_dir():
        finding("configuration", "<export>")
        return 1
    root = args.export_directory.resolve()
    if (root / ".git").exists():
        finding("configuration", "<export>")
        return 1
    source = args.source_repository or Path(__file__).resolve().parents[2]
    checker = runpy.run_path(str(Path(__file__).with_name("check-repo.py")))
    try:
        names = checker["forbidden_names"](source)
    except ValueError:
        finding("configuration", ".git/config")
        return 1
    if not names and not args.allow_missing_name_config:
        finding("configuration", "<export>")
        return 1
    remote = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=source,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if remote.returncode and args.profile == "source-export":
        finding("configuration", "<export>")
        return 1
    origin = re.sub(
        r"^(?:https?://|ssh://git@|git@)", "",
        remote.stdout.decode("utf-8", errors="replace").strip(),
    ).replace("github.com:", "github.com/").removesuffix(".git").lower()
    if args.profile == "public-primary" and origin == "github.com/" + PUBLIC_REPOSITORY:
        origin = ""
    findings = 0
    texts = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        for number, diagnostic in character_findings(relative):
            finding(diagnostic, relative, number)
            findings += 1
        if unreviewed_reference(relative, args.profile):
            finding("unreviewed repository reference", relative)
            findings += 1
        if DIGEST.search(relative):
            finding("digest-like material is forbidden", relative)
            findings += 1
        if path.is_symlink():
            finding("symlink requires review", relative)
            findings += 1
            continue
        internal = tuple(item for item in INTERNAL_PATHS
                         if item != "AGENTS.md" or args.profile != "public-primary")
        if any(relative == item or relative.startswith(item + "/") for item in internal):
            finding("internal operator material", relative)
            findings += 1
        if PRIVATE_PATH.search(relative):
            finding("private or generated artifact", relative)
            findings += 1
        if not path.is_file():
            continue
        data = path.read_bytes()
        binary = relative in PNG_PATHS and data.startswith(PNG_SIGNATURE)
        text = data.decode("utf-8", errors="replace")
        if not binary:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as error:
                number = data[:error.start].count(bytes((10,))) + 1
                finding("text is not valid UTF-8", relative, number)
                findings += 1
            else:
                for number, diagnostic in character_findings(text):
                    finding(diagnostic, relative, number)
                    findings += 1
        texts[relative] = text
        if unreviewed_reference(text, args.profile):
            finding("unreviewed repository reference", relative)
            findings += 1
        lines = text.splitlines()
        pins = {}
        if (
            Path(relative).parent == Path(".github/workflows")
            and path.suffix == ".yml"
        ):
            pins = dict(workflow_action_pins(lines))
        if relative == "scripts/ci-azure-command.py":
            for number, line in enumerate(lines, start=1):
                source_pin = re.fullmatch(
                    r'UPLOAD_ACTION = "actions/upload-artifact@(?P<sha>[0-9a-f]{40})"', line,
                )
                if source_pin:
                    pins[number] = source_pin.span("sha")
        for number, line in enumerate(lines, start=1):
            digest_text = line
            if number in pins:
                start, end = pins[number]
                digest_text = line[:start] + line[end:]
            for reference in UPSTREAM_DOWNLOADS:
                if (
                    (relative == "scripts/ci-azure-command.py"
                     and line == f'UPLOAD_URL = "{reference}"')
                    or (relative == ".github/scripts/check-public-export.py"
                        and line == f'    "{reference}",')
                ):
                    digest_text = line.replace(reference, "")
            if DIGEST.search(digest_text):
                finding("digest-like material is forbidden", relative, number)
                findings += 1
            if SECRET.search(line):
                finding("possible credential or token", relative, number)
                findings += 1
            if (
                (origin and origin in line.lower().replace("github.com:", "github.com/"))
                or (args.profile == "source-export" and not binary
                    and ISSUE_REFERENCE.search(HTML_CHARACTER_REFERENCE.sub(" ", line)))
                or ("keep this repository" + " private") in line.lower()
            ):
                finding("private-source reference is forbidden", relative, number)
                findings += 1
            if path.suffix.lower() == ".md":
                targets = [match[1] for match in MARKDOWN_LINK.finditer(line)]
                reference = REFERENCE_LINK.match(line)
                if reference:
                    targets.append(reference[1])
                if any(link_is_missing(root, path, target) for target in targets):
                    finding("missing local link", relative, number)
                    findings += 1
    findings += checker["check_snapshot"](texts, names)
    return int(bool(findings))


if __name__ == "__main__":
    sys.exit(guarded(main))
