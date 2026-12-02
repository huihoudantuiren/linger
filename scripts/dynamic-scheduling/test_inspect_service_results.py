"""Public summaries reject changed, incomplete or internally inconsistent evidence."""

import csv
import hashlib
import importlib.util
import io
from pathlib import Path
import shutil
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("inspect_service", Path(__file__).with_name("inspect-service-results.py"))
results = importlib.util.module_from_spec(spec)
spec.loader.exec_module(results)
PUBLIC = results.ROOT / "docs/dynamic-scheduling/prefill-parallelism"


def rehash(directory):
    manifest = directory / "SHA256SUMS"
    names = [line.split("  ", 1)[1] for line in manifest.read_text().splitlines()]
    manifest.write_text("".join(hashlib.sha256((directory / name).read_bytes()).hexdigest() + "  " + name + "\n" for name in names))


class InspectServiceResultsTests(unittest.TestCase):
    def test_both_published_studies_report_all_conditions_and_missing_cpu_is_not_zero(self):
        prefill = results.inspect("prefill")
        self.assertEqual((prefill["measured_cells"], prefill["rounds_per_condition"]), (12, 3))
        self.assertEqual(len(prefill["groups"]), 4)
        self.assertAlmostEqual(prefill["groups"][2]["medians"]["service_seconds"], 19.564, places=3)
        cache = results.inspect("cache-budget")
        self.assertEqual(cache["measured_cells"], 8)
        self.assertTrue(all(g["medians"]["cpu_seconds"] is None for g in cache["groups"]))
        self.assertIn("n/a means not recorded", results.format_summary(cache))

    def test_changed_bytes_and_missing_files_fail_verification(self):
        for mode in ("changed", "missing"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "data"
                shutil.copytree(PUBLIC, path)
                file = path / "measured-trials.csv"
                if mode == "changed":
                    file.write_bytes(file.read_bytes() + b"\n")
                else:
                    file.unlink()
                with self.assertRaises(ValueError):
                    results.inspect("prefill", path)

    def test_manifest_rejects_duplicate_paths_escape_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            data = b"test"
            (path / "data.csv").write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            manifest = path / "SHA256SUMS"
            for name in ("../data.csv", "/data.csv", "folder/data.csv", "folder\\data.csv"):
                with self.subTest(name=name):
                    manifest.write_text(f"{digest}  {name}\n")
                    with self.assertRaises(ValueError):
                        results.verified_files(path)
            manifest.write_text(f"{digest}  data.csv\n" * 2)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                results.verified_files(path)
            (path / "alias.csv").symlink_to(path / "data.csv")
            manifest.write_text(f"{digest}  alias.csv\n")
            with self.assertRaisesRegex(ValueError, "symbolic"):
                results.verified_files(path)

    def test_rehashed_incomplete_or_failed_matrix_is_not_summarized(self):
        for mode in ("missing", "duplicate", "failed", "qualification"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "data"
                shutil.copytree(PUBLIC, path)
                file = path / "measured-trials.csv"
                reader = csv.DictReader(io.StringIO(file.read_text()))
                rows, fields = list(reader), reader.fieldnames
                if mode == "missing":
                    rows.pop()
                elif mode == "duplicate":
                    rows[-1] = rows[0]
                elif mode == "failed":
                    rows[0]["status"] = "failed"
                else:
                    rows[0]["phase"] = "qualification"
                with file.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader(); writer.writerows(rows)
                rehash(path)
                with self.assertRaises(ValueError):
                    results.inspect("prefill", path)

    def test_rehashed_invalid_measurements_cannot_become_a_result(self):
        for field, value in [("total_ms", "NaN"), ("throughput_per_s", "999"),
                             ("server_cpu_seconds", "0.01"), ("server_mean_cpu_cores", "999"),
                             ("generated_tokens", "20"), ("max_first_response_ms", "9999999")]:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "data"
                shutil.copytree(PUBLIC, path)
                file = path / "measured-trials.csv"
                reader = csv.DictReader(io.StringIO(file.read_text()))
                rows, fields = list(reader), reader.fieldnames
                rows[0][field] = value
                with file.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader(); writer.writerows(rows)
                rehash(path)
                with self.assertRaises(ValueError):
                    results.inspect("prefill", path)


if __name__ == "__main__":
    unittest.main()
