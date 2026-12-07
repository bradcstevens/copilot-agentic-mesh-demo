#!/usr/bin/env python3
"""Finite data-free protocol for deployment stages."""

import subprocess


STAGES = {
    "deployment-check": ("preflight", "cleanup"),
    "deployment-pack": ("preflight", "materialize", "pack", "roundtrip", "cleanup"),
}
for operation, mutation in (("deploy", "import"), ("publish", "publish"), ("recover", "recover")):
    STAGES["deployment-" + operation] = (
        "preflight", "materialize", "pack", "roundtrip", "target", mutation, "verify", "cleanup",
    )
CATEGORIES = frozenset({
    "configuration", "mapping", "schema", "tool", "timeout",
    "tool-unavailable", "interrupted", "internal",
})


def admitted(raw, code, operation):
    if operation not in STAGES or len(raw) > 4096:
        return None
    try:
        lines = raw.decode("ascii").split("\n")
    except UnicodeError:
        return None
    if lines[-1] != "":
        return None
    lines.pop()
    expected, index, failed = STAGES[operation], 0, False
    for offset in range(0, len(lines), 2):
        if offset + 1 >= len(lines) or index >= len(expected):
            return None
        stage = expected[index]
        if failed:
            stage = "cleanup"
        prefix = "deployment " + stage + ": "
        if lines[offset] != prefix + "started":
            return None
        outcome = lines[offset + 1]
        if outcome == prefix + "success":
            pass
        elif outcome in {prefix + "failure (" + value + ")" for value in CATEGORIES}:
            failed = True
        else:
            return None
        index = len(expected) if stage == "cleanup" else index + 1
        if stage == "cleanup" and offset + 2 != len(lines):
            return None
    return lines if index == len(expected) and failed == bool(code) else None


class Reporter:
    def __init__(self, report):
        self.report, self.active = report, None

    def start(self, stage):
        if stage not in {name for stages in STAGES.values() for name in stages}:
            raise ValueError("invalid deployment stage")
        self.success()
        self.active = stage
        self.report("deployment " + stage + ": started")

    def success(self):
        if self.active is not None:
            self.report("deployment " + self.active + ": success")
            self.active = None

    def failure(self, error):
        category = getattr(error, "category", None)
        if isinstance(error, subprocess.TimeoutExpired):
            category = "timeout"
        elif isinstance(error, FileNotFoundError):
            category = "tool-unavailable"
        elif isinstance(error, KeyboardInterrupt):
            category = "interrupted"
        if type(category) is not str or category not in CATEGORIES:
            category = "internal"
        self.report("deployment " + self.active + ": failure (" + category + ")")
        self.active = None
