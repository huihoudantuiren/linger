import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


spec = importlib.util.spec_from_file_location('phase2_computer', Path(__file__).with_name('phase2-computer.py'))
computer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(computer)


class ComputerTemporaryRootTests(unittest.TestCase):
    def test_saved_private_root_survives_later_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chosen = computer.computer_temp_root(root, root / 'short')
            self.assertEqual(chosen.stat().st_mode & 0o777, 0o700)
            (root / 'environment.json').write_text(json.dumps({'TMPDIR': str(chosen)}))
            self.assertEqual(computer.computer_temp_root(root), chosen)
            self.assertFalse((root / 'tmp').exists())

    def test_refuses_shared_or_symlink_root_without_changing_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / 'shared'
            shared.mkdir(mode=0o755)
            shared.chmod(0o755)
            with self.assertRaises(ValueError):
                computer.computer_temp_root(root, shared)
            self.assertEqual(shared.stat().st_mode & 0o777, 0o755)
            private = root / 'private'
            private.mkdir(mode=0o700)
            link = root / 'link'
            link.symlink_to(private, target_is_directory=True)
            with self.assertRaises(ValueError):
                computer.computer_temp_root(root, link)


if __name__ == '__main__':
    unittest.main()
