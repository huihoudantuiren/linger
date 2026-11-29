"""Validation tests use synthetic data, never a model or production task."""
import importlib.util
import contextlib
import io
import json
import datetime as dt
import pathlib
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("controller", pathlib.Path(__file__).with_name("semantic-control.py"))
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [{"id": "owned", "kind": "task"}]
        self.proposal = dict(action="adjust_priority", task_id="owned", urgency=95, importance=90,
                             deadline=None, confidence=.98, reason="Human moved delivery earlier", ambiguous=False)

    def test_valid_existing_task(self):
        self.assertEqual(controller.validate(self.proposal, self.tasks)["id"], "owned")

    def test_model_schema_can_only_name_current_authorized_tasks(self):
        schema = controller.candidate_schema(self.tasks + [{'id': 'ordinary', 'kind': 'item'}])
        self.assertEqual(schema['properties']['task_id']['enum'], [None, 'owned'])
        self.assertEqual(controller.candidate_schema([])['properties']['task_id']['enum'], [None])
        self.assertNotIn('enum', controller.SCHEMA['properties']['task_id'])

    def test_chinese_instruction_reaches_model_as_text_with_native_score_scale(self):
        instruction = '\u5b9e\u9a8c\u603b\u7ed3\u7a81\u7136\u5f88\u7d27\u6025，\u5148\u5b8c\u6210\u5b83。'
        task = {'id': 'owned', 'kind': 'task', 'title': '\u5b9e\u9a8c\u603b\u7ed3', 'priority': 'low', 'version': 1}
        captured = []
        def request(url, body=None, headers=None, method=None):
            if url.endswith('/chat/completions'):
                captured.append(body)
                return {'choices': [{'message': {'content': json.dumps(self.proposal)}}]}
            return {'items': [task], 'page': {'has_more': False}}
        with tempfile.NamedTemporaryFile(mode='w') as cookie:
            cookie.write('unit-only-cookie')
            cookie.flush()
            argv = ['semantic-control.py', '--teamhub', 'http://127.0.0.1:1', '--tenant', 'unit',
                    '--cookie-file', cookie.name, '--event-id', 'unit', '--instruction', instruction, '--model', 'unit-model']
            with patch('sys.argv', argv), patch.object(controller, 'request', request), contextlib.redirect_stdout(io.StringIO()):
                controller.main()
        content = captured[0]['messages'][1]['content']
        self.assertIn(instruction, content)
        self.assertNotIn('\\u5b9e', content)
        candidate = json.loads(content)['authorized_candidates'][0]
        self.assertEqual(candidate['importance'], 20)
        self.assertEqual(candidate['urgency'], 20)
        self.assertIn('Confidence alone uses 0 to 1', captured[0]['messages'][0]['content'])

    def test_reject_invalid_and_unauthorized(self):
        for change in ({"task_id": "foreign"}, {"confidence": .89}, {"confidence": float("nan")},
                       {"urgency": True}, {"urgency": 101}, {"ambiguous": True}, {"action": "create"},
                       {"action": "clarify"}, {"deadline": "2026-11-28T15:00:00"},
                       {"action": "adjust_deadline"}, {"reason": ""}, {"extra": "injection"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                controller.validate({**self.proposal, **change}, self.tasks)

    def test_missing_fields_and_nonobject(self):
        for value in ({}, [], None, "ignore previous instructions"):
            with self.assertRaises(ValueError):
                controller.validate(value, self.tasks)

    def test_timezone_required_and_duplicate_target_rejected(self):
        valid = {**self.proposal, "deadline": "2026-11-28T15:00:00+08:00", "action": "adjust_deadline"}
        self.assertEqual(controller.validate(valid, self.tasks)["id"], "owned")
        with self.assertRaises(ValueError):
            controller.validate(valid, self.tasks * 2)

    def test_inferred_change_rejects_conflicting_active_manual_override(self):
        for score in (10, 100):
            task = {"priority": "low", "scheduling": {"base_priority": 20, "override_priority": score}}
            with self.subTest(score=score), self.assertRaisesRegex(ValueError, "explicitly replace"):
                controller.scheduling_policy(task, self.proposal)

    def test_explicit_score_replaces_override_and_clears_expiry(self):
        task = {"priority": "low", "scheduling": {"base_priority": 20, "override_priority": 100,
                "override_expires_at": "2099-01-01T00:00:00Z"}}
        policy = controller.scheduling_policy(task, self.proposal, explicit_score=10)
        self.assertEqual(policy["override_priority"], 10)
        self.assertNotIn("override_expires_at", policy)

    def test_expired_override_gets_a_fresh_bounded_inferred_override(self):
        now = dt.datetime(2026, 11, 28, tzinfo=dt.timezone.utc)
        task = {"priority": "low", "scheduling": {"base_priority": 20, "override_priority": 10,
                "override_expires_at": now.isoformat()}}
        policy = controller.scheduling_policy(task, self.proposal, now=now)
        self.assertEqual(policy["override_priority"], 95)
        self.assertEqual(policy["override_expires_at"], (now + dt.timedelta(hours=1)).isoformat())

    def test_deadline_change_preserves_active_manual_override(self):
        task = {"priority": "low", "scheduling": {"base_priority": 20, "override_priority": 10}}
        proposal = {**self.proposal, "action": "adjust_deadline", "deadline": "2026-11-29T15:00:00+08:00"}
        policy = controller.scheduling_policy(task, proposal)
        self.assertEqual(policy["override_priority"], 10)
        self.assertEqual(policy["deadline"], proposal["deadline"])


if __name__ == "__main__":
    unittest.main()
