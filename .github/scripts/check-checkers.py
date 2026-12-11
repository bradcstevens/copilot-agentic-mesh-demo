#!/usr/bin/env python3.12
"""Run committed adversarial fixtures against the current checker CLIs."""

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from uuid import uuid4
from urllib.parse import quote
from public_output import check_environment, finding, guarded
from workflow_rules import WORKFLOW_REGISTRY
from workflow_yaml import workflow_fields


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / ".github/fixtures/checkers"
REQUIRED_CORPORA = {
    "exports.json": 78,
    "reusable-workflows.json": 2,
    "workflows.json": 322,
    "zero-indent-exports.json": 8,
    "private-output-workflows.json": 28,
    "quiet-execution-settings.json": 24,
    "quiet-key-allowlists.json": 18,
    "snapshot-quiet-workflows.json": 8,
    "public-primary-exports.json": 177,
    "azure-quiet-workflows.json": 27,
    "public-output-workflows.json": 16,
    "producer-inventory-workflows.json": 9,
    "deployment-quiet-workflows.json": 18,
}
WORKFLOW_DIAGNOSTIC = re.compile(
    r"(?:\[index\] )?\[workflow-(?:action|cleanup|deployment|output|permissions|secret|shell|structure)\]",
)
SUITES = (
    "check-ci-azure-private-output.py",
    "check-ci-diagnostics.py", "check-ci-front-door-snapshot.py",
    "check-ci-private-output.py", "check-ci-public-output.py",
    "check-ci-redaction.py", "check-ci-release-acceptance.py",
    "check-ci-reruns.py", "check-front-door-snapshot.py",
    "check-ci-front-door-deploy.py", "check-ci-m365-package.py",
    "check-ci-m365-package-mutations.py",
)
SUITE_FAMILIES = ("check-ci-*.py", "check-front-door-*.py")
FIXTURE_JOB_KINDS = {
    "exports.json": "azure-exempt",
    "zero-indent-exports.json": "azure-exempt",
    "workflows.json": "azure-exempt",
    "reusable-workflows.json": "azure-exempt",
    "private-output-workflows.json": "quiet-wrapper",
    "quiet-execution-settings.json": "quiet-wrapper",
    "quiet-key-allowlists.json": "quiet-wrapper",
    "snapshot-quiet-workflows.json": "quiet-wrapper",
    "azure-quiet-workflows.json": "quiet-wrapper",
    "deployment-quiet-workflows.json": "quiet-wrapper",
    "public-output-workflows.json": "quiet-check",
    "producer-inventory-workflows.json": "quiet-check",
}


def suites_agree():
    scripts = ROOT / ".github/scripts"
    candidates = {
        path.relative_to(scripts).as_posix(): path
        for pattern in SUITE_FAMILIES for path in scripts.rglob(pattern)
    }
    discovered = set(candidates)
    invalid = {
        name for name, path in candidates.items() if not path.is_file() or path.is_symlink()
    }
    registered = set(SUITES)
    if len(registered) != len(SUITES):
        finding("suite inventory", ".github/scripts/check-checkers.py")
        return False
    for name in sorted(discovered - registered):
        finding("unregistered suite", ".github/scripts/" + name)
    for name in sorted(registered - discovered):
        finding("missing registered suite", ".github/scripts/" + name)
    for name in sorted(invalid):
        finding("invalid suite", ".github/scripts/" + name)
    return discovered == registered and not invalid


