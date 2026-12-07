#!/usr/bin/env python3.12
"""Exercise the private snapshot transaction with synthetic tool adapters."""

import importlib.util
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("snapshot_job", ROOT / "scripts/ci-front-door-snapshot.py")
JOB = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(JOB)


class SnapshotTransactionTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / f"snapshot-transaction-{uuid4().hex}.local"
        self.root.mkdir()
        self.head, self.tree, self.candidate = ("a" * 40, "b" * 40, "c" * 40)
        self.env = {
            "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "example/demo",
            "GITHUB_SHA": self.head, "GITHUB_TOKEN": "PRIVATE-TOKEN",
        }
        self.manifest = {"files": [{
            "input": "bots/{bot}/configuration.json", "output": "bots/front-door/configuration.json",
            "format": "json", "schema": {
                "name": {"$scalar": {"type": "string", "value": "Front Door"}}, "endpoint": {"$slot": {
                    "kind": "endpoint", "name": "fd_LogisticsAgentCardUrl",
                    "projection": "url", "path": "/card", "type": "string",
                }},
                "publishOnImport": {"$scalar": {"type": "boolean", "value": True}},
            },
        }], "archive": ["bots/{bot}/configuration.json"]}
        definition = self.root / "solutions/front-door/manifest.json"
        definition.parent.mkdir(parents=True)
        definition.write_text(json.dumps(self.manifest))
        JOB.SNAPSHOT.write_tree(self.root / JOB.SOURCE, JOB.SNAPSHOT.source_tree(self.manifest))
        self.raw = {"bots/private_bot/configuration.json":
                    b'{"name":"Front Door","endpoint":"https://runtime.example.test/card","publishOnImport":true}'}
        self.calls, self.remote, self.opened, self.creations = [], None, False, 0
        self.failure, self.changed, self.dispatched = None, True, False
        self.type_drift = False
        self.checks = {"headBranch": JOB.BRANCH, "status": "completed", "conclusion": "success"}

    def tearDown(self):
        shutil.rmtree(self.root)

    def zipped(self, path, files):
        with zipfile.ZipFile(path, "w") as archive:
            for name, value in files.items():
                archive.writestr(name, value)

    def command(self, args, *, cwd, env, allow):
        self.calls.append(args)
        self.assertEqual(cwd, self.root)
        self.assertEqual(env["GH_TOKEN"], "PRIVATE-TOKEN")
        if args[0].endswith("/pac"):
            operation = args[2]
            if self.failure == operation:
                raise JOB.SNAPSHOT.BoundaryError("PRIVATE-TOOL-ERROR")
            if operation == "export":
                self.zipped(Path(args[args.index("--path") + 1]), self.raw)
            elif operation == "unpack":
                destination = Path(args[args.index("--folder") + 1])
                with zipfile.ZipFile(args[args.index("--zipfile") + 1]) as archive:
                    JOB.SNAPSHOT.write_tree(destination, {name: archive.read(name) for name in archive.namelist()})
            elif operation == "pack":
                files = JOB.SNAPSHOT.read_tree(Path(args[args.index("--folder") + 1]))
                if self.type_drift:
                    name = "bots/private_bot/configuration.json"
                    changed = json.loads(files[name])
                    changed["publishOnImport"] = 1
                    files[name] = json.dumps(changed).encode()
                self.zipped(Path(args[args.index("--zipfile") + 1]), files)
            else:
                self.fail("unexpected PAC command")
            return 0, b"PRIVATE-TOOL-OUTPUT"
        if args[0] == "git":
            operation = args[1]
            if operation == "rev-parse":
                if args[2] == "--is-shallow-repository":
                    return 0, b"true"
                return 0, (self.tree if args[2].endswith("^{tree}") else
                           self.remote if args[2] == "FETCH_HEAD" else self.head).encode()
            if operation == "remote":
                return 0, b"https://github.com/" + b"example/demo"
            if operation == "diff":
                if "--quiet" in args:
                    return int(self.changed), b""
                return 0, (JOB.SOURCE + "/bots/front-door/configuration.json\n").encode()
            if operation == "ls-remote":
                return 0, (self.remote + '\x09refs/heads/' + JOB.BRANCH).encode() if self.remote else b""
            if operation == "merge-base":
                return 0, self.head.encode()
            if operation == "write-tree":
                return 0, self.tree.encode()
            if operation == "commit-tree":
                return 0, self.candidate.encode()
            if operation == "archive":
                import io
                import tarfile
                value = io.BytesIO()
                with tarfile.open(fileobj=value, mode="w"):
                    pass
                return 0, value.getvalue()
            if operation == "push":
                source = JOB.SNAPSHOT.read_tree(self.root / JOB.SOURCE)
                self.assertNotIn(b"runtime.example.test", b"".join(source.values()))
                self.assertNotIn(b"private_bot", b"".join(source.values()))
                self.remote = self.candidate
            else:
                self.assertIn(operation, {"add", "fetch"})
            return 0, b"PRIVATE-GIT-OUTPUT"
        if args[0] == "gh":
            if args[1:3] == ["pr", "list"]:
                return 0, json.dumps([{
                    "number": 1, "headRefOid": self.remote, "baseRefName": "main",
                }] if self.opened else []).encode()
            if args[1:3] == ["pr", "create"]:
                if self.failure == "pr":
                    raise JOB.SNAPSHOT.BoundaryError("PRIVATE-PR-ERROR")
                self.creations += 1
                self.opened = True
            elif args[1:3] == ["workflow", "run"]:
                self.assertTrue(self.opened)
                self.assertEqual(self.remote, self.candidate)
                self.dispatched = True
            elif args[1:3] == ["run", "list"]:
                run = {
                    "headSha": self.head if self.failure == "checks-head" else self.candidate,
                    "event": "workflow_dispatch",
                    **self.checks,
                }
                fields = args[args.index("--json") + 1].split(",")
                return 0, json.dumps([{field: run[field] for field in fields}]).encode()
            else:
                self.assertEqual(args[1:3], ["pr", "edit"])
            return 0, b"PRIVATE-GITHUB-OUTPUT"
        script = Path(args[1]).name
        self.assertIn(script, {"check-repo.py", "check-public-export.py"})
        if self.failure == script:
            raise JOB.SNAPSHOT.BoundaryError("PRIVATE-CHECK-ERROR")
        return 0, b"PRIVATE-CHECK-OUTPUT"

    def run_job(self):
        JOB.run_snapshot(self.root, self.env, self.command)

    def test_cleanup_preserves_local_operator_auth_but_clears_runner_auth(self):
        for platform, expected in (("darwin", 0), ("linux", 1)):
            private = self.root / JOB.PRIVATE
            private.mkdir()
            (private / "private-input").write_bytes(b"private")
            calls = []
            with patch.object(JOB.sys, "platform", platform):
                JOB.clear_auth(self.root, lambda args, **kwargs: calls.append(args))
            self.assertFalse(private.exists())
            self.assertEqual(len(calls), expected)
            if expected:
                self.assertEqual(calls[0][1:], ["auth", "clear"])

    def test_complete_transaction_publishes_only_source_then_dispatches_exact_head(self):
        self.run_job()
        self.assertEqual(self.creations, 1)
        self.assertTrue(self.dispatched)
        self.assertFalse((self.root / JOB.PRIVATE).exists())
        self.run_job()
        self.assertEqual(self.creations, 1)
        self.assertEqual(sum(call[:2] == ["git", "commit-tree"] for call in self.calls), 1)

    def test_unchanged_snapshot_is_a_noop(self):
        self.changed = False
        self.run_job()
        self.assertFalse(any(call[0] == "gh" or call[:2] == ["git", "push"] for call in self.calls))
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_export_unpack_pack_and_validation_failures_never_publish(self):
        for failure in ("export", "unpack", "pack", "check-repo.py", "check-public-export.py"):
            self.failure, self.calls = failure, []
            with self.subTest(failure=failure), self.assertRaises(JOB.SNAPSHOT.BoundaryError):
                self.run_job()
            self.assertFalse(any(call[:2] == ["git", "push"] or call[0] == "gh" and call[1:3] == ["pr", "create"]
                                 for call in self.calls))
            self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_unknown_export_schema_never_reaches_git(self):
        self.raw["bots/private_bot/configuration.json"] = b'{"futureEndpoint":"PRIVATE"}'
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            self.run_job()
        self.assertFalse(any(call[:2] == ["git", "add"] for call in self.calls))
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_round_trip_type_drift_never_reaches_git(self):
        self.type_drift = True
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            self.run_job()
        self.assertFalse(any(call[:2] == ["git", "add"] for call in self.calls))
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_failed_stage_reports_only_fixed_category_and_cleanup(self):
        events = []
        self.failure = "export"
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            JOB.run_snapshot(self.root, self.env, self.command, report=events.append)
        self.assertEqual(events, [
            "snapshot prepare: started", "snapshot prepare: success",
            "snapshot export: started", "snapshot export: failure (tool)",
            "snapshot cleanup: started", "snapshot cleanup: success",
        ])
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_command_failures_are_attributed_to_the_current_stage(self):
        for operation, stage, category in [
            ("unpack", "unpack", "tool"), ("pack", "pack", "tool"),
            ("check-repo.py", "checks:repository", "rejected"),
            ("check-public-export.py", "checks:export-scan", "rejected"),
            ("pr", "pr:create", "repository"), ("checks-head", "checks:dispatch", "head"),
        ]:
            self.failure, self.calls, self.remote, self.opened = operation, [], None, False
            events = []
            with self.subTest(operation=operation), self.assertRaises(JOB.SNAPSHOT.BoundaryError):
                JOB.run_snapshot(self.root, self.env, self.command, report=events.append)
            self.assertEqual([line for line in events if ": failure " in line], [
                f"snapshot {stage}: failure ({category})",
            ])
            self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])

    def test_cleanup_failure_reports_no_private_path_and_never_follows_links(self):
        recovery = self.root / "private-recovery"
        recovery.mkdir()
        marker = recovery / "marker"
        marker.write_text("PRIVATE")
        (self.root / JOB.PRIVATE).symlink_to(recovery, target_is_directory=True)
        events = []
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            JOB.run_snapshot(self.root, self.env, self.command, report=events.append)
        self.assertEqual(events, [
            "snapshot prepare: started", "snapshot prepare: failure (configuration)",
            "snapshot cleanup: started", "snapshot cleanup: failure (internal)",
        ])
        self.assertEqual(marker.read_text(), "PRIVATE")

    def test_unrecognized_exception_category_never_reaches_status_output(self):
        class PrivateError(RuntimeError):
            category = "PRIVATE-IDENTITY"

        def broken(args, **kwargs):
            if args[0].endswith("/pac") and args[2] == "export":
                raise PrivateError("PRIVATE-ENDPOINT")
            return self.command(args, **kwargs)

        events = []
        with self.assertRaises(PrivateError):
            JOB.run_snapshot(self.root, self.env, broken, report=events.append)
        self.assertEqual(events, [
            "snapshot prepare: started", "snapshot prepare: success",
            "snapshot export: started", "snapshot export: failure (internal)",
            "snapshot cleanup: started", "snapshot cleanup: success",
        ])

    def test_pr_failure_retry_reuses_validated_branch_without_duplicate_pr(self):
        self.failure = "pr"
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            self.run_job()
        self.assertEqual(self.remote, self.candidate)
        self.assertFalse(self.dispatched)
        self.assertFalse((self.root / JOB.PRIVATE).exists())
        self.failure = None
        self.run_job()
        self.assertEqual(self.creations, 1)
        self.assertTrue(self.dispatched)

    def test_wrong_checks_head_is_not_reported_as_success(self):
        self.failure = "checks-head"
        with self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            self.run_job()
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def reject_checks_state(self, status, conclusion, category):
        self.calls, self.remote, self.opened, self.creations = [], None, False, 0
        self.checks.update(status=status, conclusion=conclusion)
        events, queries, clock = [], [], [0.0]

        def observed(args, **kwargs):
            if args[:3] == ["gh", "run", "list"]:
                queries.append(args)
            return self.command(args, **kwargs)

        def pause(seconds):
            clock[0] += seconds

        with patch("time.monotonic", side_effect=lambda: clock[0]), patch("time.sleep", side_effect=pause), \
                self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            JOB.run_snapshot(self.root, self.env, observed, report=events.append)
        for query in queries:
            self.assertEqual(set(query[query.index("--json") + 1].split(",")), {
                "headSha", "headBranch", "event", "status", "conclusion",
            })
        self.assertEqual([line for line in events if ": failure " in line], [
            f"snapshot checks:dispatch: failure ({category})",
        ])
        self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])
        self.assertEqual(sum(call[:3] == ["gh", "workflow", "run"] for call in self.calls), 1)
        self.assertEqual(self.creations, 1)
        self.assertFalse((self.root / JOB.PRIVATE).exists())
        return clock[0], len(queries)

    def test_completed_failed_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "failure", "failure"), (0, 1))

    def test_completed_cancelled_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "cancelled", "cancelled"), (0, 1))

    def test_completed_skipped_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "skipped", "skipped"), (0, 1))

    def test_completed_timed_out_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "timed_out", "timeout"), (0, 1))

    def test_completed_action_required_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "action_required", "action-required"), (0, 1))

    def test_completed_neutral_checks_are_not_accepted(self):
        self.assertEqual(self.reject_checks_state("completed", "neutral", "neutral"), (0, 1))

    def test_in_progress_checks_past_the_bound_report_timeout(self):
        self.assertEqual(self.reject_checks_state("in_progress", None, "timeout"), (60, 30))

    def test_queued_checks_past_the_bound_report_timeout(self):
        self.assertEqual(self.reject_checks_state("queued", "", "timeout"), (60, 30))

    def test_completed_success_on_another_branch_is_rejected(self):
        self.checks["headBranch"] = "PRIVATE-BRANCH"
        self.assertEqual(self.reject_checks_state("completed", "success", "head"), (0, 1))

    def test_unknown_or_inconsistent_check_states_fail_without_waiting(self):
        for status, conclusion in [
            ("PRIVATE-STATUS", None), ("completed", "PRIVATE-CONCLUSION"), ("completed", None),
            ("in_progress", "success"), (True, "success"), ([], "success"), ("completed", {}),
        ]:
            with self.subTest(status=status, conclusion=conclusion):
                self.assertEqual(self.reject_checks_state(status, conclusion, "state"), (0, 1))

    def test_active_checks_must_complete_successfully_within_the_existing_bound(self):
        for status in ("queued", "in_progress", "waiting", "requested", "pending"):
            for conclusion in (None, ""):
                self.calls, self.remote, self.opened = [], None, False
                queries, clock, events = [], [0.0], []

                def completing(args, **kwargs):
                    if args[:3] == ["gh", "run", "list"]:
                        queries.append(args)
                        self.checks.update(
                            status=status if len(queries) == 1 else "completed",
                            conclusion=conclusion if len(queries) == 1 else "success",
                        )
                    return self.command(args, **kwargs)

                def pause(seconds):
                    clock[0] += seconds

                with self.subTest(status=status, conclusion=conclusion), \
                        patch("time.monotonic", side_effect=lambda: clock[0]), patch("time.sleep", side_effect=pause):
                    JOB.run_snapshot(self.root, self.env, completing, report=events.append)
                self.assertEqual((len(queries), clock[0]), (2, 2))
                self.assertEqual(sum(call[:3] == ["gh", "workflow", "run"] for call in self.calls), 1)
                self.assertIn("snapshot checks:dispatch: success", events)
                self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])

    def test_checks_wait_for_appearance_without_dispatching_again(self):
        queries, clock, waits, events = [], [0.0], [], []

        def eventually_visible(args, **kwargs):
            if args[:3] == ["gh", "run", "list"]:
                queries.append(args)
                if len(queries) <= 2:
                    return 0, b"[]"
            return self.command(args, **kwargs)

        def pause(seconds):
            waits.append(seconds)
            clock[0] += seconds

        with patch("time.monotonic", side_effect=lambda: clock[0]), patch("time.sleep", side_effect=pause):
            JOB.run_snapshot(self.root, self.env, eventually_visible, report=events.append)
        self.assertEqual(len(queries), 3)
        self.assertEqual(waits, [2, 2])
        self.assertEqual(sum(call[:3] == ["gh", "workflow", "run"] for call in self.calls), 1)
        self.assertEqual(self.creations, 1)
        self.assertIn("snapshot checks:dispatch: success", events)
        self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])

    def test_checks_appearance_timeout_is_bounded_and_data_free(self):
        queries, clock, events = [], [0.0], []

        def absent(args, **kwargs):
            if args[:3] == ["gh", "run", "list"]:
                queries.append(args)
                return 0, b"[]"
            return self.command(args, **kwargs)

        def pause(seconds):
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 2)
            clock[0] += seconds

        with patch("time.monotonic", side_effect=lambda: clock[0]), patch("time.sleep", side_effect=pause), \
                self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            JOB.run_snapshot(self.root, self.env, absent, report=events.append)
        self.assertEqual(clock[0], 60)
        self.assertLessEqual(len(queries), 31)
        self.assertEqual(sum(call[:3] == ["gh", "workflow", "run"] for call in self.calls), 1)
        self.assertEqual([line for line in events if ": failure " in line], [
            "snapshot checks:dispatch: failure (timeout)",
        ])
        self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])
        self.assertFalse((self.root / JOB.PRIVATE).exists())

    def test_checks_appearance_retries_only_empty_valid_lists(self):
        for value in (None, {}, [1], [{"headSha": self.candidate, "event": "push"}],
                      [{"headSha": self.candidate, "event": "workflow_dispatch", "future": "PRIVATE"}]):
            self.calls, self.remote, self.opened = [], None, False
            queries, clock, events = [], [0.0], []

            def invalid(args, **kwargs):
                if args[:3] == ["gh", "run", "list"]:
                    queries.append(args)
                    return 0, b"[]" if len(queries) == 1 else json.dumps(value).encode()
                return self.command(args, **kwargs)

            def pause(seconds):
                clock[0] += seconds

            with self.subTest(value=value), patch("time.monotonic", side_effect=lambda: clock[0]), \
                    patch("time.sleep", side_effect=pause), self.assertRaises(JOB.SNAPSHOT.BoundaryError):
                JOB.run_snapshot(self.root, self.env, invalid, report=events.append)
            self.assertEqual(len(queries), 2)
            self.assertEqual(clock[0], 2)
            self.assertEqual([line for line in events if ": failure " in line], [
                "snapshot checks:dispatch: failure (head)",
            ])
            self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])

    def test_checks_appearance_rechecks_branch_head_between_reads(self):
        queries, clock, events = [], [0.0], []

        def moved(args, **kwargs):
            if args[:3] == ["gh", "run", "list"]:
                queries.append(args)
                self.remote = self.head
                return 0, b"[]"
            return self.command(args, **kwargs)

        def pause(seconds):
            clock[0] += seconds

        with patch("time.monotonic", side_effect=lambda: clock[0]), patch("time.sleep", side_effect=pause), \
                self.assertRaises(JOB.SNAPSHOT.BoundaryError):
            JOB.run_snapshot(self.root, self.env, moved, report=events.append)
        self.assertEqual(len(queries), 1)
        self.assertEqual(clock[0], 2)
        self.assertEqual([line for line in events if ": failure " in line], [
            "snapshot checks:dispatch: failure (head)",
        ])
        self.assertEqual(events[-2:], ["snapshot cleanup: started", "snapshot cleanup: success"])

    def test_non_main_execution_and_missing_token_never_start_tools(self):
        for key, value in [("GITHUB_REF", "refs/heads/topic"), ("GITHUB_TOKEN", ""),
                           ("GITHUB_EVENT_NAME", "pull_request")]:
            env = {**self.env, key: value}
            with self.subTest(key=key), self.assertRaises(JOB.SNAPSHOT.BoundaryError):
                JOB.run_snapshot(self.root, env, self.command)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    from public_output import suite
    suite()
