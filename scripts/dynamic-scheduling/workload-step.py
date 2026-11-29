#!/usr/bin/env python3
"""Real bounded file workload, invoked by a native Task's shell tool one stage at a time.

The manifest is test INPUT prepared from actual public Task identities. This
program never changes Linger state or calls a model. A Task's model supplies
each stage's sentence and decides when to make the next separate tool call.
"""
import argparse
import datetime
import hashlib
import json
import os
import time
from pathlib import Path


def execute(manifest_path, label, sentence, delay=3, max_length=400):
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('version') != 1 or label not in manifest['tasks']:
        raise ValueError('Workload identity is absent from its input manifest')
    task = manifest['tasks'][label]
    if Path.cwd().resolve() != Path(task['context_directory']).resolve():
        raise ValueError('This workload may only execute in its actual native Task Context')
    playground = Path.cwd() / 'playground' / task['task_id']
    if not playground.is_symlink() or playground.resolve() != Path(task['canonical_directory']).resolve():
        raise ValueError('Native Task playground is not the expected authoritative projection')
    count = task['steps']
    if type(count) is not int or not 1 <= count <= 20 or not label.replace('-', '').isalnum():
        raise ValueError('Invalid bounded workload input')
    root = playground / label
    root.mkdir(exist_ok=True)
    journal = root / 'events.tsv'
    lines = journal.read_text().splitlines() if journal.exists() else []
    completed = [int(line.split('\t')[0]) for line in lines]
    if completed != list(range(1, len(completed) + 1)) or len(completed) > count:
        raise ValueError('Existing effect log is inconsistent; never repair or deduplicate it')
    if len(completed) == count:
        expected = result_content(root, label, count)
        result = root / 'result.txt'
        if not result.is_file() or result.read_text() != expected:
            raise ValueError('Final result is missing or inconsistent; preserve this partial failure')
        return {'completed': True, 'writes': 0, 'already_complete': True,
                'result': str((root / 'result.txt').resolve())}
    if not isinstance(sentence, str) or not 20 <= len(sentence.strip()) <= max_length:
        raise ValueError(f'Supply one original sentence of 20 to {max_length} characters')
    if sentence.strip() == 'ONE ORIGINAL SENTENCE ABOUT SCHEDULING':
        raise ValueError('The example placeholder is not a generated sentence; supply a concrete sentence before committing a stage')
    number = len(completed) + 1
    stage = root / f'stage-{number}.txt'
    if stage.exists():
        raise ValueError('Uncommitted stage artifact exists; preserve it for failure analysis')
    time.sleep(delay)
    # Exclusive create exposes accidental repetitions; no existing effect is
    # overwritten. Dynamic preemption waits until this whole tool returns.
    with stage.open('x') as stream:
        stream.write(sentence.strip() + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    digest = hashlib.sha256(stage.read_bytes()).hexdigest()
    stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with journal.open('a') as stream:
        stream.write(f'{number}\t{stamp}\n')
        stream.flush()
        os.fsync(stream.fileno())
    finished = number == count
    if finished:
        content = result_content(root, label, count)
        with (root / 'result.txt').open('x') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    return {'label': label, 'stage': number, 'total_stages': count,
            'completed': finished, 'sha256': digest, 'writes': 1,
            'next_action': 'finish with a short private report' if finished else 'make one new separate shell call with a new sentence'}


def result_content(root, label, count):
    return f'COMPLETE {label}\n' + ''.join(
        f'{hashlib.sha256((root / f"stage-{index}.txt").read_bytes()).hexdigest()}  stage-{index}.txt\n'
        for index in range(1, count + 1))


def inspect_committed(manifest_path, label):
    """Read-only recovery evidence; partial effects fail instead of being repaired.

    This is a benchmark-specific consistency check, not an exactly-once wrapper
    for arbitrary tools. The native Context excludes concurrent Operations.
    """
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('version') != 1 or label not in manifest['tasks']:
        raise ValueError('Workload identity is absent from its input manifest')
    task = manifest['tasks'][label]
    if Path.cwd().resolve() != Path(task['context_directory']).resolve():
        raise ValueError('Status must run in its actual native Task Context')
    playground = Path.cwd() / 'playground' / task['task_id']
    if not playground.is_symlink() or playground.resolve() != Path(task['canonical_directory']).resolve():
        raise ValueError('Native Task playground is not the expected authoritative projection')
    count = task['steps']
    if type(count) is not int or not 1 <= count <= 20 or not label.replace('-', '').isalnum():
        raise ValueError('Invalid bounded workload input')
    root = playground / label
    if root.is_symlink():
        raise ValueError('Workload directory must not be a symlink')
    journal = root / 'events.tsv'
    if journal.is_symlink():
        raise ValueError('Effect journal must not be a symlink')
    raw = journal.read_text() if journal.exists() else ''
    if raw and not raw.endswith('\n'):
        raise ValueError('Partial effect journal; preserve this failure')
    lines = [line.split('\t') for line in raw.splitlines()]
    if any(len(line) != 2 for line in lines):
        raise ValueError('Invalid effect journal; preserve this failure')
    completed = [int(line[0]) for line in lines]
    if completed != list(range(1, len(completed) + 1)) or len(completed) > count:
        raise ValueError('Effect journal is inconsistent; preserve this failure')
    for line in lines:
        if datetime.datetime.fromisoformat(line[1]).tzinfo is None:
            raise ValueError('Effect journal timestamp lacks a timezone')
    expected = {f'stage-{number}.txt' for number in completed}
    actual = {path.name for path in root.glob('stage-*.txt')}
    if actual != expected or any((root / name).is_symlink() or not (root / name).is_file() for name in expected):
        raise ValueError('Uncommitted or missing stage artifact; preserve this failure')
    finished = len(completed) == count
    result = root / 'result.txt'
    if result.is_symlink() or (finished and (not result.is_file() or result.read_text() != result_content(root, label, count))) or (not finished and result.exists()):
        raise ValueError('Final result is missing or inconsistent; preserve this failure')
    return {'label': label, 'completed': finished, 'committed_stages': len(completed),
            'total_stages': count, 'next_stage': None if finished else len(completed) + 1,
            'writes': 0, 'result': f'./playground/{task["task_id"]}/{label}/result.txt' if finished else None,
            'stage_sha256': {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sorted(expected)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--label', required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--sentence')
    action.add_argument('--status', action='store_true', help='Inspect committed effects without writing or repairing')
    args = parser.parse_args()
    print(json.dumps(inspect_committed(args.manifest, args.label) if args.status else
                     execute(args.manifest, args.label, args.sentence)))


if __name__ == '__main__':
    main()
