"""Offline safety/accounting checks. Synthetic fixtures are never benchmark evidence."""
import importlib.util
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location('matrix', Path(__file__).with_name('real-benchmark-matrix.py'))
MATRIX = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MATRIX)
BENCH = MATRIX.bench


class MatrixPlan(unittest.TestCase):
    def test_unique_counterbalanced_cells_and_reusable_smoke(self):
        cells = MATRIX.matrix_cells()
        self.assertEqual(len(cells), 45)
        self.assertEqual(len({cell['id'] for cell in cells}), 45)
        self.assertEqual([cell['strategy'] for cell in cells[:3]], ['native', 'dynamic', 'proposed'])
        self.assertTrue(all(cell['repeat'] == 1 and cell['scenario'] == 'queued-urgent' for cell in cells[:3]))
        for position in range(3):
            counts = [sum(order[position] == strategy for order in MATRIX.ORDERS) for strategy in BENCH.STRATEGIES]
            self.assertLessEqual(max(counts) - min(counts), 1)

    def test_strategy_environment_preserves_actual_settings_and_clears_metrics(self):
        original = {'AGENT_HOME': '/owned/agent', 'UNRELATED': 'preserved',
                    'AGENT_DYNAMIC_SCHEDULING_METRICS_URL': 'http://127.0.0.1:8031/metrics',
                    'AGENT_DYNAMIC_SCHEDULING_POLICY': '{"priority":{}}'}
        for strategy in BENCH.STRATEGIES:
            actual = MATRIX.strategy_environment(original, strategy)
            self.assertEqual(actual['UNRELATED'], 'preserved')
            self.assertNotIn('AGENT_DYNAMIC_SCHEDULING_METRICS_URL', actual)
            self.assertEqual(MATRIX.strategy_of(actual), strategy)
        self.assertIn('AGENT_DYNAMIC_SCHEDULING_METRICS_URL', original)

    def test_refuses_unrelated_recorded_process(self):
        with tempfile.TemporaryDirectory(dir=MATRIX.REPO / '.linger-runtime') as root:
            stack = Path(root)
            (stack / 'state.json').write_text(json.dumps({'processes': {'node-services': os.getpid()}}))
            (stack / 'environment.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'exact owned'):
                MATRIX.owned_process(MATRIX.REPO, stack)

    def test_pid_identity_change_prevents_signal(self):
        args = SimpleNamespace(stack=Path('/unused'), computer=Path('/unused'), logs=Path('/unused'),
                               slot_observations=Path('/unused'), proxy_health='http://127.0.0.1/healthz')
        before = {'pid': 42, 'start_ticks': '1', 'environment': {'AGENT_DYNAMIC_SCHEDULING_ENABLED': 'true'}}
        after = {**before, 'start_ticks': '2'}
        with patch.object(MATRIX, 'owned_process', side_effect=[before, after]), \
                patch.object(BENCH, 'verify_strategy', return_value={}), \
                patch.object(BENCH, 'verify_idle', return_value={'continuous_quiet_seconds': 16}), \
                patch.object(MATRIX, 'local_json', return_value={'active_requests': 0}), \
                patch.object(MATRIX, 'shared_load', return_value='clear'), \
                patch.object(MATRIX.os, 'pidfd_open', create=True) as descriptor:
            with self.assertRaisesRegex(ValueError, 'changed during quiescence'):
                MATRIX.restart_strategy(args, None, 'native', lambda *a, **k: None, MATRIX.time.monotonic() + 300)
            descriptor.assert_not_called()

    def test_proxy_activity_prevents_even_same_strategy_handoff(self):
        args = SimpleNamespace(stack=Path('/unused'), computer=Path('/unused'), logs=Path('/unused'), proxy_health='http://127.0.0.1/healthz')
        before = {'environment': {'AGENT_DYNAMIC_SCHEDULING_ENABLED': 'true'}}
        with patch.object(MATRIX, 'owned_process', return_value=before), \
                patch.object(BENCH, 'verify_strategy', return_value={}), \
                patch.object(BENCH, 'verify_idle', return_value={}), \
                patch.object(MATRIX, 'local_json', return_value={'active_requests': 1}), \
                patch.object(MATRIX.os, 'pidfd_open', create=True) as descriptor:
            with self.assertRaisesRegex(ValueError, 'zero active'):
                MATRIX.restart_strategy(args, None, 'proposed', lambda *a, **k: None, MATRIX.time.monotonic() + 300)
            descriptor.assert_not_called()

    def test_shared_load_distinguishes_owned_work_and_idle_endpoint(self):
        rows = [{'at_ms': value, 'active_slots': 1, 'active_nonzero_temperature_slots': 0} for value in range(0, 15001, 5000)]
        self.assertEqual(MATRIX.shared_load(rows, 15000), 'clear')
        self.assertEqual(MATRIX.shared_load(rows, 15000, idle_seconds=15), 'persistent_endpoint_load_while_owned_runtime_idle')
        self.assertEqual(MATRIX.shared_load(rows, 30000), 'observations_unavailable')
        rows = [{'at_ms': value, 'active_slots': 1, 'active_nonzero_temperature_slots': 1} for value in range(0, 25001, 5000)]
        self.assertEqual(MATRIX.shared_load(rows, 25000), 'persistent_nonzero_temperature_load')

    def test_passed_resume_requires_unchanged_proof_and_correct_cell(self):
        cell = MATRIX.matrix_cells(1)[0]
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            directory = output / 'DYNAMIC-BENCH-TEST'
            directory.mkdir()
            (directory / 'trial.ndjson').write_text('{}\n')
            (directory / 'proof.json').write_text(json.dumps({'status': 'passed', 'label': directory.name}))
            (directory / 'metrics.json').write_text(json.dumps({**cell, 'status': 'verified', 'label': directory.name}))
            cell['attempts'].append({'status': 'verified', 'label': directory.name,
                'sha256': {name: MATRIX.digest(directory / name) for name in ('trial.ndjson', 'proof.json', 'metrics.json')}})
            self.assertTrue(MATRIX.verified_cell(cell, output))
            (directory / 'proof.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'evidence changed'):
                MATRIX.verified_cell(cell, output)

    def test_private_archive_preserves_exact_log_bytes_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as root:
            stack = Path(root)
            logs = stack / 'logs'
            logs.mkdir()
            payload = b'{"event":"native.fixture"}\n{"partial":'
            (logs / 'events.ndjson').write_bytes(payload)
            args = SimpleNamespace(stack=stack, logs=logs)
            record = MATRIX.archive_native_logs(args, 'DYNAMIC-BENCH-FIXTURE')
            archive = stack / record['private_archive']
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            self.assertEqual(record['sha256'], MATRIX.digest(archive))
            with tarfile.open(archive) as bundle:
                self.assertEqual(bundle.getnames(), ['events.ndjson'])
                self.assertEqual(bundle.extractfile('events.ndjson').read(), payload)
            with self.assertRaises(FileExistsError):
                MATRIX.archive_native_logs(args, 'DYNAMIC-BENCH-FIXTURE')

    def test_private_archive_rejects_symlink_inputs(self):
        with tempfile.TemporaryDirectory() as root:
            stack = Path(root)
            logs = stack / 'logs'
            logs.mkdir()
            (stack / 'outside').write_text('unrelated')
            (logs / 'linked.ndjson').symlink_to(stack / 'outside')
            with self.assertRaisesRegex(ValueError, 'owned regular'):
                MATRIX.archive_native_logs(SimpleNamespace(stack=stack, logs=logs), 'DYNAMIC-BENCH-FIXTURE')


class ExecutionGuards(unittest.TestCase):
    def fixture(self, root):
        root = Path(root)
        args = SimpleNamespace(output=root / 'output', computer=root / 'computer', stack=root / 'stack',
            account=root / 'account.json', runtime_config=root / 'runtime.json', computer_state=root / 'state',
            logs=root / 'logs', requests=root / 'requests.jsonl', gpu_observations=root / 'gpu.jsonl',
            slot_observations=root / 'slots.jsonl', proxy_health='http://127.0.0.1/healthz',
            phase='full', repetitions=1, resume=False, wall_seconds=5400, trial_timeout=600)
        for path in (args.output, args.computer, args.stack, args.logs):
            path.mkdir(mode=0o700)
        # The invoking TMPDIR may be intentionally long. Socket-root fixtures
        # need their own short, private directory regardless of that setting.
        private_temp = self.enterContext(tempfile.TemporaryDirectory(prefix='lb-', dir=Path.home()))
        args.account.write_text('{}')
        args.runtime_config.write_text('{"model":"fixture/model"}')
        (args.computer / 'environment.json').write_text(json.dumps({'TMPDIR': private_temp}))
        args.requests.write_text(json.dumps({'event': 'proxy_started', 'measurement_epoch': 'fixture',
            'max_tokens': 1024, 'concurrency': 1, 'upstream': 'http://127.0.0.1:8031/v1'}) + '\n')
        return args

    def patched(self, stack):
        stack.enter_context(patch.object(MATRIX, 'source_fingerprint', return_value={'fixture': True}))
        stack.enter_context(patch.object(MATRIX, 'local_json', return_value={'measurement_epoch': 'fixture',
            'active_requests': 0, 'maximum': 2000, 'requests_started': 0}))
        stack.enter_context(patch.object(MATRIX.native, 'Client', return_value=object()))
        stack.enter_context(patch.object(MATRIX, 'shared_load', return_value='clear'))
        stack.enter_context(patch.object(MATRIX, 'archive_native_logs', return_value={'fixture': True}))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def test_configuration_mutation_during_transition_prevents_launch(self):
        for filename in ('environment', 'account', 'runtime'):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as root, ExitStack() as stack:
                args = self.fixture(root)
                self.patched(stack)
                target = {'environment': args.computer / 'environment.json', 'account': args.account,
                          'runtime': args.runtime_config}[filename]
                stack.enter_context(patch.object(MATRIX, 'restart_strategy', side_effect=lambda *a, **k: target.write_text('{}\n')))
                child = stack.enter_context(patch.object(MATRIX.subprocess, 'Popen'))
                with self.assertRaisesRegex(ValueError, 'changed within'):
                    MATRIX.execute_matrix(args)
                child.assert_not_called()
                manifest = json.loads((args.output / 'matrix.json').read_text())
                self.assertEqual(manifest['status'], 'stopped_private_configuration_changed')
                self.assertFalse(any(cell['attempts'] for cell in manifest['cells']))
                self.assertFalse(manifest['invocations'][-1]['private_configuration_unchanged'])

    def test_environment_mutation_during_trial_cannot_accept_successful_child(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            args = self.fixture(root)
            self.patched(stack)
            stack.enter_context(patch.object(MATRIX, 'restart_strategy'))
            def finished():
                (args.computer / 'environment.json').write_text('{}\n')
                return 0
            stack.enter_context(patch.object(MATRIX.subprocess, 'Popen', return_value=SimpleNamespace(returncode=0, poll=finished)))
            MATRIX.execute_matrix(args)
            manifest = json.loads((args.output / 'matrix.json').read_text())
            self.assertEqual(manifest['cells'][0]['attempts'][0]['status'], 'failed_private_configuration_changed')
            self.assertNotIn('sha256', manifest['cells'][0]['attempts'][0])
            self.assertEqual(manifest['invocations'][-1]['restoration']['status'], 'skipped')

    def test_private_capacity_thresholds_do_not_treat_shared_tmp_as_owned(self):
        def sample(bytes_available, inodes=10000):
            return SimpleNamespace(f_bavail=bytes_available, f_frsize=1, f_favail=inodes)
        for private, expected in ((sample(1024 ** 3), False), (sample(1024 ** 3 - 1), True),
                                  (sample(1024 ** 3, 9999), True)):
            with patch.object(MATRIX.os, 'statvfs', side_effect=[private, sample(0, 0)]):
                result = MATRIX.temp_capacity(Path('/private'))
            self.assertEqual(result['private_capacity_low'], expected)
            self.assertEqual(result['shared_tmp_interference']['available_bytes'], 0)
            self.assertNotIn('/private', json.dumps(result))

    def test_low_capacity_finishes_current_success_then_stops_before_next_cell(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            args = self.fixture(root)
            self.patched(stack)
            restart = stack.enter_context(patch.object(MATRIX, 'restart_strategy'))
            stack.enter_context(patch.object(MATRIX, 'temp_capacity', side_effect=[
                {'private_capacity_low': False}, {'private_capacity_low': False}, {'private_capacity_low': True}]))
            stack.enter_context(patch.object(MATRIX.time, 'sleep'))
            def child(command, **kwargs):
                directory = args.output / command[command.index('--label') + 1]
                directory.mkdir()
                for name in ('trial.ndjson', 'proof.json', 'metrics.json'):
                    (directory / name).write_text('{"synthetic_unit_fixture":true}')
                polls = iter((None, 0))
                return SimpleNamespace(returncode=0, poll=lambda: next(polls))
            launch = stack.enter_context(patch.object(MATRIX.subprocess, 'Popen', side_effect=child))
            stack.enter_context(patch.object(MATRIX, 'verified_cell', side_effect=lambda cell, *a: any(
                attempt['status'] == 'verified' for attempt in cell['attempts'])))
            stack.enter_context(patch.object(BENCH, 'validate_trial_result'))
            MATRIX.execute_matrix(args)
            manifest = json.loads((args.output / 'matrix.json').read_text())
            self.assertEqual(manifest['status'], 'stopped_private_temp_capacity')
            self.assertEqual(manifest['cells'][0]['attempts'][0]['status'], 'verified')
            self.assertFalse(any(cell['attempts'] for cell in manifest['cells'][1:]))
            launch.assert_called_once()
            self.assertEqual(restart.call_args_list[-1].args[2], 'proposed')

    def test_short_private_temp_and_environment_binding_reject_unsafe_paths(self):
        with tempfile.TemporaryDirectory() as root:
            args = self.fixture(root)
            environment = args.computer / 'environment.json'
            fingerprint = MATRIX.computer_environment_digest(args.computer)
            private_temp = Path(json.loads(environment.read_text())['TMPDIR'])
            self.assertEqual(MATRIX.private_temp_root(args.computer), private_temp)
            private_temp.chmod(0o755)
            with self.assertRaisesRegex(ValueError, 'private, owned'):
                MATRIX.private_temp_root(args.computer)
            environment.write_text('{}\n')
            with self.assertRaisesRegex(ValueError, 'environment changed'):
                MATRIX.computer_environment_digest(args.computer, fingerprint)
            environment.unlink()
            environment.symlink_to(args.account)
            with self.assertRaisesRegex(ValueError, 'owned regular file'):
                MATRIX.computer_environment_digest(args.computer)

    def test_insufficient_wall_budget_stops_without_shortened_trial(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            args = self.fixture(root)
            self.patched(stack)
            args.wall_seconds = 600
            stack.enter_context(patch.object(MATRIX, 'restart_strategy'))
            child = stack.enter_context(patch.object(MATRIX.subprocess, 'Popen'))
            MATRIX.execute_matrix(args)
            child.assert_not_called()
            manifest = json.loads((args.output / 'matrix.json').read_text())
            self.assertEqual(manifest['status'], 'stopped_wall_budget')
            self.assertFalse(any(cell['attempts'] for cell in manifest['cells']))
            with self.assertRaisesRegex(ValueError, 'full trial'):
                MATRIX.trial_command(args, MATRIX.matrix_cells(1)[0], 'fixture', 1199)
            command = MATRIX.trial_command(args, MATRIX.matrix_cells(1)[0], 'fixture', 1200)
            self.assertEqual(command[command.index('--timeout') + 1], '600')


class Accounting(unittest.TestCase):
    def test_evidence_formatter_preserves_data_and_stabilizes_hash(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'proof.json'
            value = {'kind': 'synthetic-unit-fixture', 'checks': [{'passed': True}], 'numbers': [1, 2, 3]}
            path.write_text(json.dumps(value))
            BENCH.canonical_json(path, MATRIX.REPO)
            first = MATRIX.digest(path)
            self.assertEqual(json.loads(path.read_text()), value)
            BENCH.canonical_json(path, MATRIX.REPO)
            self.assertEqual(MATRIX.digest(path), first)

    def test_evidence_formatter_cannot_change_data_before_acceptance(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'proof.json'
            path.write_text('{"passed":false}')
            with patch.object(BENCH.subprocess, 'run', side_effect=lambda *a, **k: path.write_text('{"passed":true}')):
                with self.assertRaisesRegex(ValueError, 'changed evidence data'):
                    BENCH.canonical_json(path, MATRIX.REPO)

    def test_native_provider_prefix_does_not_change_wire_model_path(self):
        self.assertEqual(BENCH.wire_model_id({'model': 'phase2-local/./models/Qwen.gguf'}), './models/Qwen.gguf')
        with self.assertRaisesRegex(ValueError, 'provider/model'):
            BENCH.wire_model_id({'model': 'ambiguous'})

    def test_workflow_separates_meta_task_callback_and_partial_usage(self):
        def request(number, kind='native_runtime', labels=None, usage=True):
            return {'event': 'finished', 'number': number, 'measurement_epoch': 'epoch',
                    'received_at_ms': number, 'started_at_ms': number, 'ended_at_ms': number + 1,
                    'caller_class': kind, 'labels': labels or ['DYNAMIC-BENCH-TEST-A'],
                    'usage': {'total_tokens': 100, 'prompt_tokens_details': {'cached_tokens': 40}} if usage else None}
        rows = [request(1), request(2), request(3, usage=False), request(4, 'semantic_controller'), request(5, labels=['other'])]
        proof = {'label': 'DYNAMIC-BENCH-TEST', 'model_requests': [rows[1]]}
        trial = [{'event': 'workflow_started', 'at_ms': 0}, {'event': 'post_trial_quiescence_verified', 'at_ms': 10}]
        result = BENCH.workflow_metrics(proof, trial, rows)
        self.assertEqual(result['task_requests']['total_tokens'], 100)
        self.assertEqual(result['non_task_requests']['request_count'], 2)
        self.assertIsNone(result['all_attributed_native_requests']['total_tokens'])
        self.assertEqual(result['all_attributed_native_requests']['observed_cached_tokens_with_available_usage'], 80)
        self.assertEqual(result['unattributed_native_requests_in_window'], 1)
        with self.assertRaisesRegex(ValueError, 'missing verified Task'):
            BENCH.workflow_metrics(proof, trial, rows[:1])

    def test_deadlines_use_prescribed_request_time_not_completion(self):
        proof = {'status': 'passed', 'tasks': {}, 'operations': {}, 'model_requests': [], 'cost_aware_preemptions': []}
        for index, suffix in enumerate('ABC', 1):
            proof['tasks'][suffix] = {'id': suffix, 'created_at': '1970-01-01T00:00:00Z'}
            proof['operations'][suffix] = {'task': suffix, 'created_at_ms': 2000 * index,
                'release': {'time': '1970-01-01T00:00:40Z', 'outcome': 'operation.completed'}}
            proof['model_requests'].append({'task': suffix, 'requested_model': 'fixture', 'parameters': {'temperature': 0, 'max_tokens': 1024}, 'usage': {'total_tokens': 100}})
        trial = [{'event': 'priority_event', 'task_id': 'C', 'requested_at_ms': 1000,
                  'committed_at_ms': 1100, 'deadline_at_ms': 31000}]
        result = BENCH.trial_metrics(proof, trial)
        self.assertEqual(result['deadline_tasks'], 1)
        self.assertEqual(result['deadline_misses'], 1)
        self.assertEqual(result['deadline_miss_rate'], 1)
        self.assertEqual(result['urgent_tasks'][0]['deadline_lateness_ms'], 9000)
        self.assertEqual(result['urgent_tasks'][0]['completion_latency_ms'], 39000)
        self.assertEqual(result['urgent_tasks'][0]['completion_from_acknowledgement_ms'], 38900)
        # Admission during the request is legitimate: the commit is not observed.
        trial[0]['committed_at_ms'] = 7000
        result = BENCH.trial_metrics(proof, trial)
        self.assertEqual(result['urgent_tasks'][0]['admission_latency_ms'], 5000)
        self.assertEqual(result['urgent_tasks'][0]['admission_from_acknowledgement_ms'], -1000)
        trial[0]['requested_at_ms'] = 6001
        with self.assertRaisesRegex(ValueError, 'before the controlled request'):
            BENCH.trial_metrics(proof, trial)

    def test_unfinished_upstream_request_prevents_complete_cost_claim(self):
        request = {'event': 'started', 'number': 1, 'measurement_epoch': 'new-epoch',
                   'received_at_ms': 2, 'started_at_ms': 2, 'labels': ['DYNAMIC-BENCH-TEST-A']}
        proof = {'label': 'DYNAMIC-BENCH-TEST', 'model_requests': [], 'operations': {
            'A': {'created_at_ms': 1, 'release': {'time': '1970-01-01T00:00:00.005Z'}}}}
        trial = [{'event': 'workflow_started', 'at_ms': 0}, {'event': 'post_trial_quiescence_verified', 'at_ms': 10}]
        result = BENCH.workflow_metrics(proof, trial, [request])
        self.assertEqual(result['unfinished_attributed_requests'], 1)
        self.assertEqual(result['task_requests']['request_count'], 1)
        self.assertIsNone(result['task_requests']['total_tokens'])
        self.assertIsNone(result['all_attributed_native_requests']['cached_prompt_tokens'])

    def test_live_reader_ignores_only_unterminated_tail(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'events.ndjson'
            path.write_text('{"valid":true}\n{"partial":')
            self.assertEqual(BENCH.read_rows(path), [{'valid': True}])
            path.write_text('{"valid":true}\ninvalid\n')
            with self.assertRaises(json.JSONDecodeError):
                BENCH.read_rows(path)


class SummaryAcceptance(unittest.TestCase):
    def evidence(self, output, label):
        cell = MATRIX.matrix_cells(1)[0]
        directory = output / label
        directory.mkdir()
        configuration = {'dynamic_enabled': False}
        row = {'event': 'benchmark_configuration', 'label': label,
               **{key: cell[key] for key in ('strategy', 'scenario', 'repeat')}, 'configuration': configuration}
        (directory / 'trial.ndjson').write_text(json.dumps(row) + '\n')
        proof = {'kind': 'real_linger_pi_local_llm', 'status': 'passed', 'label': label,
                 'checks': [{'name': 'synthetic acceptance unit fixture', 'passed': True}]}
        (directory / 'proof.json').write_text(json.dumps(proof))
        result = {key: row[key] for key in ('label', 'strategy', 'scenario', 'repeat', 'configuration')}
        result.update(status='verified', metrics={}, evidence_sha256={name: MATRIX.digest(directory / name) for name in ('trial.ndjson', 'proof.json')})
        (directory / 'metrics.json').write_text(json.dumps(result))
        attempt = {'status': 'verified', 'label': label,
                   'sha256': {name: MATRIX.digest(directory / name) for name in ('trial.ndjson', 'proof.json', 'metrics.json')}}
        return cell, attempt, directory

    def test_matrix_rejects_failed_child_metrics_and_orphans(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            cell, accepted, _ = self.evidence(output, 'DYNAMIC-BENCH-ACCEPTED')
            _, rejected, _ = self.evidence(output, 'DYNAMIC-BENCH-REJECTED')
            rejected['status'] = 'failed_source_changed'
            self.evidence(output, 'DYNAMIC-BENCH-ORPHAN')
            cell['attempts'] = [accepted, rejected, {'status': 'observer_interrupted', 'label': 'DYNAMIC-BENCH-INTERRUPTED'}]
            (output / 'matrix.json').write_text(json.dumps({'version': 1, 'status': 'stopped_source_changed', 'cells': [cell]}))
            trials, counts = BENCH.summary_trials(output)
            self.assertEqual([trial['label'] for trial in trials], ['DYNAMIC-BENCH-ACCEPTED'])
            self.assertEqual(counts['attempted_trials'], 3)
            self.assertEqual(counts['failed_trials'], 1)
            self.assertEqual(counts['interrupted_trials'], 1)
            self.assertEqual(counts['unaccepted_metric_files'], 2)

    def test_matrix_accepted_hash_change_is_not_summarized(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            cell, attempt, directory = self.evidence(output, 'DYNAMIC-BENCH-ACCEPTED')
            cell['attempts'] = [attempt]
            (output / 'matrix.json').write_text(json.dumps({'version': 1, 'status': 'complete', 'cells': [cell]}))
            (directory / 'metrics.json').write_text((directory / 'metrics.json').read_text() + '\n')
            with self.assertRaisesRegex(ValueError, 'hash'):
                BENCH.summary_trials(output)

    def test_standalone_requires_matching_native_proof_and_configuration(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            _, _, directory = self.evidence(output, 'DYNAMIC-BENCH-STANDALONE')
            trials, counts = BENCH.summary_trials(output)
            self.assertEqual(len(trials), 1)
            self.assertEqual(counts['attempted_trials'], 1)
            path = directory / 'metrics.json'
            metrics = json.loads(path.read_text())
            metrics['configuration'] = {'dynamic_enabled': True}
            path.write_text(json.dumps(metrics))
            with self.assertRaisesRegex(ValueError, 'controlled trial configuration'):
                BENCH.summary_trials(output)


if __name__ == '__main__':
    unittest.main()
