"""Finite, data-free protocol for the private snapshot transaction."""

import subprocess


TOOL = frozenset({"tool", "timeout", "tool-unavailable", "authentication", "authorization", "network"})
POLICIES = {
    "prepare": ("configuration", {"mapping"}),
    "export": ("tool", TOOL),
    "archive": ("schema", {"unknown-file", "type"}),
    "unpack": ("tool", TOOL),
    "sanitize": ("schema", {"unknown-file", "unknown-field", "type", "namespace", "literal", "mapping"}),
    "materialize": ("mapping", {"schema", "type"}),
    "pack": ("tool", TOOL),
    "roundtrip": ("schema", TOOL | {"schema", "type", "mapping", "unknown-file"}),
    "source": ("repository", {"schema"}),
    "checks:repository": ("rejected", TOOL),
    "git:prepare": ("repository", TOOL | {"conflict"}),
    "checks:export-scan": ("rejected", TOOL),
    "git:push": ("conflict", TOOL),
    "pr:create": ("repository", TOOL),
    "pr:update": ("repository", TOOL),
    "checks:dispatch": ("head", TOOL | {"state", "failure", "cancelled", "skipped", "action-required", "neutral"}),
    "cleanup": ("internal", TOOL),
}
LINES = {}
for _stage, (_default, _categories) in POLICIES.items():
    for _outcome in ("started", "success"):
        LINES[f"snapshot {_stage}: {_outcome}"] = (_stage, _outcome)
    for _category in {_default, "internal"} | set(_categories):
        LINES[f"snapshot {_stage}: failure ({_category})"] = (_stage, "failure")


def admitted(raw, code):
    if len(raw) > 16384:
        return None
    try:
        lines = raw.decode("ascii").split("\n")
    except UnicodeError:
        return None
    if lines[-1] != "" or len(lines) > 129:
        return None
    lines.pop()
    active, closed, failed = None, False, False
    for line in lines:
        if line not in LINES or closed:
            return None
        stage, outcome = LINES[line]
        if outcome == "started":
            if active is not None:
                return None
            active = stage
        else:
            if active != stage:
                return None
            active = None
            failed |= outcome == "failure"
            closed = stage == "cleanup"
    return lines if active is None and closed and failed == bool(code) else None


class Reporter:
    def __init__(self, publish):
        self.publish, self.active = publish, None

    def start(self, stage):
        if stage not in POLICIES:
            raise ValueError("invalid snapshot stage")
        self.success()
        self.active = stage
        self.publish(f"snapshot {stage}: started")

    def success(self):
        if self.active is not None:
            self.publish(f"snapshot {self.active}: success")
            self.active = None

    def failure(self, error):
        stage = self.active
        default, categories = POLICIES[stage]
        category = getattr(error, "category", None)
        if isinstance(error, subprocess.TimeoutExpired):
            category = "timeout"
        elif isinstance(error, FileNotFoundError):
            category = "tool-unavailable"
        elif category is None:
            category = default if isinstance(error, ValueError) else "internal"
        if type(category) is not str or category not in {default, "internal"} | set(categories):
            category = "internal"
        self.publish(f"snapshot {stage}: failure ({category})")
        self.active = None
