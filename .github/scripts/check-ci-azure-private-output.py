#!/usr/bin/env python3.12
"""Exercise the Azure publication boundary with synthetic tool output."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import types
import unittest
from unittest.mock import patch
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AzurePrivacyTests(unittest.TestCase):
    def test_upload_uses_the_reviewed_pinned_download(self):
        azure = load("azure_upload_url", "ci-azure-command.py")
        expected = ("https://" + ".".join(("raw", "githubusercontent", "com"))
                    + "/actions/upload-artifact/"
                    "ea165f8d65b6e75b5404" + "49e92b4886f43607fa02/dist/upload/index.js")
        with patch.dict(os.environ, {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1"}), \
                patch.object(azure, "download") as download, patch.object(azure, "run"):
            azure.upload("upload-smoke")
        download.assert_called_once_with(expected, azure.PRIVATE / "upload.cjs")

    def test_recording_runner_captures_successful_azd_output(self):
        cleanup = load("azure_cleanup", "ci-cleanup.py")
        secret = "sentinel-" + "-".join(("aaaaaaaa",) * 4)
        endpoint = "https://" + "sentinel-resource.example.invalid"
        observed = []

        def fake(args, **kwargs):
            observed.append(kwargs)
            if not kwargs.get("capture_output"):
                print(secret)
                print(endpoint, file=sys.stderr)
            return subprocess.CompletedProcess(args, 0, secret, endpoint)

        output, errors = io.StringIO(), io.StringIO()
        with patch.object(cleanup.subprocess, "run", fake), redirect_stdout(output), redirect_stderr(errors):
            cleanup.command(["azd", "down", "-e", "synthetic"], status=cleanup.CleanupStatus())
        self.assertEqual(output.getvalue() + errors.getvalue(), "")
        self.assertTrue(observed[0]["capture_output"])

    def test_azure_operations_never_publish_child_output(self):
        azure = load("azure_quiet", "ci-azure-command.py")
        sentinel = (
            "-".join(("aaaaaaaa", "bbbb", "cccc", "dddd", "eeeeeeeeeeee"))
            + " https://" + "private-resource.example.invalid"
            + " private@" + "tenant.example.invalid"
            + "\n::error::UNKNOWN_FUTURE_PRIVATE_FORM\n"
        )
        scratch = ROOT / f"azure-quiet-{uuid4().hex[:12]}.local"
        scratch.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch))
        env = {
            "AZURE_CLIENT_ID": "synthetic-client", "AZURE_TENANT_ID": "synthetic-tenant",
            "AZURE_SUBSCRIPTION_ID": "synthetic-subscription", "AZURE_LOCATION": "eastus2",
            "AZURE_ENV_NAME": "ci-123-run", "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "1", "GITHUB_STEP_SUMMARY": str(scratch / "summary"),
            "AZURE_AI_MODEL_CAPACITY": "20",
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.invalid/oidc",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "synthetic-token",
        }

        def fake(args, **kwargs):
            if args[:2] == ["azd", "up"]:
                self.assertGreaterEqual(kwargs["timeout"], 3600)
            for stream in ("stdout", "stderr"):
                if kwargs[stream] is None:
                    print(sentinel, file=sys.stdout if stream == "stdout" else sys.stderr)
                else:
                    kwargs[stream].write(sentinel.encode())
            for key in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_STATE"):
                self.assertTrue(Path(kwargs["env"][key]).is_file())
                Path(kwargs["env"][key]).write_text(sentinel)
            return subprocess.CompletedProcess(args, returncode)

        with patch.object(azure, "PRIVATE", scratch / "private"), patch.dict(os.environ, env):
            for operation in (
                    "authenticate", "initialize", "context", "deploy", "destroy",
                    "provisioning", "diagnostics", "publish-smoke", "publish-cleanup",
                    "upload-smoke", "upload-pre", "upload-failure"):
                for returncode in (0, 1):
                    if operation == "deploy":
                        (scratch / "private/smoke-checks.log").write_text("initial-smoke-placeholder")
                    output, errors = io.StringIO(), io.StringIO()
                    with patch.object(azure.subprocess, "run", fake), \
                            patch.object(azure, "download"), \
                            patch.object(azure.urllib.request, "urlopen") as request, \
                            redirect_stdout(output), redirect_stderr(errors):
                        request.return_value.__enter__.return_value.read.return_value = b'{"value":"synthetic.token"}'
                        result = azure.main([operation])
                    public = output.getvalue() + errors.getvalue()
                    if (scratch / "summary").exists():
                        public += (scratch / "summary").read_text()
                    self.assertNotIn(sentinel.strip(), public)
                    for value in (sentinel.split()[0], "private-resource", "private@", "UNKNOWN_FUTURE"):
                        self.assertNotIn(value, public)
                    self.assertEqual(result, 0 if operation == "provisioning" else returncode)
                    if operation == "deploy":
                        self.assertNotIn("initial-smoke-placeholder", (scratch / "private/smoke-checks.log").read_text())
                    self.assertRegex(output.getvalue(), r"^azure [a-z-]+: (success|failure) \(exit [0-9]+")

    def test_diagnostic_failure_stderr_is_private(self):
        reader = load("azure_read", "ci-diagnostic-read.py")
        scratch = ROOT / f"azure-read-{uuid4().hex[:12]}.local"
        scratch.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch))
        previous = Path.cwd()
        try:
            os.chdir(scratch)
            output, errors = io.StringIO(), io.StringIO()
            with redirect_stdout(output), redirect_stderr(errors):
                reader.failure_stderr(b"PRIVATE_SENTINEL" * 1000)
            self.assertEqual(output.getvalue() + errors.getvalue(), "")
            self.assertEqual((scratch / "ci-private/diagnostic-stderr.log").stat().st_size, 2048)
        finally:
            os.chdir(previous)

    def test_summary_rejects_unknown_outcomes_whole(self):
        azure = load("azure_summary", "ci-azure-command.py")
        scratch = ROOT / f"azure-summary-{uuid4().hex[:12]}.local"
        scratch.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch))
        env = {name: "success" for name in (
            "CLEANUP_RESULT", "PROVISIONING_RESULT", "CAPTURE_RESULT",
            "CAPTURE_UPLOAD_RESULT", "REDACTION_RESULT",
        )}
        env["GITHUB_STEP_SUMMARY"] = str(scratch / "summary")
        for value in ("failure", "future-private-endpoint.example.invalid"):
            env["CAPTURE_RESULT"] = value
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, env), redirect_stdout(output), redirect_stderr(errors):
                result = azure.main(["report"])
            self.assertNotEqual(result, 0)
            self.assertNotIn("future-private", output.getvalue() + errors.getvalue())
            if (scratch / "summary").exists():
                self.assertNotIn("future-private", (scratch / "summary").read_text())

    def test_capacity_is_read_privately_before_publication(self):
        azure = load("azure_capacity", "ci-azure-command.py")
        scratch = ROOT / f"azure-capacity-{uuid4().hex[:12]}.local"
        scratch.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch))
        env = {
            "AZURE_CLIENT_ID": "synthetic-client", "AZURE_TENANT_ID": "synthetic-tenant",
            "AZURE_SUBSCRIPTION_ID": "synthetic-subscription", "AZURE_LOCATION": "eastus2",
            "GITHUB_RUN_ID": "123", "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_EVENT_PATH": str(scratch / "event"), "GITHUB_ENV": str(scratch / "environment"),
        }
        for value, expected in ((None, 0), ("20", 0), ("100", 0), ("", 2),
                                ("https://" + "private-capacity.example.invalid", 2),
                                ({"future": "private-capacity"}, 2)):
            inputs = {} if value is None else {"model_capacity": value}
            (scratch / "event").write_text(json.dumps({"inputs": inputs}))
            (scratch / "environment").unlink(missing_ok=True)
            output, errors = io.StringIO(), io.StringIO()
            with patch.object(azure, "PRIVATE", scratch / "private"), patch.dict(os.environ, env), \
                    redirect_stdout(output), redirect_stderr(errors):
                result = azure.main(["prepare"])
            self.assertEqual(result, expected)
            self.assertNotIn("private-capacity", output.getvalue() + errors.getvalue())
            if expected == 0:
                capacity = "20" if value is None else value
                self.assertEqual((scratch / "environment").read_text(), f"AZURE_AI_MODEL_CAPACITY={capacity}\n")
            else:
                self.assertFalse((scratch / "environment").exists())

    def test_pinned_installer_uses_the_release_archive_schema(self):
        azure = load("azure_install", "ci-azure-command.py")
        scratch = ROOT / f"azure-install-{uuid4().hex[:12]}.local"
        scratch.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch))

        def download(url, destination):
            self.assertEqual(
                url, "https://github.com/Azure/azure-dev/releases/download/azure-dev-cli_1.33.0/azd-linux-amd64.tar.gz",
            )
            payload = b"synthetic executable"
            with tarfile.open(destination, "w:gz") as archive:
                member = tarfile.TarInfo("azd-linux-amd64")
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
                archive.addfile(tarfile.TarInfo("NOTICE.txt"), io.BytesIO(b""))

        output, errors = io.StringIO(), io.StringIO()
        with patch.object(azure, "PRIVATE", scratch / "private"), \
                patch.object(azure, "download", download), \
                redirect_stdout(output), redirect_stderr(errors):
            result = azure.main(["install"])
        self.assertEqual(result, 0)
        self.assertEqual((scratch / "private/bin/azd").read_bytes(), b"synthetic executable")
        self.assertEqual(errors.getvalue(), "")

    def test_workflow_filter_checks_secretless_azure_paths(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location("azure_rules", ROOT / ".github/scripts/workflow_rules.py")
        rules = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rules)
        for command in ("az account show", "azd auth login --no-prompt", "python3 scripts/ci-diagnostics.py"):
            workflow = "permissions: {}\njobs:\n  renamed:\n    steps:\n      - run: " + command + "\n"
            self.assertTrue(any("[workflow-output]" in message for _, message in rules.workflow_findings(workflow)))


def prove_reversions():
    original_load = load
    mutations = (
        ("recording-runner", "ci-cleanup.py",
         "capture_output=True, text=True, timeout=timeout, check=False, env=env,",
         "text=True, timeout=timeout, check=False, env=env,",
         "test_recording_runner_captures_successful_azd_output"),
        ("diagnostic-stderr", "ci-diagnostic-read.py",
         'with (private / "diagnostic-stderr.log").open("ab") as capture:\n        capture.write(chunk)',
         'sys.stderr.write(chunk.decode("utf-8", errors="ignore"))',
         "test_diagnostic_failure_stderr_is_private"),
        ("quiet-wrapper", "ci-azure-command.py",
         "stdout=stdout, stderr=stderr,", "stdout=None, stderr=None,",
         "test_azure_operations_never_publish_child_output"),
    )
    for label, filename, before, after, test in mutations:
        def reverted(name, requested):
            if requested != filename:
                return original_load(name, requested)
            path = ROOT / "scripts" / filename
            source = path.read_text()
            if before not in source:
                raise AssertionError("Reversion hunk is no longer present.")
            module = types.ModuleType(name)
            module.__file__ = str(path)
            module.sys = sys
            exec(compile(source.replace(before, after, 1), str(path), "exec"), module.__dict__)
            return module

        with patch.dict(globals(), {"load": reverted}):
            result = unittest.TextTestRunner(stream=io.StringIO()).run(
                unittest.TestSuite([AzurePrivacyTests(test)]),
            )
        if result.wasSuccessful() or result.errors or len(result.failures) != 1:
            raise AssertionError("Source reversion did not produce the expected privacy assertion.")
        print(f"source-reversion {label}: rejected (privacy assertion)")


if __name__ == "__main__":
    if sys.argv[1:] == ["--prove-source-reversions"]:
        prove_reversions()
    else:
        unittest.main()
