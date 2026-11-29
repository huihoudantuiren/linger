"""Protocol regressions; no network, model requests or synthetic performance claims."""
import importlib.util
import json
from pathlib import Path
import shlex
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('research', Path(__file__).with_name('research-protocol.py'))
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)
audit = research.module('research_audit_test', 'research-audit.py')


class ResearchProtocolTest(unittest.TestCase):
    def test_three_exact_native_creation_commands_and_safe_quoting(self):
        prompt = research.preparation('DYNAMIC-BENCH-UNIT', 6, Path("/owned/path with space/input's.json"))
        lines = prompt.splitlines()[1:]
        self.assertEqual(len(lines), 3)
        for suffix, line in zip('ABC', lines):
            tokens = shlex.split(line)
            self.assertEqual(tokens[:4], ['teamhub', 'task', 'create', '--name'])
            self.assertEqual(tokens[4:6], [f'DYNAMIC-BENCH-UNIT-{suffix}', '--requirement-file'])
            self.assertEqual(len(tokens), 7)
            self.assertEqual(tokens[-1], f"/owned/path with space/input's.requirement-{suffix}.txt")
            requirement = research.task_requirements('DYNAMIC-BENCH-UNIT', 6, Path("/owned/path with space/input's.json"))[suffix]
            status_command = requirement.split('`')[1]
            status_tokens = shlex.split(status_command)
            self.assertEqual(status_tokens[status_tokens.index('--manifest') + 1], "/owned/path with space/input's.json")
            self.assertEqual(status_tokens[-1], '--status')

    def test_delivery_and_recovery_no_longer_conflict_with_native_contract(self):
        prompt = research.preparation('DYNAMIC-BENCH-UNIT', 6, Path('/owned/input.json'))
        self.assertIn('read its actual result.txt', prompt)
        self.assertIn('teamhub message send --attach', prompt)
        self.assertNotIn('acknowledge it with one short shell', prompt)
        self.assertNotIn('If any tool fails, stop', prompt)
        for requirement in research.task_requirements('DYNAMIC-BENCH-UNIT', 6, Path('/owned/input.json')).values():
            self.assertIn('confirmed committed state', requirement)
            self.assertIn('partial effect, stop', requirement)

    def test_long_requirements_use_private_immutable_inputs_and_short_native_commands(self):
        with tempfile.TemporaryDirectory() as root:
            manifest = Path(root) / 'input.json'
            prompt = research.prepare_inputs('DYNAMIC-BENCH-UNIT', 6, manifest)
            for suffix, requirement in research.task_requirements('DYNAMIC-BENCH-UNIT', 6, manifest).items():
                path = research.requirement_path(manifest, suffix)
                self.assertEqual(path.read_text(), requirement)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn(requirement, prompt)
            self.assertFalse(manifest.exists())  # Inputs cannot fabricate Task identity/state.
            self.assertLess(sum(len(line) for line in prompt.splitlines()[1:]), 1000)
            with self.assertRaises(FileExistsError):
                research.prepare_inputs('DYNAMIC-BENCH-UNIT', 6, manifest)

    def test_all_arms_are_balanced_offline_and_pilot_is_not_comparison(self):
        plan = research.plan()
        for position in range(4):
            self.assertEqual({row[position] for row in plan['matrix_order']}, set(research.POLICIES))
        self.assertFalse(plan['pilot_comparison'])
        self.assertEqual(plan['status'], 'planned_not_executed')

    def test_delivery_requires_exact_bytes_expected_author_and_no_duplicate_results(self):
        contents = {suffix: (suffix + ' actual result').encode() for suffix in 'ABC'}
        expected = {suffix: audit.sha(data) for suffix, data in contents.items()}
        messages = [{'id': suffix, 'author': {'id': 'agent'}, 'segments': [{'type': 'document', 'document_id': suffix}]}
                    for suffix in 'ABC']
        run = lambda rows: audit.delivered_results(expected, rows, 'agent', lambda doc, version: contents[doc])
        self.assertTrue(run(messages)['passed'])
        self.assertFalse(run(messages[:-1])['passed'])
        self.assertFalse(run(messages + [messages[0]])['passed'])
        self.assertFalse(run([{**m, 'author': {'id': 'human'}} for m in messages])['passed'])
        contents['A'] = b'plausible claim but different result'
        self.assertFalse(run(messages)['passed'])

    def test_prompt_gate_rejects_missing_task_inputs_and_original_conflict(self):
        requirements = {suffix: suffix + ' exact recovery requirement' for suffix in 'ABC'}
        inputs = {suffix: ['context ' + requirement] for suffix, requirement in requirements.items()}
        check = lambda human, task_inputs: audit.prompt_checks(requirements, task_inputs,
                     ['Read its outputs and deliver with --attach'], human, ['context ' + human])
        self.assertTrue(check('read and deliver results', inputs)['passed'])
        self.assertFalse(check('acknowledge it with one short shell', inputs)['passed'])
        self.assertFalse(check('read and deliver results', {**inputs, 'C': []})['passed'])

    def test_plain_file_attachment_uses_the_same_exact_byte_and_author_checks(self):
        contents = {suffix: suffix.encode() for suffix in 'ABC'}
        expected = {suffix: audit.sha(data) for suffix, data in contents.items()}
        messages = [{'id': suffix, 'author': {'id': 'agent'}, 'segments': [{'type': 'file', 'document_id': suffix}]}
                    for suffix in 'ABC']
        self.assertTrue(audit.delivered_results(expected, messages, 'agent', lambda doc, version: contents[doc])['passed'])
        contents['A'] = b'wrong bytes'
        self.assertFalse(audit.delivered_results(expected, messages, 'agent', lambda doc, version: contents[doc])['passed'])

    def test_delivery_forwards_the_exact_immutable_attachment_version(self):
        seen = []
        def download(doc, version):
            seen.append((doc, version))
            return b'content'
        messages = [{'id': 'm', 'author': {'id': 'agent'}, 'segments':
                     [{'type': 'file', 'document_id': 'd', 'document_version_id': 'v'}]}]
        audit.delivered_results({}, messages, 'agent', download)
        self.assertEqual(seen, [('d', 'v')])

    def test_content_gate_rejects_placeholders_and_repeated_stage_sentences(self):
        good = {'A': ['first actual sentence', 'second actual sentence'],
                'B': ['another actual sentence'], 'C': ['one actual sentence']}
        self.assertTrue(audit.content_checks(good)['passed'])
        self.assertFalse(audit.content_checks({**good, 'B': ['ONE ORIGINAL SENTENCE ABOUT SCHEDULING']})['passed'])
        self.assertFalse(audit.content_checks({**good, 'A': ['same', 'same']})['passed'])

    def test_native_json_quoted_multiline_input_requires_exact_body_and_message_id(self):
        requirements = {suffix: suffix for suffix in 'ABC'}
        inputs = {suffix: [suffix] for suffix in 'ABC'}
        human = '@Linger exact instruction\nwith "quoted" next line'
        rendered = '  message_id="message_actual" Person [mentioned you]: ' + json.dumps(human, ensure_ascii=False)
        check = lambda text, mid: audit.prompt_checks(requirements, inputs,
            ['Read its outputs and --attach'], text, [rendered], mid)['passed']
        self.assertTrue(check(human, 'message_actual'))
        self.assertFalse(check(human, 'message_other'))
        self.assertFalse(check(human[:-1], 'message_actual'))


if __name__ == '__main__':
    unittest.main()
