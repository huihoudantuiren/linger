import importlib.util
import io
import json
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location("prompt_cache", Path(__file__).with_name("audit-prompt-cache.py"))
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PromptCacheTests(unittest.TestCase):
    def fixture(self):
        proof = {"label": "fixture", "model_requests": [
            {"measurement_epoch": "test", "number": n, "started_at_ms": n*10, "task": role}
            for n, role in enumerate("ABC", 1)]}
        workflow = {"started_at_ms": 0, "ended_at_ms": 100, "duration_ms": 100,
                    "all_attributed_native_requests": {"request_count": 4}, "task_requests": {"request_count": 3}}
        events = []
        for n in range(1, 5):
            common = {"measurement_epoch": "test", "number": n, "started_at_ms": n*10,
                      "received_at_ms": n*10, "caller_class": "native_runtime", "labels": ["fixture"]}
            events.append(dict(common, event="started"))
            events.append(dict(common, event="finished", ended_at_ms=n*10+5, outcome="completed" if n != 2 else "client_disconnected",
                               usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12,
                                      "prompt_tokens_details": {"cached_tokens": 8}} if n != 2 else None))
        return events, proof, workflow

    def read(self, events, proof, workflow):
        return MODULE.select_requests(io.StringIO("\n".join(json.dumps(row) for row in events)), proof, workflow)

    def test_missing_usage_stays_in_request_denominator(self):
        rows = self.read(*self.fixture())
        summary = MODULE.summarize(rows)
        self.assertEqual(summary["all"]["requests"], 4)
        self.assertEqual(summary["all"]["with_usage"], 3)
        self.assertEqual(summary["Task"]["without_usage"], 1)
        self.assertEqual(summary["all"]["token_weighted_cached_fraction"], .8)
        self.assertNotIn("cached_tokens", rows[1])

    def test_unpaired_finish_is_rejected(self):
        events, proof, workflow = self.fixture()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.read(events[1:], proof, workflow)

    def test_conflicting_duplicate_is_rejected(self):
        events, proof, workflow = self.fixture()
        events.append(dict(events[-1], ended_at_ms=99))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.read(events, proof, workflow)

    def test_unattributed_request_is_rejected(self):
        events, proof, workflow = self.fixture()
        events[0]["labels"] = ["unrelated"]
        with self.assertRaisesRegex(ValueError, "unattributed"):
            self.read(events, proof, workflow)

    def test_impossible_or_missing_counters_are_rejected(self):
        for value in (-1, 11, True, 2.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MODULE.counters({"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12,
                                 "prompt_tokens_details": {"cached_tokens": value}})
        with self.assertRaises(KeyError):
            MODULE.counters({"prompt_tokens": 10, "completion_tokens": 2})

    def test_fraction_is_token_weighted(self):
        rows = [{"role": "A", **MODULE.counters({"prompt_tokens": 10, "completion_tokens": 0,
                    "total_tokens": 10, "prompt_tokens_details": {"cached_tokens": 0}})},
                {"role": "Meta", **MODULE.counters({"prompt_tokens": 90, "completion_tokens": 0,
                    "total_tokens": 90, "prompt_tokens_details": {"cached_tokens": 90}})}]
        self.assertEqual(MODULE.summarize(rows)["all"]["token_weighted_cached_fraction"], .9)


if __name__ == "__main__":
    unittest.main()
