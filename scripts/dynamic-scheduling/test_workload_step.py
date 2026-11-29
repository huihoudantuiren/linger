"""Offline checks for fixture scope and duplicate-effect detection, not live acceptance."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('workload_step', Path(__file__).with_name('workload-step.py'))
workload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workload)


class WorkloadFixtureTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cwd = Path.cwd()
        self.workspace = self.root / 'workspace'
        (self.workspace / 'playground').mkdir(parents=True)
        self.actual = self.root / 'actual-task'
        self.actual.mkdir()
        (self.workspace / 'playground' / 'task-1').symlink_to(self.actual, target_is_directory=True)
        self.manifest = self.root / 'input.json'
        self.manifest.write_text(json.dumps({'version': 1, 'tasks': {'DYNAMIC-E2E-UNIT-A': {
            'task_id': 'task-1', 'steps': 2, 'context_directory': str(self.workspace),
            'canonical_directory': str(self.actual)}}}))
        os.chdir(self.workspace)

    def tearDown(self):
        os.chdir(self.cwd)
        self.temp.cleanup()

    def step(self):
        return workload.execute(self.manifest, 'DYNAMIC-E2E-UNIT-A',
                                'A real stage waits for its available resource.', delay=0)

    def test_stages_are_distinct_and_completion_cannot_repeat_effects(self):
        self.assertFalse(self.step()['completed'])
        self.assertTrue(self.step()['completed'])
        files = {p.name: p.read_bytes() for p in (self.actual / 'DYNAMIC-E2E-UNIT-A').iterdir()}
        self.assertEqual(self.step()['writes'], 0)
        self.assertEqual(files, {p.name: p.read_bytes() for p in (self.actual / 'DYNAMIC-E2E-UNIT-A').iterdir()})
        self.assertEqual([line.split('\t')[0] for line in files['events.tsv'].decode().splitlines()], ['1', '2'])

    def test_meta_or_another_task_cannot_rewrite_output(self):
        os.chdir(self.root)
        with self.assertRaisesRegex(ValueError, 'actual native Task Context'):
            self.step()
        self.assertEqual(list(self.actual.iterdir()), [])

    def test_missing_final_result_is_not_reported_complete(self):
        self.step()
        self.step()
        (self.actual / 'DYNAMIC-E2E-UNIT-A' / 'result.txt').unlink()
        with self.assertRaisesRegex(ValueError, 'Final result is missing'):
            self.step()

    def test_partial_failure_is_preserved_not_silently_repaired(self):
        directory = self.actual / 'DYNAMIC-E2E-UNIT-A'
        directory.mkdir()
        (directory / 'stage-1.txt').write_text('partial effect')
        with self.assertRaisesRegex(ValueError, 'Uncommitted stage'):
            self.step()
        self.assertEqual((directory / 'stage-1.txt').read_text(), 'partial effect')
        self.assertFalse((directory / 'events.tsv').exists())

    def test_duplicate_journal_is_never_deduplicated(self):
        directory = self.actual / 'DYNAMIC-E2E-UNIT-A'
        directory.mkdir()
        log = directory / 'events.tsv'
        log.write_text('1\tfirst\n1\tduplicate\n')
        with self.assertRaisesRegex(ValueError, 'inconsistent'):
            self.step()
        self.assertEqual(log.read_text(), '1\tfirst\n1\tduplicate\n')

    def status(self):
        return workload.inspect_committed(self.manifest, 'DYNAMIC-E2E-UNIT-A')

    def snapshot(self):
        return {str(path.relative_to(self.actual)): path.read_bytes()
                for path in self.actual.rglob('*') if path.is_file()}

    def test_inspection_of_new_workload_does_not_create_directory(self):
        self.assertEqual(self.status()['next_stage'], 1)
        self.assertEqual(list(self.actual.iterdir()), [])

    def test_lost_tool_acknowledgement_recovers_from_committed_effects_read_only(self):
        self.step()  # The tool effect exists even if its response was lost.
        before = self.snapshot()
        state = self.status()
        self.assertEqual((state['committed_stages'], state['next_stage'], state['writes']), (1, 2, 0))
        self.assertEqual(before, self.snapshot())
        self.step()
        before = self.snapshot()
        self.assertTrue(self.status()['completed'])
        self.assertIsNone(self.status()['next_stage'])
        self.assertEqual(self.status()['result'], './playground/task-1/DYNAMIC-E2E-UNIT-A/result.txt')
        self.assertEqual(Path(self.status()['result']).resolve(), self.actual / 'DYNAMIC-E2E-UNIT-A/result.txt')
        self.assertEqual(before, self.snapshot())

    def test_status_refuses_partial_effect_and_does_not_repair(self):
        root = self.actual / 'DYNAMIC-E2E-UNIT-A'
        root.mkdir()
        (root / 'stage-1.txt').write_text('partial effect')
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'Uncommitted'):
            self.status()
        self.assertEqual(before, self.snapshot())

    def test_status_refuses_partial_journal_missing_stage_and_missing_final(self):
        self.step()
        root = self.actual / 'DYNAMIC-E2E-UNIT-A'
        journal = root / 'events.tsv'
        original = journal.read_text()
        journal.write_text(original.rstrip('\n'))
        with self.assertRaisesRegex(ValueError, 'Partial effect journal'):
            self.status()
        journal.write_text(original)
        stage = root / 'stage-1.txt'
        original_stage = stage.read_bytes()
        stage.unlink()
        with self.assertRaisesRegex(ValueError, 'missing stage'):
            self.status()
        stage.write_bytes(original_stage)
        self.step()
        (root / 'result.txt').unlink()
        with self.assertRaisesRegex(ValueError, 'Final result'):
            self.status()

    def test_status_requires_actual_native_context(self):
        os.chdir(self.root)
        with self.assertRaisesRegex(ValueError, 'native Task Context'):
            self.status()
        self.assertEqual(list(self.actual.iterdir()), [])

    def test_literal_prompt_placeholder_cannot_commit_a_stage(self):
        with self.assertRaisesRegex(ValueError, 'placeholder'):
            workload.execute(self.manifest, 'DYNAMIC-E2E-UNIT-A',
                             'ONE ORIGINAL SENTENCE ABOUT SCHEDULING', delay=0)
        self.assertEqual(self.snapshot(), {})
        self.assertEqual(self.status()['next_stage'], 1)


if __name__ == '__main__':
    unittest.main()
