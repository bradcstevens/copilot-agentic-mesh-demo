#!/usr/bin/env python3.12
"""Require an assertion-capable regression for every explicit package rejection."""

import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from public_output import check_environment, guarded


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "scripts/m365-package.py"
TESTS = ROOT / ".github/scripts/check-ci-m365-package.py"


class RemoveGuard(ast.NodeTransformer):
    def __init__(self, target):
        self.target = target

    def visit_Call(self, node):
        if (node.lineno, node.col_offset, "require") == self.target:
            return ast.copy_location(ast.Constant(None), node)
        return self.generic_visit(node)

    def visit_Raise(self, node):
        if (node.lineno, node.col_offset, "raise") == self.target:
            return ast.copy_location(ast.Pass(), node)
        return self.generic_visit(node)


def targets(source):
    result = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "require":
            result.append((node.lineno, node.col_offset, "require"))
        elif (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)
              and isinstance(node.exc.func, ast.Name) and node.exc.func.id == "PackageRejected"):
            result.append((node.lineno, node.col_offset, "raise"))
    return sorted(result)


def run(path):
    return subprocess.run(
        [sys.executable, str(TESTS)], cwd=ROOT, timeout=60, capture_output=True,
        env={**check_environment(), "M365_PACKAGE_SOURCE": str(path)}, text=True,
    )


def main():
    source = SOURCE.read_text()
    baseline = run(SOURCE)
    if baseline.returncode:
        print("package guard mutations: baseline failed")
        return 1
    scratch = ROOT / f"m365-guard-mutations-{uuid.uuid4().hex[:12]}.local"
    scratch.mkdir(mode=0o700)
    survivors = []
    try:
        guards = targets(source)
        for index, target in enumerate(guards):
            tree = RemoveGuard(target).visit(ast.parse(source))
            ast.fix_missing_locations(tree)
            mutant = ast.unparse(tree) + "\n"
            compile(mutant, "<package-guard-mutation>", "exec")
            path = scratch / f"mutant-{index}.py"
            path.write_text(mutant)
            result = run(path)
            if not (
                result.returncode == 1 and not result.stderr
                and result.stdout in {
                    "checker suite: failure\nchecker suite: assertion-failure\n",
                    "checker suite: failure\nchecker suite: test-error\n",
                }
            ):
                survivors.append(target)
        print("package guard mutations: " + ("failure" if survivors else "success"))
        for line, column, kind in survivors:
            print(f"package guard mutation survived at scripts/m365-package.py:{line}")
        return int(bool(survivors))
    finally:
        shutil.rmtree(scratch)


if __name__ == "__main__":
    sys.exit(guarded(main))
