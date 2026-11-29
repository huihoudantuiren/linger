"""The public evidence checker must reject tampering and false paired metrics."""
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('published', Path(__file__).with_name('check-published-data.py'))
published = importlib.util.module_from_spec(spec)
spec.loader.exec_module(published)


class PublishedDataTests(unittest.TestCase):
    def test_reviewed_public_data(self):
        result = published.verify()
        self.assertEqual((result['attempts'], result['accepted']), (45, 34))

    def test_changed_bytes_fail_integrity(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'data'
            shutil.copytree(published.DEFAULT, directory)
            with (directory / 'trials.csv').open('a') as stream:
                stream.write('\n')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                published.verify(directory)

    def test_rehashed_false_improvement_fails_arithmetic(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'data'
            shutil.copytree(published.DEFAULT, directory)
            data = published.rows(directory, 'paired.csv')
            data[0]['relative_change_percent'] = '99'
            with (directory / 'paired.csv').open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(data[0]))
                writer.writeheader()
                writer.writerows(data)
            manifest = json.loads((directory / 'provenance.json').read_text())
            manifest['files']['paired.csv']['published_sha256'] = hashlib.sha256((directory / 'paired.csv').read_bytes()).hexdigest()
            (directory / 'provenance.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'arithmetic differs'):
                published.verify(directory)


if __name__ == '__main__':
    unittest.main()
