import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("summarize-queue-order.py")
SPEC = importlib.util.spec_from_file_location("queue_summary", SCRIPT)
SUMMARY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SUMMARY)


def fixture():
    rows = [{
        "type": "manifest", "version": 1,
        "base_commit": "a" * 40,
        "source_sha256": {"baseline": "b" * 64, "candidate": "c" * 64},
        "harness_sha256": "d" * 64,
        "sizes": [1], "modes": ["burst"],
        "warmup_rounds": 1, "measured_rounds": 2,
    }]
    for phase, rounds in [("warmup", 1), ("measured", 2)]:
        for index in range(rounds):
            for arm in ["baseline", "candidate"]:
                wall = [1.0, 9.0][index]
                if arm == "candidate":
                    wall *= [2, 0.5][index]
                rows.append({
                    "type": "sample", "status": "passed", "phase": phase,
                    "round": index, "arm": arm, "mode": "burst", "size": 1,
                    "operations": 128, "wall_ms": wall, "cpu_ms": wall * 2,
                    "microseconds_per_operation": wall * 1000 / 128,
                    "dispatch_sha256": "e" * 64,
                })
    rows.append({"type": "complete", "measured_cells": 4})
    return rows


class QueueSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def write(self, rows, name="run.jsonl"):
        path = self.directory / name
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def test_pairs_are_not_ratios_of_medians_and_warmup_is_excluded(self):
        rows = fixture()
        rows[2]["wall_ms"] = 1000
        rows[2]["microseconds_per_operation"] = 1000 * 1000 / 128
        result = SUMMARY.summarize([self.write(rows)])["conditions"][0]
        self.assertEqual(result["pairs"], 2)
        self.assertAlmostEqual(result["paired_wall_change_pct"], 0)
        self.assertAlmostEqual(result["candidate_wall_us_median"], 3.25 * 1000 / 128)
        self.assertAlmostEqual(result["baseline_wall_us_median"], 5 * 1000 / 128)

    def test_keeps_individual_runs_when_pooling(self):
        first = self.write(fixture())
        rows = fixture()
        rows[1]["cpu_ms"] += 1
        second = self.write(rows, "second.jsonl")
        result = SUMMARY.summarize([first, second])["conditions"][0]
        self.assertEqual(result["pairs"], 4)
        self.assertEqual(len(result["runs"]), 2)

    def test_rejects_incomplete_and_resource_failed_matrices(self):
        for rows in [fixture()[:-1], fixture()[:-1] + [{"type": "failure", "error": "Insufficient free resources"}]]:
            with self.subTest(rows=rows[-1]):
                with self.assertRaises(ValueError):
                    SUMMARY.summarize([self.write(rows)])

    def test_rejects_duplicate_missing_or_mismatched_pairs(self):
        original = fixture()
        variants = []
        duplicate = copy.deepcopy(original)
        duplicate[3] = copy.deepcopy(duplicate[4])
        variants.append(duplicate)
        variants.append(original[:-2] + [original[-1]])
        mismatch = copy.deepcopy(original)
        mismatch[4]["dispatch_sha256"] = "f" * 64
        variants.append(mismatch)
        for rows in variants:
            with self.assertRaises(ValueError):
                SUMMARY.summarize([self.write(rows)])

    def test_rejects_invalid_metrics_denominators_and_counts(self):
        for key, value in [("wall_ms", 0), ("cpu_ms", -1), ("cpu_ms", float("nan")), ("microseconds_per_operation", 999), ("operations", 0)]:
            rows = fixture()
            rows[3][key] = value
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    SUMMARY.summarize([self.write(rows)])
        rows = fixture()
        rows[-1]["measured_cells"] += 1
        with self.assertRaises(ValueError):
            SUMMARY.summarize([self.write(rows)])

    def test_rejects_mixed_sources_or_protocols_and_duplicate_content(self):
        first = self.write(fixture())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            SUMMARY.summarize([first, first])
        for key, value in [("source_sha256", {"baseline": "b" * 64, "candidate": "f" * 64}), ("timing", "steady"), ("base_commit", "f" * 40), ("node", "different")]:
            rows = fixture()
            rows[0][key] = value
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "Cannot pool"):
                    SUMMARY.summarize([first, self.write(rows, "second.jsonl")])

    def test_rejects_a_control_with_different_sources(self):
        rows = fixture()
        rows[0]["baseline_control"] = True
        with self.assertRaisesRegex(ValueError, "Control sources differ"):
            SUMMARY.summarize([self.write(rows)])

    def test_cli_writes_new_output_and_refuses_overwrite(self):
        path = self.write(fixture())
        output = self.directory / "summary.json"
        command = [sys.executable, str(SCRIPT), str(path), "--output", str(output)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = output.read_bytes()
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(output.read_bytes(), saved)

    def test_published_summaries_and_checksums_are_reproducible(self):
        directory = SCRIPT.resolve().parents[2] / "docs/dynamic-scheduling/queue-reinsert"
        checksums = {}
        for line in (directory / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ", 1)
            checksums[name] = digest
            self.assertEqual(hashlib.sha256((directory / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(set(checksums), {path.name for path in directory.iterdir() if path.name != "SHA256SUMS"})
        groups = {
            "v1-summary.json": ["v1-run-a.jsonl", "v1-run-b.jsonl"],
            "v2-summary.json": ["v2-run-a.jsonl", "v2-run-b.jsonl"],
            "steady-control-summary.json": ["control-steady.jsonl"],
            "calibrated-control-summary.json": ["control-calibrated.jsonl"],
        }
        for name, inputs in groups.items():
            with self.subTest(summary=name):
                self.assertEqual(
                    json.loads((directory / name).read_text()),
                    SUMMARY.summarize([directory / item for item in inputs]),
                )
        with self.assertRaisesRegex(ValueError, "did not complete"):
            SUMMARY.summarize([directory / "control-short.jsonl"])


if __name__ == "__main__":
    unittest.main()
