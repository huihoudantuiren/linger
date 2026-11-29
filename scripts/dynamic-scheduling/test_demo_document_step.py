import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('document_demo', Path(__file__).with_name('demo-document-step.py'))
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class DocumentStepTests(unittest.TestCase):
    def test_native_scope_and_exact_paragraph_assembly(self):
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            context = root / 'context'
            canonical = root / 'task'
            canonical.mkdir()
            (context / 'playground').mkdir(parents=True)
            (context / 'playground' / 'unit-task').symlink_to(canonical, target_is_directory=True)
            corpus = root / 'corpus.txt'
            corpus.write_text('Unit input source only.')
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({'version': 1, 'corpus_file': str(corpus), 'tasks': {'Unit-A': {
                'task_id': 'unit-task', 'context_directory': str(context), 'canonical_directory': str(canonical),
                'steps': 1, 'sections': ['Observed result'], 'document_title': 'Unit document', 'document_filename': 'unit.md'}}}))
            with self.assertRaises(ValueError):
                demo.run(manifest, 'Unit-A')
            try:
                os.chdir(context)
                self.assertEqual(demo.run(manifest, 'Unit-A')['source_corpus'], corpus.read_text())
                sentence = 'The unit test records this original paragraph exactly [S1]. ' * 12
                sentence = sentence.strip()
                self.assertGreater(len(sentence), 400)
                with self.assertRaises(ValueError):
                    demo.workload.execute(manifest, 'Unit-A', sentence, delay=0)
                with patch.object(demo.workload.time, 'sleep'):
                    first = demo.run(manifest, 'Unit-A', sentence)
                artifact = Path(first['document'])
                self.assertEqual(artifact.read_text(), '# Unit document\n\n## Observed result\n\n' + sentence + '\n')
                journal = canonical / 'Unit-A/events.tsv'
                before = journal.read_bytes()
                repeated = demo.run(manifest, 'Unit-A', sentence)
                self.assertTrue(repeated['already_complete'])
                self.assertEqual(journal.read_bytes(), before)
                artifact.write_text('Unexpected external alteration')
                with self.assertRaises(ValueError):
                    demo.run(manifest, 'Unit-A', sentence)
            finally:
                os.chdir(previous)


if __name__ == '__main__':
    unittest.main()
