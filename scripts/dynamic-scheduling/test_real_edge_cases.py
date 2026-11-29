"""Synthetic negative fixtures for the evidence reader, never real E2E evidence."""
import copy
import datetime
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location('real_edges', Path(__file__).with_name('real-edge-cases.py'))
EDGE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EDGE)


def row(event, second, **values):
    return {'event': event, 'time': datetime.datetime.fromtimestamp(second, datetime.timezone.utc).isoformat(), **values}


def changed(suffix, base, second):
    return row('task_scheduling.priority_changed', second,
               context_key=json.dumps(['alter_ego', 'agent', suffix]), previous=12.5, next=13 - 0.009 * base)


def fixture():
    original = row('runner.operation.created', 5, operationId='a1', kind='run.start',
                   executionRunRef='a-run-1', executionContextKey=json.dumps(['alter_ego', 'agent', 'A']))
    boost = [changed(suffix, base, 10 + index) for index, (suffix, base) in enumerate(zip('ABC', (100, 70, 90)))]
    tool = row('runner.operation.runtime_boundary', 14, operationId='a1', boundary='tool.returned',
               callId='a1-tool', toolName='bash', isError=False)
    demotion = [changed('B', 0, 15), changed('A', 10, 16)]
    requested = row('task_scheduling.preempt_requested', 17, operation_id='a1', gain=31, cost=100)
    released = row('model_queue.finished', 18, key='a-run-1', outcome='operation.cancelled')
    admitted = row('runner.operation.created', 19, operationId='c1', kind='run.start',
                   executionRunRef='c-run', executionContextKey=json.dumps(['alter_ego', 'agent', 'C']))
    resumed = row('runner.operation.created', 25, operationId='a2', kind='run.start',
                  executionRunRef='a-run-2', executionContextKey=json.dumps(['alter_ego', 'agent', 'A']))
    cooldown_priorities = [changed('A', 0, 26), changed('B', 100, 27)]
    cooldown_tools = [row('runner.operation.runtime_boundary', second, operationId='a2',
                         boundary='tool.returned', callId=f'a2-tool-{second}', toolName='bash', isError=False)
                      for second in (31, 35)]
    records = [original] + boost + [tool] + demotion + [requested, released, admitted, resumed] + cooldown_priorities + cooldown_tools
    trial = [
        {'event': 'running_boost_protected', 'operation_id': 'a1', 'priority_events': boost, 'tool_boundary': tool},
        {'event': 'demotion_preempted', 'priority_events': demotion, 'preemption': requested,
         'release': released, 'admitted': admitted},
        {'event': 'a_resumed', 'operation': resumed},
        {'event': 'cooldown_observation', 'status': 'passed', 'cooldown_end_ms': 47000,
         'priority_events': cooldown_priorities, 'tool_boundaries': cooldown_tools},
    ]
    return trial, records


class NativeLogReader(unittest.TestCase):
    def test_partial_lines_dedup_and_rotation(self):
        with tempfile.TemporaryDirectory(prefix='linger-edge-reader-') as temp:
            root = Path(temp)
            path = root / 'agent.ndjson'
            value = row('task_scheduling.preempt_requested', 1, operation_id='a')
            encoded = json.dumps(value).encode()
            path.write_bytes(encoded[:20])
            reader = EDGE.Events(root)
            self.assertEqual(reader.refresh(), [])
            with path.open('ab') as stream:
                stream.write(encoded[20:] + b'\n')
            self.assertEqual(reader.refresh(), [value])
            path.rename(root / 'retained.ndjson')
            second = row('model_queue.finished', 2, key='a')
            path.write_text(json.dumps(value) + '\n' + json.dumps(second) + '\n')
            self.assertEqual(reader.refresh(), [value, second])

    def test_truncation_and_wrong_identity_or_score(self):
        with tempfile.TemporaryDirectory(prefix='linger-edge-reader-') as temp:
            path = Path(temp) / 'events.ndjson'
            path.write_text(json.dumps(changed('A', 100, 1)) + '\n')
            reader = EDGE.Events(Path(temp))
            self.assertIsNotNone(reader.changed('A', 0, 100))
            self.assertIsNone(reader.changed('A', 1001, 100))
            self.assertIsNone(reader.changed('A', 0, 0))
            self.assertIsNone(reader.changed('B', 0, 100))
            path.write_text('\n')
            reader.refresh()
            with path.open('a') as stream:
                stream.write(json.dumps(changed('B', 20, 2)) + '\n')
            self.assertIsNotNone(reader.changed('B', 0, 20))

    def test_late_old_base_is_not_mistaken_for_aging(self):
        initial = changed('A', 100, 1)
        stale = changed('A', 10, 60)
        records = [initial, stale]
        self.assertFalse(EDGE.matches_priority(stale, 'A', 0, records))
        actual = changed('A', 0, 61)
        actual['next'] -= 0.0015  # Conservative accumulated waiting age.
        self.assertTrue(EDGE.matches_priority(actual, 'A', 0, records + [actual]))


