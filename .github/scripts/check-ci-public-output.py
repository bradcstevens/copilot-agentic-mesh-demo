#!/usr/bin/env python3.12
"""Exercise public command seams without publishing failed assertions."""

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from urllib.parse import quote
from uuid import uuid4
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def sentinels():
    return {
        "private GUID": "-".join(("eeeeeeee", "bbbb", "cccc", "dddd", "eeeeeeeeeeee")),
        "account address": "@".join(("output-sentinel", "example.invalid")),
        "tenant account domain": ".".join(("output-sentinel", "onmicrosoft", "com")),
        "deployment hostname": ".".join(("output-sentinel", "services", "ai", "azure", "com")),
        "digest-like material": hashlib.sha256(b"synthetic-output-sentinel").hexdigest(),
    }


def representations(value):
    return (
        value,
        quote(value, safe="").replace(".", "%2E").replace("-", "%2D"),
        "".join(f"&#{ord(character)};" for character in value),
        "".join("\\u" + f"{ord(character):04x}" for character in value),
        base64.b64encode(value.encode()).decode(),
        quote(base64.b64encode(value.encode()).decode(), safe=""),
    )


class PublicOutputTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / f"public-output-{uuid4().hex}.local"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(ROOT / ".github/scripts", self.root / ".github/scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.git("init", "--quiet")
        self.git("remote", "add", "origin", "https://example.invalid/synthetic-source")

    def git(self, *args):
        subprocess.run(["git", "-c", "init.templateDir=", *args], cwd=self.root,
                       capture_output=True, check=True)

    def invoke(self, script, *args):
        summary = self.root / "summary"
        result = subprocess.run(
            [sys.executable, ".github/scripts/" + script, *args], cwd=self.root,
            env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
            capture_output=True, timeout=120,
        )
        output = result.stdout + result.stderr
        if summary.exists():
            output += summary.read_bytes()
        for value in sentinels().values():
            for encoded in representations(value):
                self.assertNotIn(encoded.encode(), output)
        return result, output.decode(errors="replace")

    def test_repository_findings_keep_categories_and_locations_not_values(self):
        for category, value in sentinels().items():
            if category == "digest-like material":
                continue
            for encoded in representations(value):
                with self.subTest(category=category):
                    (self.root / "probe.txt").write_text(value + " " + encoded + "\n")
                    self.git("add", "probe.txt")
                    result, output = self.invoke("check-repo.py")
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(category, output)
                    self.assertIn("probe.txt:1", output)

    def test_repository_configuration_never_echoes_a_name_fingerprint(self):
        digest = sentinels()["digest-like material"]
        self.git("config", "checkrepo.forbiddenNameHash", "invalid:" + digest)
        result, output = self.invoke("check-repo.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("configuration", output)
        self.assertIn(".git/config:1", output)

    def test_registered_check_under_an_alternate_filename_cannot_run_raw_compilation(self):
        workflows = self.root / ".github/workflows"
        workflows.mkdir()
        path = workflows / "alternate-checks.yml"
        path.write_text(
            "permissions: {}\njobs:\n  compile:\n    runs-on: ubuntu-latest\n"
            "    permissions:\n      contents: read\n    steps:\n"
            "      - run: python3.12 -m compileall -q src scripts\n"
        )
        (self.root / ".github/workflow-registry.json").write_text(json.dumps({
            ".github/workflows/alternate-checks.yml": {"compile": "quiet-check"},
        }))
        self.git("add", ".github/workflows", ".github/workflow-registry.json")
        result, output = self.invoke("check-repo.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("[workflow-output]", output)
        self.assertIn(".github/workflows/alternate-checks.yml:8", output)

    def test_docker_findings_never_quote_unreviewed_source_paths(self):
        context = self.root / "src/mcp-server"
        context.mkdir(parents=True)
        (context / ".dockerignore").write_text("*\n")
        for value in [*sentinels().values(), "unknown-future-private-value"]:
            for encoded in representations(value):
                (context / "Dockerfile").write_text(f"COPY '{encoded}' /app/\n")
                self.git("add", "src")
                result, output = self.invoke("check-repo.py")
                self.assertEqual(result.returncode, 1)
                self.assertIn("[dockerignore]", output)
                self.assertIn("src/mcp-server/Dockerfile:1", output)
                self.assertNotIn(encoded, output)

    def test_export_findings_keep_categories_and_locations_not_values(self):
        exported = self.root / "export"
        exported.mkdir()
        for category, value in sentinels().items():
            for encoded in representations(value):
                with self.subTest(category=category):
                    (exported / "probe.txt").write_text(value + " " + encoded + "\n")
                    result, output = self.invoke(
                        "check-public-export.py", "--allow-missing-name-config", str(exported),
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(category, output)
                    self.assertIn("probe.txt:1", output)

    def test_export_help_keeps_its_successful_exit_without_an_operator_path(self):
        result, output = self.invoke("check-public-export.py", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertIn("usage: check-public-export", output)
        self.assertNotIn(str(self.root), output)

    def test_export_command_applies_public_primary_reference_policy(self):
        for text, expected in (
            ("https://github.com/" + "synthetic-private/record\n", 1),
            ("Public issue " + "#" + "58\n", 0),
        ):
            (self.root / "README.md").write_text(text)
            self.git("add", "README.md")
            self.git("-c", "user.name=Synthetic", "-c",
                     "user.email=" + "@".join(("synthetic", "example.invalid")),
                     "commit", "--quiet", "-m", "Synthetic public archive")
            result, output = self.invoke("check-public-command.py", "export")
            self.assertEqual(result.returncode, expected)
            self.assertEqual(result.stderr, b"")
            self.assertIn("export: " + ("failure" if expected else "success"), output)
            if expected:
                self.assertIn("unreviewed repository reference at README.md:1", output)
            self.assertFalse((self.root / ".ci-public-export").exists())

    def test_export_command_preserves_character_locations_without_values(self):
        private = sentinels()["tenant account domain"]
        for path, label in (
            ("README.md", "README.md"), ("future-" + private + ".txt", "<redacted path>"),
        ):
            target = self.root / path
            target.write_text("Synthetic input\n" + chr(0x202E) + private + "\n")
            self.git("add", "--", path)
            self.git("-c", "user.name=Synthetic", "-c",
                     "user.email=" + "@".join(("synthetic", "example.invalid")),
                     "commit", "--quiet", "-m", "Synthetic character boundary")
            result, output = self.invoke("check-public-command.py", "export")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr, b"")
            for view in ("raw", "decoded"):
                self.assertIn(
                    "disallowed text character U+202E (" + view + ") at " + label + ":2\n",
                    output,
                )
            self.assertNotIn(chr(0x202E), output)
            self.git("rm", "--quiet", "--", path)

    def test_unknown_paths_and_arguments_never_become_public_text(self):
        value = sentinels()["tenant account domain"]
        exported = self.root / "export"
        exported.mkdir()
        for encoded in representations(value):
            name = "future-" + encoded.replace("/", "_") + ".txt"
            path = self.root / name
            path.write_text(sentinels()["private GUID"] + "\n")
            self.git("add", "--", name)
            result, output = self.invoke("check-repo.py")
            self.assertEqual(result.returncode, 1)
            self.assertIn("<redacted path>:1", output)
            self.git("rm", "--force", "--quiet", "--", name)
            result, output = self.invoke("check-public-export.py", str(exported), "--" + encoded)
            self.assertNotEqual(result.returncode, 0)

    def test_selftest_corpus_errors_never_publish_fixture_values(self):
        shutil.copytree(ROOT / ".github/fixtures", self.root / ".github/fixtures")
        path = self.root / ".github/fixtures/checkers/workflows.json"
        cases = json.loads(path.read_text())
        for value in sentinels().values():
            for encoded in representations(value):
                cases[0]["name"] = value + " " + encoded
                cases[0]["diagnostic"] = 7
                path.write_text(json.dumps(cases))
                result, output = self.invoke("check-checkers.py")
                self.assertEqual(result.returncode, 1)
                self.assertIn("fixture corpus: failure", output)

    def test_fixture_staging_excludes_generated_files_in_a_guid_shaped_checkout(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "fixture_staging", self.root / ".github/scripts/check-checkers.py",
        )
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        scratch = self.root / sentinels()["private GUID"]
        scratch.mkdir()
        workflow = ".github/workflows/probe.yml"
        script = "scripts/startup.sh"
        cases = [
            {
                "name": "add-inputs", "checker": "repository", "exit": 0,
                "files": {
                    workflow: "permissions: {}\njobs:\n  probe:\n    if: false\n"
                              "    runs-on: ubuntu-latest\n"
                              "    steps:\n      - run: echo synthetic\n",
                    script: "echo synthetic\n",
                },
            },
            {"name": "remove-inputs", "checker": "repository", "exit": 0, "files": {}},
        ]
        original_command = runner.command

        def generate_unknown_output(args, cwd, *positional, **keywords):
            original_command(args, cwd, *positional, **keywords)
            if args[:2] == [sys.executable, ".github/scripts/check-repo.py"]:
                (cwd / ".github/future-generated").write_text(
                    sentinels()["private GUID"] + "\n",
                )

        output = io.StringIO()
        with patch.object(runner, "command", side_effect=generate_unknown_output), \
                contextlib.redirect_stdout(output):
            failures = runner.run_fixtures(scratch, [("workflows.json", cases)])
        self.assertEqual(failures, [])
        self.assertEqual(output.getvalue(), "committed checker fixtures: success\n")
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=scratch / "repository",
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        for path in (workflow, script, ".github/future-generated"):
            self.assertNotIn(path, tracked)

    def test_unregistered_suite_families_fail_before_running_without_value_output(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "suite_inventory", self.root / ".github/scripts/check-checkers.py",
        )
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        private = "\n".join(
            encoded for value in sentinels().values() for encoded in representations(value)
        )
        for name in (
            "check-ci-unregistered.py", "check-front-door-unregistered.py",
            "nested/check-ci-unregistered.py",
            "check-ci-" + sentinels()["private GUID"] + ".py",
        ):
            script = self.root / ".github/scripts" / name
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text("raise AssertionError(" + repr(private) + ")\n")
            try:
                stream = io.StringIO()
                with patch.object(runner, "load_corpora", return_value=[]), \
                        patch.object(runner, "run_fixtures", return_value=[]), \
                        patch.object(runner, "command"), \
                        contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                    code = runner.main()
                output = stream.getvalue()
                self.assertEqual(code, 1)
                self.assertIn("unregistered suite at ", output)
                expected = ".github/scripts/" + name if name in {
                    "check-ci-unregistered.py", "check-front-door-unregistered.py",
                } else "<redacted path>"
                self.assertIn(expected + ":1", output)
                for value in sentinels().values():
                    for encoded in representations(value):
                        self.assertNotIn(encoded, output)
            finally:
                script.unlink()

    def test_registered_suites_cannot_disappear_or_be_replaced_with_symlinks(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "missing_suite_inventory", self.root / ".github/scripts/check-checkers.py",
        )
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        script = self.root / ".github/scripts/check-ci-diagnostics.py"
        script.unlink()
        for symlink in (False, True):
            if symlink:
                script.symlink_to("check-ci-private-output.py")
            stream = io.StringIO()
            with patch.object(runner, "load_corpora", return_value=[]), \
                    patch.object(runner, "run_fixtures", return_value=[]), \
                    patch.object(runner, "command"), contextlib.redirect_stdout(stream):
                self.assertEqual(runner.main(), 1)
            category = "invalid suite" if symlink else "missing registered suite"
            self.assertEqual(
                stream.getvalue(), category + " at .github/scripts/check-ci-diagnostics.py:1\n",
            )

    def test_suite_assertion_and_exception_details_remain_private(self):
        script = self.root / ".github/scripts/probe-suite.py"
        for value in sentinels().values():
            raw = "\n".join(representations(value))
            for entrypoint in ("suite", "quiet_check"):
                setup = (
                    "import unittest\n"
                    "class Failure(unittest.TestCase):\n"
                    "    def test_failure(self):\n"
                    f"        raise AssertionError({raw!r})\n"
                    "suite()\n"
                ) if entrypoint == "suite" else (
                    f"def failure():\n    raise RuntimeError({raw!r})\nquiet_check(failure)\n"
                )
                script.write_text("from public_output import suite, quiet_check\n" + setup)
                result, output = self.invoke("probe-suite.py")
                self.assertEqual(result.returncode, 1)
                self.assertEqual(output, "checker suite: failure\n")

    def test_build_compile_and_suite_failures_discard_all_child_channels(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "public_command", ROOT / ".github/scripts/check-public-command.py",
        )
        command = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(command)
        for operation in ("compile", "docker-mcp", "docker-a2a", "selftests"):
            for value in sentinels().values():
                raw = "\n".join(representations(value)).encode()
                for code in (0, 1):
                    output = io.StringIO()
                    result = subprocess.CompletedProcess(["synthetic"], code, raw, raw)
                    with patch.object(command.subprocess, "run", return_value=result) as run, \
                            contextlib.redirect_stdout(output):
                        actual = command.run(operation)
                    self.assertEqual(actual, code)
                    self.assertEqual(output.getvalue(), operation + (
                        ": success\n" if code == 0 else ": failure\n"
                    ))
                    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_TOKEN"):
                        self.assertNotIn(name, run.call_args.kwargs["env"])

    def test_compiler_syntax_errors_do_not_publish_source_or_operator_paths(self):
        (self.root / "src").mkdir()
        for value in sentinels().values():
            path = self.root / "src/probe.py"
            path.write_text("invalid syntax " + value + "\n")
            result, output = self.invoke("check-public-command.py", "compile")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(output, "compile: failure\n")

    def test_redaction_suite_uses_verified_interpreter_without_path_lookup(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / ".github/scripts/check-ci-redaction.py")],
            cwd=ROOT, env={**os.environ, "PATH": ""},
            capture_output=True, timeout=120,
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr),
            (0, b"checker suite: success\n", b""),
        )

    def test_selftest_failure_classification_publishes_only_reviewed_stage_names(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "selftest_command", ROOT / ".github/scripts/check-public-command.py",
        )
        command = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(command)
        for value in sentinels().values():
            raw = "\n".join(representations(value)).encode()
            result = subprocess.CompletedProcess(
                ["synthetic"], 1,
                raw + b"\ncheck-ci-public-output.py: failure\nfuture-stage: failure\n"
                b"unregistered suite at .github/scripts/check-ci-unregistered.py:1\n", raw,
            )
            output = io.StringIO()
            with patch.object(command.subprocess, "run", return_value=result), \
                    contextlib.redirect_stdout(output):
                self.assertEqual(command.run("selftests"), 1)
            self.assertEqual(
                output.getvalue(), "unregistered suite at .github/scripts/check-ci-unregistered.py:1\n"
                "check-ci-public-output.py: failure\nselftests: failure\n",
            )

    def test_cached_python_bootstrap_discards_version_probe_output(self):
        cache = self.root / "tool-cache/Python/3.12.0/x64/bin"
        cache.mkdir(parents=True)
        binary = cache / "python3.12"
        binary.symlink_to(sys.executable)
        with patch.dict(os.environ, {"RUNNER_TOOL_CACHE": str(self.root / "tool-cache")}):
            result, output = self.invoke("prepare-python.py")
        self.assertEqual((result.returncode, output), (0, ""))
        executable = self.root / ".ci-python/python"
        version = subprocess.run(
            [str(executable), "-I", "-c", "import sys;sys.exit(sys.version_info[:2]!=(3,12))"],
            capture_output=True, timeout=30,
        )
        self.assertEqual((version.returncode, version.stdout, version.stderr), (0, b"", b""))
        shutil.rmtree(self.root / ".ci-python")
        binary.unlink()
        raw = "\n".join(
            encoded for value in sentinels().values() for encoded in representations(value)
        )
        binary.write_text(
            "#!" + sys.executable + "\nimport sys\n"
            f"sys.stdout.write({raw!r})\nsys.stderr.write({raw!r})\nsys.exit(1)\n",
        )
        binary.chmod(0o700)
        with patch.dict(os.environ, {"RUNNER_TOOL_CACHE": str(self.root / "tool-cache")}):
            result, output = self.invoke("prepare-python.py")
        self.assertEqual((result.returncode, output), (1, ""))

    def test_scanner_protocol_rejects_unknown_future_forms_and_mixed_records(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        spec = importlib.util.spec_from_file_location(
            "protocol_probe", ROOT / ".github/scripts/check-public-command.py",
        )
        command = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(command)
        valid = b"private GUID at probe.txt:1\n"
        self.assertEqual(command.admitted(valid), valid.decode())
        for category in (
            "disallowed text character U+110000 (raw)",
            "disallowed text character U+0000202E (raw)",
            "disallowed text character U+202e (decoded)",
            "disallowed text character U+202E (future)",
        ):
            self.assertIsNone(command.admitted((category + " at probe.txt:1\n").encode()))
        for value in sentinels().values():
            for encoded in representations(value):
                for raw in (
                    valid + encoded.encode(), encoded.encode() + b"\n" + valid,
                    b"private GUID at " + encoded.encode() + b":1\n",
                    encoded.encode() + b" at probe.txt:1\n",
                    b"future-record: " + encoded.encode() + b"\n",
                    valid.replace(b"\n", b"\r\n"),
                ):
                    self.assertIsNone(command.admitted(raw))

    def test_power_platform_tools_cannot_write_runner_publication_files(self):
        spec = importlib.util.spec_from_file_location(
            "private_command_probe", ROOT / "scripts/ci-private-command.py",
        )
        wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wrapper)
        summary = self.root / "private-summary"
        for value in sentinels().values():
            raw = "\n".join(representations(value))
            code = (
                "import os,pathlib,sys;"
                f"raw={raw!r};print(raw);sys.stderr.write(raw);"
                "target=os.environ.get('GITHUB_STEP_SUMMARY');"
                "pathlib.Path(target).write_text(raw) if target else None;"
                "sys.exit(1)"
            )
            for operation in wrapper.LABELS:
                output, error = io.StringIO(), io.StringIO()
                with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), \
                        contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                    result = wrapper.run_private(operation, [sys.executable, "-c", code])
                self.assertEqual(result, 1)
                self.assertEqual(error.getvalue(), "")
                self.assertFalse(summary.exists())
                for encoded in representations(value):
                    self.assertNotIn(encoded, output.getvalue())

    def test_deployment_settings_survive_without_inheriting_publication_channels(self):
        spec = importlib.util.spec_from_file_location(
            "deployment_wrapper_probe", ROOT / "scripts/ci-private-command.py",
        )
        wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wrapper)
        settings = dict.fromkeys(wrapper.DEPLOYMENT_SETTINGS, "synthetic-setting")
        settings.update({
            "GITHUB_TOKEN": "synthetic-token", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_EVENT_PATH": str(self.root / "event.json"),
        })
        for operation, stages in wrapper.DEPLOYMENT_STATUS.STAGES.items():
            protocol = "".join(
                f"deployment {stage}: started\ndeployment {stage}: success\n"
                for stage in stages
            ).encode()
            output = io.StringIO()
            with patch.dict(os.environ, {
                **settings, "GITHUB_STEP_SUMMARY": "unknown-publication-target",
                "FUTURE_RUNTIME_SETTING": "unknown-future-value",
            }), patch.object(wrapper.subprocess, "run", return_value=(
                subprocess.CompletedProcess(["synthetic"], 0, protocol, b"")
            )) as run, contextlib.redirect_stdout(output):
                self.assertEqual(wrapper.main([operation]), 0)
            self.assertIn(wrapper.LABELS[operation] + ": success", output.getvalue())
            for key, value in settings.items():
                self.assertEqual(run.call_args.kwargs["env"][key], value)
            self.assertNotIn("GITHUB_STEP_SUMMARY", run.call_args.kwargs["env"])
            self.assertNotIn("FUTURE_RUNTIME_SETTING", run.call_args.kwargs["env"])

    def test_package_cli_discards_every_sentinel_category_and_encoding(self):
        script = ROOT / "scripts/m365-package.py"
        summary = self.root / "package-summary"
        for value in sentinels().values():
            for encoded in representations(value):
                result = subprocess.run(
                    [sys.executable, str(script)],
                    input=json.dumps({"unknown-future-field": value + " " + encoded}).encode(),
                    env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
                    capture_output=True, timeout=30,
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, b"")
                self.assertEqual(result.stdout, b"package validation: failure (configuration)\n")
                self.assertFalse(summary.exists())

    def test_snapshot_cli_argument_failures_have_no_traceback_or_input_echo(self):
        for value in sentinels().values():
            for encoded in representations(value):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "scripts/ci-front-door-snapshot.py"), encoded],
                    capture_output=True, timeout=30,
                )
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, b"", b""))

    def test_package_suite_failure_keeps_assertion_receipt_without_values(self):
        shutil.copytree(ROOT / "scripts", self.root / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / ".github/fixtures/m365-package",
                        self.root / ".github/fixtures/m365-package")
        script = self.root / ".github/scripts/check-ci-m365-package.py"
        raw = "\n".join(
            encoded for value in sentinels().values() for encoded in representations(value)
        )
        failure = (
            "class SyntheticFailure(unittest.TestCase):\n"
            "    def test_private_assertion(self):\n"
            f"        raise AssertionError({raw!r})\n\n"
        )
        script.write_text(script.read_text().replace(
            'if __name__ == "__main__":', failure + 'if __name__ == "__main__":',
        ))
        result, output = self.invoke("check-ci-m365-package.py")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(output, "checker suite: failure\nchecker suite: assertion-failure\n")

    def test_bootstrap_success_and_failure_discard_both_tool_streams(self):
        sys.path.insert(0, str(ROOT / ".github/scripts"))
        self.addCleanup(sys.path.remove, str(ROOT / ".github/scripts"))
        from workflow_yaml import workflow_fields
        workflow = (ROOT / ".github/workflows/checks.yml").read_text()
        scripts = [value for _, key, value, _ in workflow_fields(workflow)
                   if key == "run" and "bootstrap:" in value]
        self.assertTrue(scripts)
        tools = self.root / "tools"
        tools.mkdir()
        cache = self.root / "tool-cache"
        binary = cache / "Python/3.12.0/x64/bin/python3.12"
        binary.parent.mkdir(parents=True)
        binary.symlink_to(sys.executable)
        for value in sentinels().values():
            raw = "\n".join(representations(value))
            for code in (0, 1):
                git = tools / "git"
                git.write_text(
                    "#!" + sys.executable + "\nimport sys\n"
                    f"sys.stdout.write({raw!r})\nsys.stderr.write({raw!r})\nsys.exit({code})\n",
                )
                git.chmod(0o700)
                for script in set(scripts):
                    shutil.rmtree(self.root / ".ci-python", ignore_errors=True)
                    result = subprocess.run(
                        ["bash", "--noprofile", "--norc", "-e", "-c", script],
                        cwd=self.root, capture_output=True, timeout=30,
                        env={**os.environ, "PATH": str(tools) + os.pathsep + os.environ["PATH"],
                             "GITHUB_TOKEN": "synthetic-token",
                             "RUNNER_TOOL_CACHE": str(cache),
                             "GITHUB_REPOSITORY": "synthetic/fixture", "GITHUB_SHA": "a" * 40},
                    )
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(result.stdout, b"bootstrap: " + (
                        b"success\n" if code == 0 else b"failure\n"
                    ))


if __name__ == "__main__":
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
        result = unittest.TextTestRunner(stream=stream).run(
            unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]),
        )
    print("public-output tests: " + ("success" if result.wasSuccessful() else "failure"))
    sys.exit(0 if result.wasSuccessful() else 1)
