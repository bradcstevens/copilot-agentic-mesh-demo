#!/usr/bin/env python3.12
"""Verify the quiet command boundary using synthetic child processes only."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("private_command", ROOT / "scripts/ci-private-command.py")
WRAPPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WRAPPER)


class PrivateOutputTests(unittest.TestCase):
    def invoke(self, command, **kwargs):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = WRAPPER.run_private("authenticate", command, **kwargs)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(len(stdout.getvalue().splitlines()), 1)
        return code, stdout.getvalue()

    def test_success_discards_both_streams_and_workflow_commands(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import sys; print('::notice::PRIVATE-ENVIRONMENT'); "
            "sys.stderr.write('PRIVATE-USER\\n'); sys.stdout.buffer.write(bytes([255]))",
        ])
        self.assertEqual((code, output), (0, "authenticated: success (exit 0)\n"))

    def test_unknown_failure_publishes_no_output_or_category(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import sys; print('PRIVATE-CONNECTION'); "
            "sys.stderr.write('PRIVATE-BUSINESS-UNIT\\n'); sys.exit(7)",
        ])
        self.assertEqual((code, output), (7, "authenticated: failure (exit 7)\n"))

    def test_recognized_failure_publishes_only_allowlisted_category(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import sys; print('AADSTS700213 PRIVATE-AGENT'); "
            "sys.stderr.write('::error::PRIVATE-ORGANIZATION\\n'); sys.exit(1)",
        ])
        self.assertEqual((code, output), (
            1, "authenticated: failure (exit 1; category authentication)\n",
        ))

    def test_other_known_categories_never_echo_matched_lines(self):
        for message, category in (
            ("Forbidden PRIVATE-ENVIRONMENT", "authorization"),
            ("Connection refused PRIVATE-CONNECTION", "network"),
        ):
            with self.subTest(category=category):
                code, output = self.invoke([
                    sys.executable, "-c", f"import sys; sys.stderr.write({message!r}); sys.exit(1)",
                ])
                self.assertEqual((code, output), (
                    1, f"authenticated: failure (exit 1; category {category})\n",
                ))

    def test_large_output_in_both_pipes_is_not_published(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import sys; sys.stdout.write('PRIVATE-ENVIRONMENT'*10000); "
            "sys.stderr.write('PRIVATE-USER'*10000)",
        ])
        self.assertEqual((code, output), (0, "authenticated: success (exit 0)\n"))

    def test_unexpected_launch_error_has_no_exception_echo(self):
        with patch.object(subprocess, "run", side_effect=RuntimeError("PRIVATE-ENVIRONMENT")):
            code, output = self.invoke(["never-run"])
        self.assertEqual((code, output), (
            1, "authenticated: failure (exit 1; category internal)\n",
        ))

    def test_missing_and_empty_settings_never_start_a_command(self):
        names = (
            "POWER_PLATFORM_APP_ID", "POWER_PLATFORM_TENANT_ID",
            "POWER_PLATFORM_ENVIRONMENT_URL",
        )
        for name in names:
            for value in (None, "", "   "):
                settings = dict.fromkeys(names, "synthetic-setting")
                if value is None:
                    del settings[name]
                else:
                    settings[name] = value
                with self.subTest(name=name, value=value), \
                        patch.dict(os.environ, settings, clear=True), \
                        patch.object(subprocess, "run", side_effect=AssertionError("must not start")):
                    code, output = self.invoke(["never-run"], required=names)
                self.assertEqual((code, output), (
                    2, "authenticated: failure (exit 2; category configuration)\n",
                ))

    def test_timeout_discards_partial_output(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import sys; print('PRIVATE-ENVIRONMENT', flush=True)\nwhile True: pass",
        ], timeout=0.1)
        self.assertEqual((code, output), (
            124, "authenticated: failure (exit 124; category timeout)\n",
        ))

    def test_cleanup_runs_on_missing_tool_and_never_echoes_cleanup_failure(self):
        calls = []

        def cleanup():
            calls.append("cleaned")
            raise RuntimeError("PRIVATE-STAGING")

        code, output = self.invoke([str(ROOT / "nonexistent-private-tool-fixture")], cleanup=cleanup)
        self.assertEqual(calls, ["cleaned"])
        self.assertEqual((code, output), (
            1, "authenticated: failure (exit 1; category internal)\n",
        ))

    def test_snapshot_operation_uses_the_same_closed_output_boundary(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = WRAPPER.run_private("snapshot", [
                sys.executable, "-c",
                "import sys; print('::error::PRIVATE-ENDPOINT'); "
                "sys.stderr.write('PRIVATE-CONNECTION'); sys.exit(1)",
            ])
        self.assertEqual(code, 1)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(stdout.getvalue(), "snapshot completed: failure (exit 1)\n")

    def test_snapshot_forwards_only_complete_fixed_stage_protocol(self):
        protocol = (
            "snapshot sanitize: started\nsnapshot sanitize: failure (unknown-field)\n"
            "snapshot cleanup: started\nsnapshot cleanup: success\n"
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = WRAPPER.run_private("snapshot", [
                sys.executable, "-c",
                f"import sys; sys.stdout.write({protocol!r}); sys.stderr.write('PRIVATE'); sys.exit(1)",
            ])
        self.assertEqual((code, stderr.getvalue()), (1, ""))
        self.assertEqual(stdout.getvalue(), protocol + "snapshot completed: failure (exit 1)\n")
        success = protocol.replace("failure (unknown-field)", "success")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(subprocess, "run", return_value=(
                subprocess.CompletedProcess(["synthetic"], 0, success.encode(), b"PRIVATE")
        )), redirect_stdout(stdout), redirect_stderr(stderr):
            code = WRAPPER.run_private("snapshot", ["synthetic"])
        self.assertEqual((code, stderr.getvalue()), (0, ""))
        self.assertEqual(stdout.getvalue(), success + "snapshot completed: success (exit 0)\n")

    def test_every_snapshot_stage_category_is_admitted_without_child_output(self):
        tool = ("tool", "timeout", "tool-unavailable", "authentication", "authorization", "network", "internal")
        categories = {
            "prepare": ("configuration", "mapping", "internal"),
            "export": tool, "unpack": tool, "pack": tool,
            "archive": ("schema", "unknown-file", "type", "internal"),
            "sanitize": ("schema", "unknown-file", "unknown-field", "type", "namespace", "literal",
                         "mapping", "internal"),
            "materialize": ("mapping", "schema", "type", "internal"),
            "roundtrip": tool + ("schema", "type", "mapping", "unknown-file"),
            "source": ("repository", "schema", "internal"),
            "checks:repository": tool + ("rejected",),
            "git:prepare": tool + ("repository", "conflict"),
            "checks:export-scan": tool + ("rejected",),
            "git:push": tool + ("conflict",),
            "pr:create": tool + ("repository",), "pr:update": tool + ("repository",),
            "checks:dispatch": tool + ("head", "state", "failure", "cancelled", "skipped", "action-required", "neutral"),
            "cleanup": tool,
        }
        for stage, values in categories.items():
            for category in values:
                protocol = f"snapshot {stage}: started\nsnapshot {stage}: failure ({category})\n"
                if stage != "cleanup":
                    protocol += "snapshot cleanup: started\nsnapshot cleanup: success\n"
                stdout, stderr = io.StringIO(), io.StringIO()
                result = subprocess.CompletedProcess(["synthetic"], 1, protocol.encode(), b"PRIVATE-ERROR")
                with self.subTest(stage=stage, category=category), \
                        patch.object(subprocess, "run", return_value=result), \
                        redirect_stdout(stdout), redirect_stderr(stderr):
                    code = WRAPPER.run_private("snapshot", ["synthetic"])
                    self.assertEqual((code, stderr.getvalue()), (1, ""))
                    self.assertEqual(stdout.getvalue(), protocol + "snapshot completed: failure (exit 1)\n")

    def test_unknown_or_mixed_snapshot_protocol_fails_whole_without_echo(self):
        valid = b"snapshot export: started\nsnapshot export: failure (tool)\n"
        valid += b"snapshot cleanup: started\nsnapshot cleanup: success\n"
        for raw in [
            valid + b"PRIVATE", b"PRIVATE\n" + valid, valid.replace(b"(tool)", b"(PRIVATE)"),
            valid.replace(b"export:", b"PRIVATE:"), valid.replace(b"(tool)", b"(unknown-field)"),
            valid.replace(b"\n", b"\r\n"), valid.replace(b"\n", b"\v"),
            valid.replace(b"\n", '\x85'.encode()), valid + b"\xff",
            b"snapshot export: started\n", valid.removesuffix(b"\n"),
            valid.replace(b": started", b": started PRIVATE"), b" " + valid,
            valid * 1000, valid.replace(b"snapshot export: failure", b"snapshot unpack: failure"),
        ]:
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(raw=raw[:30]), patch.object(subprocess, "run", return_value=(
                    subprocess.CompletedProcess(["synthetic"], 1, raw, b"PRIVATE")
            )), redirect_stdout(stdout), redirect_stderr(stderr):
                code = WRAPPER.run_private("snapshot", ["synthetic"])
            self.assertEqual((code, stderr.getvalue()), (1, ""))
            self.assertEqual(stdout.getvalue(), "snapshot completed: failure (exit 1)\n")
        stdout = io.StringIO()
        with patch.object(subprocess, "run", return_value=(
                subprocess.CompletedProcess(["synthetic"], 0, valid, b"PRIVATE")
        )), redirect_stdout(stdout):
            code = WRAPPER.run_private("snapshot", ["synthetic"])
        self.assertEqual((code, stdout.getvalue()), (
            1, "snapshot completed: failure (exit 1; category internal)\n",
        ))

    def test_missing_executable_has_no_traceback_or_command_echo(self):
        code, output = self.invoke([str(ROOT / "nonexistent-private-tool-fixture")])
        self.assertEqual((code, output), (
            127, "authenticated: failure (exit 127; category tool-unavailable)\n",
        ))

    def test_signal_exit_is_preserved_without_output(self):
        code, output = self.invoke([
            sys.executable, "-c",
            "import os,signal; print('PRIVATE-USER', flush=True); os.kill(os.getpid(),signal.SIGTERM)",
        ])
        self.assertEqual((code, output), (143, "authenticated: failure (exit 143)\n"))

    def test_stdin_is_closed(self):
        code, output = self.invoke([
            sys.executable, "-c", "import sys; sys.exit(0 if sys.stdin.read()=='' else 1)",
        ])
        self.assertEqual((code, output), (0, "authenticated: success (exit 0)\n"))

    def test_cli_rejects_untrusted_labels_and_arguments_without_echo(self):
        for args in ([], ["PRIVATE-LABEL\n::notice::PRIVATE-ID"], ["check", "PRIVATE-ARGUMENT"]):
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/ci-private-command.py"), *args],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, "configuration checked: failure (exit 2; category configuration)\n")

    def test_cli_configuration_check_is_silent_except_fixed_status(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/ci-private-command.py"), "check"],
            env={**os.environ, **dict.fromkeys((
                "POWER_PLATFORM_APP_ID", "POWER_PLATFORM_TENANT_ID",
                "POWER_PLATFORM_ENVIRONMENT_URL",
            ), "PRIVATE-SETTING")},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, "configuration checked: success (exit 0)\n")

    def test_deployment_protocol_admits_only_complete_ordered_stage_pairs(self):
        prefix = (
            "deployment preflight: started\ndeployment preflight: success\n"
            "deployment materialize: started\ndeployment materialize: success\n"
            "deployment pack: started\ndeployment pack: success\n"
            "deployment roundtrip: started\ndeployment roundtrip: success\n"
            "deployment cleanup: started\ndeployment cleanup: success\n"
        )
        for raw, child_code, expected_code in (
            (prefix.encode(), 0, 0),
            ((prefix + "PRIVATE\n").encode(), 0, 1),
            (prefix.encode().replace(b"pack:", b"future:"), 0, 1),
            (prefix.encode().replace(b"\n", b"\r\n"), 0, 1),
            (prefix.encode().replace(b"pack: success", b"pack: failure (PRIVATE)"), 1, 1),
            (prefix.encode().replace(b"pack: success", b"pack: failure (tool)"), 1, 1),
            (prefix.encode().replace(b"preflight: started", b"preflight: success"), 0, 1),
            (prefix.encode().replace(b"roundtrip: started", b"pack: started"), 0, 1),
            (prefix.encode() * 100, 0, 1),
        ):
            output, error = io.StringIO(), io.StringIO()
            with self.subTest(raw=raw[:50]), patch.object(subprocess, "run", return_value=(
                    subprocess.CompletedProcess(["synthetic"], child_code, raw, b"PRIVATE")
            )), redirect_stdout(output), redirect_stderr(error):
                code = WRAPPER.run_private("deployment-pack", ["synthetic"])
            self.assertEqual((code, error.getvalue()), (expected_code, ""))
            self.assertNotIn("PRIVATE", output.getvalue())
            expected = prefix + "deployment package verified: success (exit 0)\n"
            self.assertEqual(output.getvalue(), expected if expected_code == 0 else (
                "deployment package verified: failure (exit 1"
                + ("; category internal" if not child_code else "") + ")\n"
            ))

    def test_deployment_failure_protocol_preserves_stage_without_raw_error(self):
        protocol = (
            "deployment preflight: started\ndeployment preflight: success\n"
            "deployment materialize: started\ndeployment materialize: failure (mapping)\n"
            "deployment cleanup: started\ndeployment cleanup: success\n"
        )
        output = io.StringIO()
        with patch.object(subprocess, "run", return_value=(
                subprocess.CompletedProcess(["synthetic"], 1, protocol.encode(), b"PRIVATE")
        )), redirect_stdout(output):
            code = WRAPPER.run_private("deployment-pack", ["synthetic"])
        self.assertEqual((code, output.getvalue()), (
            1, protocol + "deployment package verified: failure (exit 1)\n",
        ))

    def test_deployment_requires_all_settings_but_login_install_does_not(self):
        original = dict.fromkeys(WRAPPER.SETTINGS, "PRIVATE-SETTING")
        output = io.StringIO()
        with patch.dict(os.environ, original, clear=True), \
                patch.object(subprocess, "run", side_effect=AssertionError("must not start")), \
                redirect_stdout(output):
            code = WRAPPER.main(["deployment-check"])
        self.assertEqual((code, output.getvalue()), (
            2, "deployment inputs checked: failure (exit 2; category configuration)\n",
        ))
        output = io.StringIO()
        with patch.dict(os.environ, original, clear=True), \
                patch.object(Path, "exists", return_value=True), \
                patch.object(subprocess, "run", side_effect=AssertionError("must reuse installed pin")), \
                redirect_stdout(output):
            code = WRAPPER.main(["install"])
        self.assertEqual((code, output.getvalue()), (0, "tools installed: success (exit 0)\n"))

    def test_live_mutations_require_token_and_reject_cross_operation_or_mixed_output(self):
        for action, mutation in (("deploy", "import"), ("publish", "publish"), ("recover", "recover")):
            operation = "deployment-" + action
            stages = ("preflight", "materialize", "pack", "roundtrip", "target", mutation, "verify", "cleanup")
            protocol = "".join("deployment " + stage + ": " + state + "\n"
                               for stage in stages for state in ("started", "success"))
            for raw, expected in (
                (protocol.encode(), 0), ((protocol + "PRIVATE\n").encode(), 1),
                (protocol.replace("target:", "future:").encode(), 1),
                (protocol.replace(mutation + ":", "unknown-operation:").encode(), 1),
            ):
                output = io.StringIO()
                with patch.object(subprocess, "run", return_value=(
                    subprocess.CompletedProcess(["synthetic"], 0, raw, b"PRIVATE")
                )), redirect_stdout(output):
                    code = WRAPPER.run_private(operation, ["synthetic"])
                self.assertEqual(code, expected)
                self.assertNotIn("PRIVATE", output.getvalue())
                if expected:
                    self.assertEqual(len(output.getvalue().splitlines()), 1)
            output = io.StringIO()
            with patch.dict(os.environ, dict.fromkeys(WRAPPER.DEPLOYMENT_SETTINGS, "synthetic"), clear=True), \
                    patch.object(subprocess, "run", side_effect=AssertionError("must not start")), \
                    redirect_stdout(output):
                code = WRAPPER.main([operation])
            self.assertEqual(code, 2)


if __name__ == "__main__":
    from public_output import suite
    suite()
