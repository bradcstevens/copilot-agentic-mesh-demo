#!/usr/bin/env python3
"""Private snapshot transaction; invoke only through ci-private-command.py."""

import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time


ROOT = Path(__file__).resolve().parents[1]
BRANCH = "automation/front-door-snapshot"
SOURCE = "solutions/front-door/source"
PRIVATE = ".ci-front-door-private"
SPEC = importlib.util.spec_from_file_location("snapshot", ROOT / "scripts/front-door-snapshot.py")
SNAPSHOT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SNAPSHOT)
STATUS_SPEC = importlib.util.spec_from_file_location("snapshot_status", ROOT / "scripts/ci-snapshot-status.py")
STATUS = importlib.util.module_from_spec(STATUS_SPEC)
STATUS_SPEC.loader.exec_module(STATUS)
BODY = """## Summary

Refresh the Front Door's reviewed portable solution source.

## Evidence

The pinned tool exported and unpacked the solution. Exact-manifest sanitization,
private materialization and a complete pack/unpack comparison passed.
Repository checks and the public-export scan passed before publication.
Repository checks are explicitly dispatched on this branch after publication.

## Merge Danger

Runtime bindings and identities are excluded. This does not import, publish or
reset an agent. Review the source diff before merging.
"""


def execute(args, *, cwd, env, allow=(0,)):
    result = subprocess.run(
        args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300, check=False,
    )
    SNAPSHOT.require(result.returncode in allow)
    return result.returncode, result.stdout


def clean(root=ROOT):
    private = root / PRIVATE
    SNAPSHOT.require(not private.is_symlink())
    if private.exists():
        shutil.rmtree(private)


def clear_auth(root=ROOT, command=execute):
    try:
        # The stable Mac installation uses the operator's keychain profiles.
        if sys.platform != "darwin":
            command([str(root / ".ci-power-platform-tools/pac"), "auth", "clear"],
                    cwd=root, env=dict(os.environ))
    finally:
        clean(root)


