#!/usr/bin/env python3.12
"""Publish fixed outcomes for literal, credential-free repository checks."""

import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

from public_output import PUBLIC_PATHS, check_environment, valid_category


ROOT = Path(__file__).resolve().parents[2]
OPERATIONS = frozenset({"repository", "export", "selftests", "compile", "docker-mcp", "docker-a2a"})
NOTICE = "Notice: local forbidden-name configuration is absent; that rule is skipped."
SELFTEST_STAGES = (
    "fixture corpus", "committed checker fixtures",
    "check-ci-diagnostics.py", "check-ci-front-door-snapshot.py",
    "check-ci-private-output.py", "check-ci-public-output.py",
    "check-ci-redaction.py", "check-ci-release-acceptance.py",
    "check-ci-reruns.py", "check-front-door-snapshot.py",
    "check-ci-front-door-deploy.py", "check-ci-m365-package.py",
    "check-ci-m365-package-mutations.py",
)


def admitted(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    lines = text.splitlines(keepends=True)
    if len(raw) > 1024 * 1024:
        return None
    for line in lines:
        if line == NOTICE + "\n":
            continue
        match = re.fullmatch(r"(\[index\] )?(.+) at (.+):([1-9][0-9]{0,7})\n", line)
        if not match or not valid_category(match[2]) or match[3] not in PUBLIC_PATHS | {"<redacted path>"}:
            return None
    return text


def run(operation):
    if operation not in OPERATIONS:
        print("check: failure")
        return 1
    env = check_environment()
    commands = {
        "repository": [sys.executable, "-E", "-s", ".github/scripts/check-repo.py"],
        "export": [sys.executable, "-E", "-s", ".github/scripts/check-public-export.py",
                   "--profile", "public-primary",
                   "--allow-missing-name-config", ".ci-public-export"],
        "selftests": [sys.executable, "-E", "-s", ".github/scripts/check-checkers.py"],
        "compile": [sys.executable, "-E", "-s", "-m", "compileall", "-q",
                    "src", "scripts", ".github/scripts"],
        "docker-mcp": ["docker", "build", "--tag", "repository-check/mcp-server:test", "./src/mcp-server"],
        "docker-a2a": ["docker", "build", "--tag", "repository-check/a2a-agent:test", "./src/a2a-agent"],
    }

    def execute(args):
        return subprocess.run(
            args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600, check=False,
        )

    public = ROOT / ".ci-public-export"
    created = False
    code = 1
    try:
        if operation == "export":
            if public.exists() or public.is_symlink():
                raise ValueError("archive staging is not empty")
            archive = execute(["git", "archive", "HEAD"])
            if archive.returncode:
                raise ValueError("archive unavailable")
            public.mkdir(mode=0o700)
            created = True
            with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as source:
                source.extractall(public, filter="data")
        result = execute(commands[operation])
        code = 0 if result.returncode == 0 else 1
        if operation == "selftests" and code:
            lines = result.stdout.split(b"\n")
            for line in lines:
                if any(line.startswith(category.encode("ascii") + b" at ") for category in (
                    "suite inventory", "unregistered suite", "missing registered suite", "invalid suite",
                )):
                    record = admitted(line + b"\n")
                    if record is not None:
                        print(record, end="")
            for stage in SELFTEST_STAGES:
                if (stage + ": failure").encode("ascii") in lines:
                    print(stage + ": failure")
        if operation in {"repository", "export"}:
            output = admitted(result.stdout)
            if output is None:
                code = 1
            else:
                print(output, end="")
    except (Exception, KeyboardInterrupt):
        code = 1
    finally:
        if created:
            try:
                shutil.rmtree(public)
            except Exception:
                code = 1
    print(operation + (": success" if code == 0 else ": failure"))
    return code


def main():
    if len(sys.argv) != 2:
        print("check: failure")
        return 1
    return run(sys.argv[1])


if __name__ == "__main__":
    sys.exit(main())