def expand(text):
    if "<public-metrics-publisher-role>" in text:
        role = runpy.run_path(str(ROOT / ".github/scripts/check-repo.py"))[
            "PUBLIC_METRICS_PUBLISHER_ROLE"
        ]
        text = text.replace("<public-metrics-publisher-role>", role)
    def hygiene_value(match):
        point, form = int(match[1], 16), match[2]
        character = chr(point)
        if form == "JSON":
            return json.dumps(character)[1:-1]
        if form == "percent":
            return quote(character, safe="")
        if form == "HTML":
            return "&" + "#" + str(point) + ";"
        return character
    text = re.sub(r"<hygiene-([0-9A-F]{4,6})-(raw|JSON|percent|HTML)>",
                  hygiene_value, text)
    for host, before, after in (
        ("web", "git", "hub.com"), ("API", "api.git", "hub.com"),
        ("raw", "raw.git", "hubusercontent.com"), ("Pages", "git", "hub.io"),
        ("gist", "gist.git", "hub.com"),
    ):
        for form, separator in (
            ("TAB", chr(9)), ("CR", chr(13)), ("LF", chr(10)),
            ("JSON", chr(92) + "u0009"), ("percent", "%" + "09"),
            ("HTML", "&" + "#" + "9;"),
        ):
            text = text.replace("<split-host-" + host + "-" + form + ">",
                                "https://" + before + separator + after
                                + "/synthetic-private/record")
    base = "https://github.com"
    for label, separator in (
        ("plain", chr(92)), ("json", chr(92) + "u005c"),
        ("percent", "%5C"), ("html", "&#92;"),
    ):
        text = text.replace("<backslash-reference-" + label + ">",
                            base + separator + "synthetic-private" + separator + "record")
    suffix = "/synthetic-private/record"
    variants = {
        "mixed-separators": base.replace("/", chr(92) + "/") + chr(92) + "/" + suffix,
        "repeated-separators": base.replace("/", "///") + "///" + suffix,
        "lower-percent-backslash": base + '%' '5csynthetic-private' '%' '5crecord',
        "JSON-control-suffix": base + chr(92) + "record",
        "host-case": base.upper() + suffix,
        "userinfo": base + "@example.invalid" + suffix,
        "embedded": "prefix_" + base.removeprefix("https://") + "_suffix",
        "space": base + " " + suffix,
        "tab": base + '\x09' + suffix,
        "newline": base + "\n" + suffix,
        "scheme-space": base.replace("https://", "https: //") + " " + suffix,
        "host-space": base.replace("https://", "https:// ") + " " + suffix,
        "colon-space": base + " : " + suffix,
        "space-encoded-slash": base + " %2Fsynthetic-private/record",
        "space-encoded-control": base + ' ' '%' '5Crecord',
        "encoded-quote": base + "%22" + suffix,
        "encoded-bracket": base + "%29" + suffix,
        "unmatched-bracket": base + ")" + suffix,
        "internal-parentheses": base + "(synthetic-private/record)",
        "prefixed-wrapper": "https://[" + base.removeprefix("https://") + "]" + suffix,
        "HTML-space": base + '&' 'nbsp;' + suffix,
    }
    for label, escape in (
        ("space", "%20"), ("tab", '%' '09'), ("newline", "%0A"),
        ("return", '%' '0D'), ("formfeed", '%' '0C'),
    ):
        variants["encoded-" + label] = base + escape + suffix
    for label, host in (
        ("bare", ("github", "com")), ("API", ("api", "github", "com")),
        ("raw", ("raw", "githubusercontent", "com")),
        ("content", ("githubusercontent", "com")), ("pages", ("github", "io")),
        ("gist", ("gist", "github", "com")),
    ):
        variants["embedded-" + label] = "prefix_" + ".".join(host) + "_suffix"
    for label, reference in variants.items():
        text = text.replace("<host-span-" + label + ">", reference)
    text = text.replace("<synthetic-deep-html-character-reference>",
                        "&" + "amp;" * 3 + "#" + "58")
    private = "https://github.com/" + "synthetic-private/record"
    text = text.replace("<synthetic-raw-repository>", "https://" +
                        ".".join(("raw", "githubusercontent", "com")) +
                        "/synthetic-private/record/main/file.txt")
    text = text.replace("<synthetic-api-repository>", "https://" +
                        ".".join(("api", "github", "com")) +
                        "/repos/synthetic-private/record")
    text = text.replace("<synthetic-future-github-repository>", "https://" +
                        ".".join(("future", "github", "com")) + "/opaque")
    text = text.replace("<synthetic-future-github-domain>", "https://" +
                        ".".join(("github", "com", "example")) + "/opaque")
    text = text.replace("<synthetic-json-private-repository>",
                        private.replace("/", r"\/").replace("g", r"\u0067"))
    text = text.replace("<synthetic-html-private-repository>",
                        "".join(f"&#{ord(char)};" for char in private))
    deep = private
    for _ in range(5):
        deep = quote(deep, safe="")
    text = text.replace("<synthetic-deep-private-repository>", deep)
    text = text.replace("<synthetic-deep-plain-text>", "%" + "25" * 4 + "41")
    text = text.replace("<synthetic-scp-private-repository>",
                        "git@" + "github.com" + ":synthetic-private/record")
    approved = "https://github.com/" + "bradcstevens/copilot-agentic-mesh-demo"
    text = text.replace("<split-approved-host>",
                        approved.replace("github", "git" + chr(10) + "hub"))
    text = text.replace("<split-host-CRLF>",
                        private.replace("github", "git" + chr(13) + chr(10) + "hub"))
    text = text.replace("<split-host-covered>",
                        base + "\n" + private.replace("github", "git" + chr(10) + "hub"))
    for label, before, after in (
        ("API-prefix", "a", "pi." + "github.com"),
        ("raw-prefix", "r", "aw." + ".".join(("githubusercontent", "com"))),
        ("gist-prefix", "g", "ist." + "github.com"),
    ):
        text = text.replace("<split-host-" + label + ">",
                            "https://" + before + chr(10) + after + suffix)
    text = text.replace("<printable-ASCII>", "".join(map(chr, range(126, 31, -1))))
    text = text.replace("<approved-normalized-repository>",
                        approved.replace("github.com", "GiThUb.CoM").replace("/", "///"))
    text = text.replace("<approved-escaped-separators>",
                        approved.replace("/", chr(92) + "/"))
    text = text.replace("<approved-framed-repository>",
                        "[Project](" + approved + ").")
    text = text.replace("<approved-OIDC-suffix>",
                        "." + ".".join(("actions", "githubusercontent", "com")))
    text = text.replace("<synthetic-public-unapproved-page>", approved + "/unreviewed")
    text = text.replace("<synthetic-public-query>", approved + "?unreviewed")
    text = text.replace("<approved-mixed-repository>",
                        quote(approved.replace("/", r"\/"), safe=""))
    upstream = ("https://github.com/" +
                "actions/runner/blob/main/src/Runner.Listener/JobDispatcher.cs")
    text = text.replace("<synthetic-upstream-query>", upstream + "?unreviewed")
    text = text.replace("<synthetic-upstream-fragment>", upstream + "#unreviewed")
    upload = ("https://" + ".".join(("raw", "githubusercontent", "com"))
              + "/actions/upload-artifact/"
              "ea165f8d65b6e75b5404" + "49e92b4886f43607fa02/dist/upload/index.js")
    azd = ("https://github.com/" + "Azure/azure-dev/releases/download/"
           "azure-dev-cli_1.33.0/azd-linux-amd64.tar.gz")
    text = text.replace("<approved-upload-url>", upload)
    text = text.replace("<unreviewed-upload-pin>", upload.replace("ea165f", "fa165f"))
    text = text.replace("<approved-azd-url>", azd)
    text = text.replace("<unreviewed-azd-version>", azd.replace("1.33.0", "1.33.1"))
    text = text.replace("<synthetic-issue-number>", "58")
    text = text.replace("<synthetic-next-issue-number>", "59")
    text = text.replace("<synthetic-private-repository>",
                        "https://github.com/" + "synthetic-private/record")
    text = text.replace("<synthetic-public-traversal>", "https://github.com/"
                        + "bradcstevens/copilot-agentic-mesh-demo/../../synthetic-private/record")
    text = text.replace("<synthetic-encoded-private-repository>", "https%253A%252F%252F"
                        + "github.com" + "%252Fsynthetic-private%252Frecord")
    text = text.replace("<synthetic-guid>", "-".join(("aaaaaaaa", "aaaa", "aaaa", "aaaa", "aaaaaaaaaaaa")))
    text = text.replace("<synthetic-email>", "@".join(("synthetic-fixture", "example.invalid")))
    text = text.replace("<synthetic-host>", ".".join(("synthetic-fixture", "services", "ai", "azure", "com")))
    return re.sub(
        r"<(upper-)?hex-([0-9]+)>",
        lambda match: ("A" if match[1] else "a") * int(match[2]),
        text,
    )