def _run_snapshot(root, environ, command, stage):
    env = dict(os.environ if environ is None else environ)
    SNAPSHOT.require(env.get("GITHUB_REF") == "refs/heads/main"
                     and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
                     and env.get("GITHUB_SERVER_URL") == "https://github.com"
                     and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", env.get("GITHUB_REPOSITORY", ""))
                     and re.fullmatch(r"[0-9a-f]{40}", env.get("GITHUB_SHA", ""))
                     and bool(env.get("GITHUB_TOKEN", "").strip()))
    repo = env["GITHUB_REPOSITORY"]
    env.update({
        "GH_TOKEN": env["GITHUB_TOKEN"], "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": "AUTHORIZATION: basic " + base64.b64encode(
            ("x-access-token:" + env["GITHUB_TOKEN"]).encode(),
        ).decode(),
        "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": os.devnull,
        "GIT_AUTHOR_NAME": "Front Door snapshot", "GIT_AUTHOR_EMAIL": "front-door-snapshot",
        "GIT_COMMITTER_NAME": "Front Door snapshot", "GIT_COMMITTER_EMAIL": "front-door-snapshot",
    })

    def call(args, allow=(0,)):
        code, output = command(args, cwd=root, env=env, allow=allow)
        SNAPSHOT.require(code in allow)
        return code, output

    def git(*args, allow=(0,)):
        return call(["git", *args], allow)

    def gh(*args):
        return call(["gh", *args, "--repo", repo])[1]

    def sha(raw):
        result = raw.decode().strip()
        SNAPSHOT.require(re.fullmatch(r"[0-9a-f]{40}", result))
        return result

    def remote_head():
        output = git("ls-remote", "--heads", "origin", "refs/heads/" + BRANCH)[1].decode().strip()
        if not output:
            return None
        fields = output.split()
        SNAPSHOT.require(len(fields) == 2 and fields[1] == "refs/heads/" + BRANCH)
        return sha(fields[0].encode())

    def pull_requests():
        value = SNAPSHOT.load_json(gh(
            "pr", "list", "--head", BRANCH, "--base", "main", "--state", "open",
            "--json", "number,headRefOid,baseRefName",
        ))
        SNAPSHOT.require(isinstance(value, list) and len(value) <= 1)
        for item in value:
            SNAPSHOT.require(set(item) == {"number", "headRefOid", "baseRefName"}
                             and type(item["number"]) is int and item["number"] > 0
                             and item["baseRefName"] == "main")
        return value

    private = root / PRIVATE
    SNAPSHOT.require(not private.exists() and not private.is_symlink())
    private.mkdir(mode=0o700)
    def transaction():
        head = sha(git("rev-parse", "HEAD")[1])
        SNAPSHOT.require(head == env["GITHUB_SHA"])
        origin = git("remote", "get-url", "origin")[1].decode().strip().removesuffix(".git")
        SNAPSHOT.require(origin == "https://github.com/" + repo)
        manifest = SNAPSHOT.load_json((root / "solutions/front-door/manifest.json").read_bytes())
        pac = str(Path.home() / ".copilot/tools/pac-1.52.1/pac" if sys.platform == "darwin"
                  else root / ".ci-power-platform-tools/pac")
        archive = private / "export.zip"
        unpacked, restored, repeated = (private / name for name in ("unpacked", "materialized", "repeated"))
        stage.start("export")
        call([pac, "solution", "export", "--name", "FrontDoor",
              "--path", str(archive), "--managed", "false", "--overwrite"])
        stage.start("archive")
        SNAPSHOT.validate_archive(archive, manifest)
        stage.start("unpack")
        call([pac, "solution", "unpack", "--zipfile", str(archive),
              "--folder", str(unpacked), "--packagetype", "Unmanaged"])
        stage.start("sanitize")
        source, bindings = SNAPSHOT.sanitize_tree(SNAPSHOT.read_tree(unpacked), manifest)
        SNAPSHOT.require(bool(bindings))
        SNAPSHOT.validate_archive(archive, manifest, bindings)
        stage.start("materialize")
        materialized = SNAPSHOT.materialize_tree(source, manifest, bindings)
        SNAPSHOT.write_tree(restored, materialized)
        packed = private / "roundtrip.zip"
        stage.start("pack")
        call([pac, "solution", "pack", "--zipfile", str(packed),
              "--folder", str(restored), "--packagetype", "Unmanaged"])
        stage.start("roundtrip")
        SNAPSHOT.validate_archive(packed, manifest, bindings)
        call([pac, "solution", "unpack", "--zipfile", str(packed),
              "--folder", str(repeated), "--packagetype", "Unmanaged"])
        repeated_tree = SNAPSHOT.read_tree(repeated)
        SNAPSHOT.verify_round_trip(materialized, repeated_tree, manifest, bindings)
        SNAPSHOT.require(SNAPSHOT.same_tree(SNAPSHOT.sanitize_tree(repeated_tree, manifest), (source, bindings)))

        stage.start("source")
        destination = root / SOURCE
        SNAPSHOT.read_tree(destination)
        SNAPSHOT.require(not destination.is_symlink())
        shutil.rmtree(destination)
        SNAPSHOT.write_tree(destination, source)
        git("add", "--", SOURCE)
        stage.start("checks:repository")
        call([sys.executable, ".github/scripts/check-repo.py"])
        stage.start("git:prepare")
        if git("diff", "--cached", "--quiet", "HEAD", "--", SOURCE, allow=(0, 1))[0] == 0:
            return

        previous = remote_head()
        requests = pull_requests()
        SNAPSHOT.require(not requests or requests[0]["headRefOid"] == previous)
        if previous:
            shallow = git("rev-parse", "--is-shallow-repository")[1].decode().strip()
            SNAPSHOT.require(shallow in {"true", "false"})
            if shallow == "true":
                git("fetch", "--unshallow", "--no-tags", "origin", "main")
            git("fetch", "--no-tags", "origin", "refs/heads/" + BRANCH)
            SNAPSHOT.require(sha(git("rev-parse", "FETCH_HEAD")[1]) == previous)
            common = sha(git("merge-base", head, previous)[1])
            changed = git("diff", "--name-only", common, previous)[1].decode().splitlines()
            SNAPSHOT.require(all(path.startswith(SOURCE + "/") for path in changed))
        tree = sha(git("write-tree")[1])
        if previous and sha(git("rev-parse", previous + "^{tree}")[1]) == tree:
            candidate = previous
        else:
            parents = ["-p", previous, "-p", head] if previous and previous != head else ["-p", head]
            candidate = sha(git("commit-tree", tree, *parents, "-m", "Snapshot the Front Door")[1])
        stage.start("checks:export-scan")
        public = private / "public"
        public.mkdir(mode=0o700)
        raw_archive = git("archive", candidate)[1]
        with tarfile.open(fileobj=io.BytesIO(raw_archive)) as exported:
            exported.extractall(public, filter="data")
        call([sys.executable, ".github/scripts/check-public-export.py",
              "--allow-missing-name-config", str(public)])

        stage.start("git:push")
        SNAPSHOT.require(remote_head() == previous)
        git("push", "origin", candidate + ":refs/heads/" + BRANCH)
        SNAPSHOT.require(remote_head() == candidate)
        body = private / "snapshot-pr.md"
        body.write_text(BODY)
        if requests:
            stage.start("pr:update")
            gh("pr", "edit", str(requests[0]["number"]), "--body-file", str(body))
        else:
            stage.start("pr:create")
            gh("pr", "create", "--head", BRANCH, "--base", "main",
               "--title", "Snapshot the Front Door", "--body-file", str(body))
        requests = pull_requests()
        SNAPSHOT.require(len(requests) == 1 and requests[0]["headRefOid"] == candidate)
        stage.start("checks:dispatch")
        gh("workflow", "run", "checks.yml", "--ref", BRANCH)
        failures = {
            "failure": "failure", "cancelled": "cancelled", "skipped": "skipped",
            "timed_out": "timeout", "action_required": "action-required", "neutral": "neutral",
        }
        deadline = time.monotonic() + 60
        for attempt in range(31):
            SNAPSHOT.require(time.monotonic() < deadline, "timeout")
            SNAPSHOT.require(remote_head() == candidate)
            runs = SNAPSHOT.load_json(gh(
                "run", "list", "--workflow", "checks.yml", "--branch", BRANCH,
                "--event", "workflow_dispatch", "--commit", candidate, "--limit", "20",
                "--json", "headSha,headBranch,event,status,conclusion",
            ))
            SNAPSHOT.require(type(runs) is list)
            complete = bool(runs)
            for run in runs:
                SNAPSHOT.require(type(run) is dict and run.keys() == {
                    "headSha", "headBranch", "event", "status", "conclusion",
                })
                SNAPSHOT.require(run["headSha"] == candidate and run["headBranch"] == BRANCH
                                 and run["event"] == "workflow_dispatch")
                SNAPSHOT.require(type(run["status"]) is str
                                 and (run["conclusion"] is None or type(run["conclusion"]) is str), "state")
                if run["status"] == "completed":
                    SNAPSHOT.require(run["conclusion"] == "success", failures.get(run["conclusion"], "state"))
                else:
                    SNAPSHOT.require(run["status"] in {"queued", "in_progress", "waiting", "requested", "pending"}
                                     and run["conclusion"] in (None, ""), "state")
                    complete = False
            if complete:
                SNAPSHOT.require(remote_head() == candidate)
                break
            remaining = deadline - time.monotonic()
            SNAPSHOT.require(attempt < 30 and remaining > 0, "timeout")
            time.sleep(min(2, remaining))
    transaction()


def run_snapshot(root=ROOT, environ=None, command=execute, report=print):
    stage = STATUS.Reporter(report)
    stage.start("prepare")
    try:
        _run_snapshot(root, environ, command, stage)
    except BaseException as error:
        stage.failure(error)
        raise
    finally:
        stage.start("cleanup")
        try:
            clean(root)
        except BaseException as error:
            stage.failure(error)
            raise
        stage.success()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["clear"]:
            clear_auth()
        else:
            SNAPSHOT.require(len(sys.argv) == 1)
            run_snapshot()
    except (Exception, KeyboardInterrupt):
        sys.exit(1)