class EvidenceGuards(unittest.TestCase):
    def validate(self, trial, records):
        EDGE.validate_transitions(trial, records, {suffix: suffix for suffix in 'ABC'})

    def test_consistent_synthetic_fixture(self):
        self.validate(*fixture())

    def test_missing_native_boundary(self):
        trial, records = fixture()
        with self.assertRaisesRegex(AssertionError, 'absent'):
            self.validate(trial, records[:-1])

    def test_running_boost_has_no_real_tool(self):
        trial, records = fixture()
        trial[0]['tool_boundary']['isError'] = True
        with self.assertRaisesRegex(AssertionError, 'successful actual tool'):
            self.validate(trial, records)

    def test_queued_task_was_already_admitted(self):
        trial, records = fixture()
        early = copy.deepcopy(trial[1]['admitted'])
        early['time'] = row('', 11)['time']
        records.append(early)
        with self.assertRaisesRegex(AssertionError, 'already admitted'):
            self.validate(trial, records)

    def test_release_after_admission(self):
        trial, records = fixture()
        trial[1]['release']['time'] = row('', 20)['time']
        with self.assertRaisesRegex(AssertionError, 'order'):
            self.validate(trial, records)

    def test_authentic_release_for_wrong_run_rejected(self):
        trial, records = fixture()
        trial[1]['release']['key'] = 'unrelated-run'
        with self.assertRaisesRegex(AssertionError, 'order'):
            self.validate(trial, records)

    def test_authentic_admission_for_wrong_task_rejected(self):
        trial, records = fixture()
        trial[1]['admitted']['executionContextKey'] = json.dumps(['alter_ego', 'agent', 'B'])
        with self.assertRaisesRegex(AssertionError, 'order'):
            self.validate(trial, records)

    def test_wrong_preemption_event_type_rejected(self):
        trial, records = fixture()
        trial[1]['preemption']['event'] = 'unrelated.event'
        with self.assertRaisesRegex(AssertionError, 'order'):
            self.validate(trial, records)

    def test_authentic_resumption_for_wrong_task_rejected(self):
        trial, records = fixture()
        trial[2]['operation']['executionContextKey'] = json.dumps(['alter_ego', 'agent', 'B'])
        with self.assertRaisesRegex(AssertionError, 'actual A resumption'):
            self.validate(trial, records)

    def test_cooldown_cannot_count_same_tool_twice(self):
        trial, records = fixture()
        trial[-1]['tool_boundaries'][1]['callId'] = trial[-1]['tool_boundaries'][0]['callId']
        with self.assertRaisesRegex(AssertionError, 'two distinct'):
            self.validate(trial, records)

    def test_minimum_run_cannot_be_mistaken_for_cooldown(self):
        trial, records = fixture()
        trial[-1]['tool_boundaries'][0]['time'] = row('', 29)['time']
        with self.assertRaisesRegex(AssertionError, 'window'):
            self.validate(trial, records)

    def test_late_tool_cannot_prove_cooldown(self):
        trial, records = fixture()
        trial[-1]['tool_boundaries'][1]['time'] = row('', 47)['time']
        with self.assertRaisesRegex(AssertionError, 'window'):
            self.validate(trial, records)

    def test_actual_cooldown_violation_rejected(self):
        trial, records = fixture()
        records.append(row('task_scheduling.preempt_requested', 37, operation_id='a2'))
        with self.assertRaisesRegex(AssertionError, 'contradicts'):
            self.validate(trial, records)

    def test_insufficient_window_can_remain_inconclusive(self):
        trial, records = fixture()
        trial[-1] = {'event': 'cooldown_observation', 'status': 'inconclusive'}
        self.validate(trial, records[:-2])

    def test_configured90s_is_not_misreported_as_default30s(self):
        trial, records = fixture()
        trial[-1]['cooldown_end_ms'] = 107000
        for boundary, second in zip(trial[-1]['tool_boundaries'], (60, 65)):
            boundary['time'] = row('', second)['time']
        EDGE.validate_transitions(trial, records, {suffix: suffix for suffix in 'ABC'}, 90000)
        with self.assertRaisesRegex(AssertionError, 'declared duration'):
            self.validate(trial, records)


class AdditionalNativeWitnesses(unittest.TestCase):
    def proof(self):
        trial, records = fixture()
        records[1]['next'] = 12.55  # A50; C90 is actually higher while tool runs.
        proof = {'tasks': {'A': {'id': 'A'}, 'C': {'id': 'C'}},
                 'operations': {'a1': {'task': 'A', 'created_at_ms': 5000, 'release': trial[1]['release']},
                                'c1': {'task': 'C', 'created_at_ms': 19000,
                                       'release': row('model_queue.finished', 25, key='c-run', outcome='operation.completed')}},
                 'cost_aware_preemptions': [trial[1]['preemption']],
                 'successful_bash_calls': [{'task': 'A', 'operation_id': 'a1', 'call_id': 'protected',
                                           'called_at_ms': 11000, 'returned_at_ms': 16500}]}
        return proof, records

    def test_actual_higher_priority_during_tool_then_boundary_yield(self):
        self.assertEqual(EDGE.tool_safety(*self.proof())['status'], 'passed')

    def test_lower_waiting_priority_cannot_prove_tool_protection(self):
        proof, records = self.proof()
        records[1]['next'] = 12.1
        self.assertEqual(EDGE.tool_safety(proof, records)['status'], 'inconclusive')

    def test_later_unrelated_yield_is_not_a_tool_boundary_witness(self):
        proof, records = self.proof()
        proof['successful_bash_calls'][0]['returned_at_ms'] = 15000
        self.assertEqual(EDGE.tool_safety(proof, records)['status'], 'inconclusive')

    def test_real_http_failure_inside_runtime_is_required(self):
        proof, records = self.proof()
        sample = row('task_scheduling.resources_sampled', 20, status='unavailable',
                     http_status=501, failure_category='http_error', fallback_cap=1)
        self.assertEqual(EDGE.resource_failure(proof, records + [sample])['status'], 'passed')
        for field, value in [('http_status', 200), ('fallback_cap', 2), ('time', row('', 30)['time'])]:
            with self.subTest(field=field), self.assertRaisesRegex(AssertionError, 'No native HTTP501'):
                EDGE.resource_failure(proof, records + [{**sample, field: value}])


if __name__ == '__main__':
    unittest.main()
