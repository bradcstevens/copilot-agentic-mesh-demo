#!/usr/bin/env python3.12
"""Verify offline acceptance evidence; never contact or approve a deployment."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest

from workflow_yaml import workflow_fields


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("release_evidence", ROOT / "scripts/ci-release-evidence.py")
EVIDENCE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EVIDENCE)
COMPLETE = ROOT / ".github/fixtures/release-acceptance/complete.json"


class ReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.record = json.loads(COMPLETE.read_bytes())
        self.context = {
            "attempt": 2,
            "published_at": "2026-12-06T13:00:00Z",
            "now": "2026-12-06T15:00:00Z",
        }

    def test_complete_record_preserves_ten_results_and_resolved_card_observation(self):
        canonical = EVIDENCE.validate_evidence(COMPLETE.read_bytes(), **self.context)
        self.assertEqual(json.loads(canonical), self.record)
        self.assertNotIn(b"\n", canonical)
        self.assertIn(b'"connection_required":true', canonical)

    def test_expired_day_and_invented_or_overlapping_test_windows_fail(self):
        cases = (
            ("m365", "started_at", "2026-12-06T14:06:00Z"),
            ("teams", "started_at", "2026-12-06T14:04:00Z"),
            ("m365", "started_at", "2026-12-06T12:59:59Z"),
            ("teams", "finished_at", "2026-12-06T15:00:01Z"),
            ("m365", "started_at", "2026-12-05T14:00:00Z"),
            ("m365", "started_at", "2026-12-06T05:59:59Z"),
            ("teams", "finished_at", "2026-12-07T00:00:00Z"),
            ("teams", "finished_at", "2026-12-06T14:10:00Z"),
            ("teams", "finished_at", "2026-12-06T14:15:00+00:00"),
            ("teams", "finished_at", "2026-12-06T14:15:00.0Z"),
            ("teams", "finished_at", "2026-02-30T14:15:00Z"),
        )
        for surface, field, value in cases:
            record = json.loads(COMPLETE.read_bytes())
            record[surface][field] = value
            with self.subTest(surface=surface, field=field, value=value):
                with self.assertRaises(EVIDENCE.EvidenceError):
                    EVIDENCE.validate_evidence(json.dumps(record).encode(), **self.context)
        for now in ("2026-12-07T15:00:00Z", "2026-12-07T00:00:00Z"):
            with self.subTest(now=now), self.assertRaises(EVIDENCE.EvidenceError):
                EVIDENCE.validate_evidence(COMPLETE.read_bytes(), **{**self.context, "now": now})

    def test_named_zone_accepts_midnight_and_both_daylight_saving_transitions(self):
        cases = (
            ("2026-12-06", "05:00", "06:00", "06:05", "06:10", "06:15", "06:20"),
            ("2026-07-06", "04:00", "05:00", "05:05", "05:10", "05:15", "05:20"),
            ("2026-03-08", "06:00", "07:55", "08:05", "08:10", "08:15", "08:20"),
            ("2026-11-01", "05:00", "06:55", "07:05", "07:10", "07:15", "07:20"),
        )
        for day, published, first_start, first_end, second_start, second_end, now in cases:
            def stamp(clock):
                return f"{day}T{clock}:00Z"

            record = json.loads(COMPLETE.read_bytes())
            record["m365"].update(started_at=stamp(first_start), finished_at=stamp(first_end))
            record["teams"].update(started_at=stamp(second_start), finished_at=stamp(second_end))
            with self.subTest(day=day):
                result = EVIDENCE.validate_evidence(
                    json.dumps(record).encode(), attempt=2, published_at=stamp(published), now=stamp(now),
                )
                self.assertEqual(json.loads(result), record)

    def test_last_second_before_cutoff_is_valid_in_winter_and_summer(self):
        for day, hour in (("2026-12-06", "23"), ("2026-07-06", "22")):
            record = json.loads(COMPLETE.read_bytes())
            record["m365"].update(
                started_at=f"{day}T{hour}:30:00Z", finished_at=f"{day}T{hour}:40:00Z",
            )
            record["teams"].update(
                started_at=f"{day}T{hour}:45:00Z", finished_at=f"{day}T{hour}:59:58Z",
            )
            with self.subTest(day=day):
                result = EVIDENCE.validate_evidence(
                    json.dumps(record).encode(), attempt=2, published_at=f"{day}T13:00:00Z",
                    now=f"{day}T{hour}:59:59Z",
                )
                self.assertEqual(json.loads(result), record)

    def test_incomplete_failed_or_future_schema_records_never_become_evidence(self):
        changes = (
            ((), None), ((), []),
            (("schema",), True), (("schema",), 1.0), (("schema",), 2),
            (("attempt",), True), (("attempt",), 0), (("attempt",), 1),
            (("future",), "PRIVATE-REVIEW"),
            (("teams",), None),
            (("teams", "extra"), "PRIVATE-REVIEW"),
            (("teams", "reset"), "fail"),
            (("teams", "prechecks"), "fail"),
            (("teams", "prechecks"), True),
            (("teams", "prompts"), []),
            (("teams", "prompts"), self.record["teams"]["prompts"] * 2),
            (("m365", "prompts", 0), None),
            (("m365", "prompts", 0, "result"), "fail"),
            (("m365", "prompts", 0, "result"), "not-run"),
            (("m365", "prompts", 0, "result"), True),
            (("m365", "prompts", 0, "connection_required"), 0),
            (("m365", "prompts", 0, "connection_required"), "false"),
            (("m365", "prompts", 0, "future"), "PRIVATE-REVIEW"),
        )
        for path, value in changes:
            record = json.loads(COMPLETE.read_bytes())
            if not path:
                record = value
            else:
                target = record
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(EVIDENCE.EvidenceError):
                EVIDENCE.validate_evidence(json.dumps(record).encode(), **self.context)
        for path in (("teams",), ("m365", "reset"), ("teams", "prompts", 4, "connection_required")):
            record = json.loads(COMPLETE.read_bytes())
            target = record
            for key in path[:-1]:
                target = target[key]
            del target[path[-1]]
            with self.subTest(missing=path), self.assertRaises(EVIDENCE.EvidenceError):
                EVIDENCE.validate_evidence(json.dumps(record).encode(), **self.context)

    def test_ambiguous_encoded_oversized_and_unknown_future_input_fails_whole(self):
        raw = COMPLETE.read_bytes()
        cases = (
            b"", b" " * 4097, b"\xff", b"\xef\xbb\xbf" + raw,
            raw + b"\nPRIVATE-REVIEW",
            b"[" * 1500 + b"]" * 1500,
            raw.replace(b'"schema": 1', b'"schema": 1, "schema": 1'),
            raw.replace(b'"reset": "pass"', b'"reset": "pass", "reset": "pass"', 1),
            raw.replace(b'"result": "pass"', b'"result": "pass", "result": "pass"', 1),
            raw.replace(b'"schema"', b'"\\u0073chema"'),
            raw.replace(b'"schema": 1', b'"schema": NaN'),
            raw.replace(b'"schema": 1', b'"schema": Infinity'),
            raw.replace(b'"result": "pass"', b'"result": "pass\\nPRIVATE-REVIEW"', 1),
            raw.replace(b'"result": "pass"', '"result": "pass\U00002028PRIVATE-REVIEW"'.encode(), 1),
            raw.replace(b'"teams"', b'"future-surface"'),
        )
        for invalid in cases:
            with self.subTest(size=len(invalid)), self.assertRaises(EVIDENCE.EvidenceError):
                EVIDENCE.validate_evidence(invalid, **self.context)

    def invoke(self, raw, args=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/ci-release-evidence.py"), *(
                ["2", self.context["published_at"], self.context["now"]] if args is None else args
            )],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
        )

    def test_cli_prints_only_format_status_and_never_publishes_the_record(self):
        result = self.invoke(COMPLETE.read_bytes())
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout, b"acceptance evidence: valid (format only)\n")

    def test_cli_failure_has_no_raw_comment_context_or_exception_output(self):
        for raw, args, expected in (
            (b"PRIVATE-REVIEW", None, b"acceptance evidence: failure (schema)\n"),
            (COMPLETE.read_bytes(), ["PRIVATE-CONTEXT"], b"acceptance evidence: failure (schema)\n"),
            (COMPLETE.read_bytes(), ["PRIVATE-CONTEXT", "PRIVATE", "PRIVATE"],
             b"acceptance evidence: failure (schema)\n"),
            (COMPLETE.read_bytes().replace(b'"attempt": 2', b'"attempt": 1'), None,
             b"acceptance evidence: failure (stale)\n"),
            (COMPLETE.read_bytes().replace(b'"result": "pass"', b'"result": "fail"', 1), None,
             b"acceptance evidence: failure (result)\n"),
            (b" " * 5000 + b"PRIVATE-REVIEW", None, b"acceptance evidence: failure (schema)\n"),
        ):
            with self.subTest(args=args, size=len(raw)):
                result = self.invoke(raw, args)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, expected, b""))

    def test_rejected_fixture_corpus_has_fixed_categories_without_partial_evidence(self):
        cases = json.loads((COMPLETE.parent / "rejected.json").read_bytes())
        self.assertGreaterEqual(len(cases), 5)
        for case in cases:
            record = json.loads(COMPLETE.read_bytes())
            target = record
            for key in case["path"][:-1]:
                target = target[key]
            target[case["path"][-1]] = case["value"]
            with self.subTest(case=case["name"]):
                result = self.invoke(json.dumps(record).encode())
                expected = f"acceptance evidence: failure ({case['category']})\n".encode()
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, expected, b""))

    def test_skeleton_cannot_create_an_environment_read_settings_or_finish_a_release(self):
        fields = workflow_fields((ROOT / ".github/workflows/release-acceptance.yml").read_text())
        jobs = {}
        for _number, key, value, scopes in fields:
            if len(scopes) >= 3 and scopes[1][1] == "jobs":
                jobs[scopes[2][1]] = scopes[2][2]
            self.assertNotIn(key, {"environment", "env", "uses", "defaults", "secrets", "outputs"})
            if key == "permissions":
                self.assertEqual(value, "{}")
            if key == "run":
                self.assertEqual(value, "exit 1")
        self.assertTrue(jobs, "the release skeleton must not lose all jobs")
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertEqual(job.get("if"), "${{ false }}")
                self.assertEqual(job.get("permissions"), "{}")


if __name__ == "__main__":
    from public_output import suite
    suite()