def command(args, cwd, expected=0, marker=None, forbidden=()):
    result = subprocess.run(
        args, cwd=cwd, capture_output=True, text=True, timeout=120,
        env=check_environment(),
    )
    if result.returncode != expected or (marker and marker not in result.stdout) \
            or any(item in result.stdout + result.stderr for item in forbidden):
        raise AssertionError("checker result rejected")


def write_files(root, files):
    for relative, content in files.items():
        path = root / expand(relative)
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("fixture path must remain inside its scratch repository")
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expand(content).encode("utf-8"))


def fixture_registry(case, corpus):
    registry = {}
    for relative, text in case["files"].items():
        if (
            Path(relative).parent.as_posix() != ".github/workflows"
            or Path(relative).suffix not in {".yml", ".yaml"} or text is None
        ):
            continue
        try:
            fields = workflow_fields(expand(text))
        except ValueError:
            fields = []
        registry[relative] = {
            key: FIXTURE_JOB_KINDS[corpus] for _, key, _, scopes in fields
            if len(scopes) == 2 and scopes[1][1] == "jobs"
        }
    return {WORKFLOW_REGISTRY: json.dumps(case.get("workflow_registry", registry))}


def load_corpora():
    discovered = {path.name for path in FIXTURES.glob("*.json")}
    missing = REQUIRED_CORPORA.keys() - discovered
    if missing:
        raise ValueError(f"missing required fixture corpus: {', '.join(sorted(missing))}")
    unregistered = discovered - REQUIRED_CORPORA.keys()
    if unregistered:
        raise ValueError(f"register a minimum fixture count for: {', '.join(sorted(unregistered))}")
    corpora = []
    for name, minimum in REQUIRED_CORPORA.items():
        cases = json.loads((FIXTURES / name).read_text())
        if not isinstance(cases, list) or len(cases) < minimum:
            raise ValueError(f"{name}: requires at least {minimum} fixtures")
        for case in cases:
            marker = case.get("diagnostic", "")
            if not isinstance(marker, str):
                raise ValueError(f"{case['name']}: diagnostic must be text")
            if case["exit"] == 1 and not marker:
                raise ValueError(f"{case['name']}: rejection requires a diagnostic")
            if (
                (case["checker"] == "repository" and case["exit"] == 1)
                or "[workflow" in marker
            ) and not WORKFLOW_DIAGNOSTIC.fullmatch(marker):
                raise ValueError(f"{case['name']}: requires an exact workflow diagnostic category")
        if any(case["checker"] == "repository" for case in cases) and name not in FIXTURE_JOB_KINDS:
            raise ValueError("repository fixtures require a registered workflow context")
        corpora.append((name, cases))
    return corpora


