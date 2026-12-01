import json
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest


audit = runpy.run_path(str(Path(__file__).with_name('diagnose-scheduling-trace.py')))


class TimePartitionTests(unittest.TestCase):
    def pilot_fixture(self, root, cancelled=False):
        log = root / 'logs'
        log.mkdir()
        proof = {'label': 'TEST', 'status': 'passed', 'tasks': {r: {'id': 'private-' + r} for r in 'ABC'},
                 'operations': {'op-' + r: {} for r in 'ABC'}, 'model_requests': []}
        events, requests = [], []
        def stamp(ms):
            return f'1970-01-01T00:00:00.{ms:03d}Z'
        for number, (role, start, end, ready) in enumerate([('Meta', 1, 11, 0), ('A', 11, 31, 5),
                                                          ('B', 31, 51, 6), ('C', 51, 71, 7)]):
            is_cancelled = cancelled and role == 'A'
            identity = {'number': number, 'measurement_epoch': 'private-epoch', 'started_at_ms': start + 2}
            request = {**identity, 'caller_class': 'native_runtime', 'labels': ['TEST'], 'received_at_ms': start + 2,
                       'outcome': 'client_disconnected' if is_cancelled else 'completed',
                       'ended_at_ms': end + 1 if is_cancelled else start + 6}
            requests.extend([{**request, 'event': 'started'}, {**request, 'event': 'finished'}])
            if role != 'Meta':
                proof['model_requests'].append({**identity, 'task': role})
            lease = {'key': 'run-' + role, 'queued_ms': start - ready, 'computer_id': 'private-endpoint',
                     'runtime_type': 'pi'}
            events.extend([{**lease, 'event': 'model_queue.acquired', 'time': stamp(start)},
                           {'event': 'runner.operation.created', 'time': stamp(start + 1),
                            'executionRunRef': lease['key'], 'executionContextKey': json.dumps(['private-' + role]),
                            'operationId': 'op-' + role},
                           {**lease, 'event': 'model_queue.finished', 'time': stamp(end), 'run_ms': end - start,
                            'outcome': 'operation.cancelled' if is_cancelled else 'operation.completed'}])
        (log / 'test.ndjson').write_text('\n'.join(json.dumps(row) for row in events) + '\n')
        (root / 'requests.jsonl').write_text('\n'.join(json.dumps(row) for row in requests) + '\n')
        (root / 'proof.json').write_text(json.dumps(proof))
        (root / 'trial.ndjson').write_text(json.dumps({'event': 'workflow_started', 'at_ms': 0}) + '\n')
        (root / 'audit.json').write_text(json.dumps({'status': 'passed', 'label': 'TEST', 'room_id': 'private-Meta',
                'native_workload_proof_sha256': hashlib.sha256((root / 'proof.json').read_bytes()).hexdigest()}))
        metrics = {'status': 'verified', 'label': 'TEST', 'metrics': {'makespan_ms': 60, 'urgent_tasks': [],
                   'workflow': {'started_at_ms': 0, 'ended_at_ms': 90, 'duration_ms': 90,
                                'all_attributed_native_requests': {'request_count': 4},
                                'task_requests': {'request_count': 3}}}}
        metrics['evidence_sha256'] = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                     for name in ('proof.json', 'trial.ndjson')}
        (root / 'metrics.json').write_text(json.dumps(metrics))
        return root, root / 'audit.json', root / 'requests.jsonl', log

    def test_complete_read_is_anonymized_and_bound_to_qualified_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            inputs = self.pilot_fixture(Path(tmp))
            result = audit['diagnose'](*inputs)
            self.assertEqual(result['operation_count'], 4)
            self.assertEqual(result['queue_wait_union_ms'], 47)
            self.assertEqual(sum(result['wall_time_ms'].values()), 90)
            self.assertNotIn('private-', json.dumps(result))
            self.assertNotIn(tmp, json.dumps(result))
            (inputs[0] / 'proof.json').write_text((inputs[0] / 'proof.json').read_text() + ' ')
            with self.assertRaisesRegex(ValueError, 'bind this proof'):
                audit['diagnose'](*inputs)

    def test_cancelled_proxy_tail_is_retained_but_missing_request_finish_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            inputs = self.pilot_fixture(Path(tmp), cancelled=True)
            result = audit['diagnose'](*inputs)
            self.assertEqual(result['cancelled_proxy_tails_after_operation'], [{'role': 'A', 'duration_ms': 1}])
            rows = inputs[2].read_text().splitlines()
            inputs[2].write_text('\n'.join(rows[:-1]) + '\n')
            with self.assertRaisesRegex(ValueError, 'Incomplete request'):
                audit['diagnose'](*inputs)

    def test_overlaps_are_not_double_counted_or_added_to_wall_time(self):
        ops = [{'ready': 0, 'start': 0, 'end': 20}, {'ready': 5, 'start': 20, 'end': 40},
               {'ready': 8, 'start': 40, 'end': 50}]
        models = [{'start': 0, 'end': 10, 'role': 'A'}, {'start': 25, 'end': 35, 'role': 'Meta'}]
        tools = [{'start': 10, 'end': 18, 'role': 'A', 'status': 'returned'},
                 {'start': 12, 'end': 19, 'role': 'A', 'status': 'returned'}]
        totals, waiting = audit['partition'](0, 60, models, tools, ops)
        self.assertEqual(totals, {'proxy_task': 10, 'tool_task': 9,
                                 'operation_without_proxy_or_tool': 21, 'proxy_meta': 10,
                                 'post_operation_tail': 10})
        self.assertEqual(sum(waiting.values()), 35)
        self.assertEqual(sum(op['start'] - op['ready'] for op in ops), 47)
        self.assertEqual(waiting['tool_task'], 9)

    def test_proxy_takes_precedence_and_unreturned_is_not_success(self):
        totals, _ = audit['partition'](0, 20, [{'start': 5, 'end': 10, 'role': 'A'}],
                                      [{'start': 5, 'end': 15, 'role': 'A', 'status': 'unreturned'}],
                                      [{'ready': 0, 'start': 0, 'end': 20}])
        self.assertEqual(totals['tool_unreturned'], 5)
        self.assertNotIn('tool_task', totals)
        self.assertEqual(sum(totals.values()), 20)

    def test_concurrent_requests_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'serial proxy'):
            audit['partition'](0, 20, [{'start': 0, 'end': 10, 'role': 'A'},
                                     {'start': 5, 'end': 15, 'role': 'B'}], [],
                               [{'ready': 0, 'start': 0, 'end': 20}])

    def test_log_rotation_is_deduplicated_and_hashes_retained(self):
        row = {'event': 'model_queue.acquired', 'time': '1970-01-01T00:00:00.010Z'}
        with tempfile.TemporaryDirectory() as tmp:
            for name in ['one', 'rotated']:
                (Path(tmp) / (name + '.ndjson')).write_text(json.dumps(row) + '\n')
            rows, sources = audit['log_rows'](Path(tmp), 0, 20)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]['sha256'], sources[1]['sha256'])
        self.assertEqual(rows[0]['_ms'], 10)

    def test_tool_calls_are_paired_per_operation_and_censored(self):
        ops = [{'id': 'one', 'role': 'A', 'created': 0, 'end': 10},
               {'id': 'two', 'role': 'B', 'created': 10, 'end': 20}]
        def boundary(operation, at, kind, **kwargs):
            return {'event': 'runner.operation.runtime_boundary', 'operationId': operation,
                    'callId': 'same-call-id', '_ms': at, 'boundary': kind, **kwargs}
        tools = audit['tool_spans']([boundary('one', 2, 'tool.called'),
                                    boundary('one', 8, 'tool.returned', isError=True),
                                    boundary('two', 12, 'tool.called')], ops)
        self.assertEqual(tools, [{'start': 2, 'end': 8, 'role': 'A', 'status': 'error'},
                                 {'start': 12, 'end': 20, 'role': 'B', 'status': 'unreturned'}])
        with self.assertRaisesRegex(ValueError, 'without a matched call'):
            audit['tool_spans']([boundary('one', 8, 'tool.returned', isError=False)], ops)

    def test_lease_mapping_rejects_missing_acquisition_and_substring_identity(self):
        created = {'event': 'runner.operation.created', 'executionContextKey': '["task","exact"]',
                   'executionRunRef': 'run', 'operationId': 'operation', '_ms': 6}
        acquire = {'event': 'model_queue.acquired', 'key': 'run', '_ms': 5, 'queued_ms': 5,
                   'computer_id': 'endpoint', 'runtime_type': 'pi'}
        finish = {'event': 'model_queue.finished', 'key': 'run', '_ms': 15, 'run_ms': 10,
                  'queued_ms': 5, 'outcome': 'operation.completed'}
        result = audit['operations']([acquire, created, finish], {'exact': 'A'}, 0, 20)
        self.assertEqual(result[0]['ready'], 0)
        with self.assertRaisesRegex(ValueError, 'acquisition/release'):
            audit['operations']([created, finish], {'exact': 'A'}, 0, 20)
        with self.assertRaisesRegex(ValueError, 'No exact-context'):
            audit['operations']([acquire, created, finish], {'act': 'A'}, 0, 20)
        with self.assertRaisesRegex(ValueError, 'causality'):
            audit['operations']([{**acquire, 'queued_ms': 6}, created, finish], {'exact': 'A'}, 0, 20)


if __name__ == '__main__':
    unittest.main()