def run_fixtures(scratch, corpora):
    repository = scratch / "repository"
    repository.mkdir()
    shutil.copytree(ROOT / ".github/scripts", repository / ".github/scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    command(["git", "-c", "init.templateDir=", "init", "--quiet"], repository)
    command(["git", "remote", "add", "origin", "https://example.invalid/synthetic-source"], repository)
    command(["git", "add", ".github/scripts"], repository)
    failures = []
    count = 0
    for corpus, cases in corpora:
        names = set()
        for case in cases:
            name = case["name"]
            if name in names:
                raise ValueError(f"duplicate fixture: {name}")
            names.add(name)
            count += 1
            try:
                if case["checker"] == "repository":
                    inputs = repository / "scripts"
                    shutil.rmtree(inputs, ignore_errors=True)
                    inputs.mkdir()
                    workflows = repository / ".github/workflows"
                    shutil.rmtree(workflows, ignore_errors=True)
                    workflows.mkdir()
                    write_files(repository, case["files"])
                    write_files(repository, fixture_registry(case, corpus))
                    command(["git", "add", "--all", "--", ".github/workflows",
                             WORKFLOW_REGISTRY, "scripts"], repository)
                    write_files(repository, case.get("working_files", {}))
                    command(
                        [sys.executable, ".github/scripts/check-repo.py"], repository,
                        case["exit"], case.get("diagnostic"), case.get("forbidden_diagnostics", ()),
                    )
                elif case["checker"] == "export":
                    exported = scratch / "export"
                    shutil.rmtree(exported, ignore_errors=True)
                    exported.mkdir()
                    write_files(exported, case["files"])
                    if case.get("include_scanner"):
                        target = exported / ".github/scripts/check-public-export.py"
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(ROOT / ".github/scripts/check-public-export.py", target)
                    write_files(exported, fixture_registry(case, corpus))
                    for relative in case["files"]:
                        path = exported / expand(relative)
                        path.write_bytes(bytes(case.get("prefix_bytes", [])) + path.read_bytes())
                    for strict in ((False,) if case.get("missing_name_config") else (True, False)):
                        if strict:
                            digest = hashlib.sha256(bytes(range(97, 117))).hexdigest()
                            command(["git", "config", "--local", "checkrepo.forbiddenNameHash",
                                     f"20:{digest}"], repository)
                        else:
                            result = subprocess.run(
                                ["git", "config", "--local", "--unset-all",
                                 "checkrepo.forbiddenNameHash"], cwd=repository,
                                capture_output=True,
                            )
                            if result.returncode not in (0, 5):
                                raise AssertionError("cannot clear synthetic name configuration")
                        args = [sys.executable, ".github/scripts/check-public-export.py"]
                        if case.get("profile"):
                            args += ["--profile", case["profile"]]
                        if not strict and not case.get("missing_name_config"):
                            args.append("--allow-missing-name-config")
                        command(args + [str(exported)], repository, case["exit"], case.get("diagnostic"))
                else:
                    raise ValueError(f"unknown checker: {case['checker']}")
            except AssertionError:
                failures.append(name)
                print("fixture case: failure")
    if not count:
        raise ValueError("no committed checker fixtures found")
    print("committed checker fixtures: " + ("failure" if failures else "success"))
    return failures


def main():
    if not suites_agree():
        return 1
    if sys.flags.optimize or os.environ.get("PYTHONOPTIMIZE"):
        print("Checker self-tests require enabled assertions.")
        return 1
    try:
        corpora = load_corpora()
    except ValueError:
        print("fixture corpus: failure")
        return 1
    scratch = ROOT / f"checker-selftest-{uuid4().hex[:12]}.local"
    scratch.mkdir()
    try:
        failures = run_fixtures(scratch, corpora)
        for name in SUITES:
            script = ROOT / ".github/scripts" / name
            try:
                command([sys.executable, str(script)], ROOT)
                print(f"{name}: success")
            except AssertionError:
                failures.append(script.name)
                print(f"{name}: failure")
        return int(bool(failures))
    finally:
        shutil.rmtree(scratch)


if __name__ == "__main__":
    sys.exit(guarded(main))
