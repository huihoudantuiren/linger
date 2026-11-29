#!/usr/bin/env python3
"""Native Task tool for bounded, source-grounded demonstration documents.

Only the Task model supplies prose. This wrapper reuses the real scoped stage
journal and assembles those exact paragraphs; it never changes product state.
"""
import argparse
import importlib.util
import json
from pathlib import Path


spec = importlib.util.spec_from_file_location('workload_step', Path(__file__).with_name('workload-step.py'))
workload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workload)


def run(manifest_path, label, sentence=None):
    manifest = json.loads(manifest_path.read_text())
    task = manifest['tasks'][label]
    if Path.cwd().resolve() != Path(task['context_directory']).resolve():
        raise ValueError('Document input must be read in its actual native Task Context')
    playground = Path.cwd() / 'playground' / task['task_id']
    if not playground.is_symlink() or playground.resolve() != Path(task['canonical_directory']).resolve():
        raise ValueError('Unexpected native Task playground')
    if sentence is None:
        return {'title': task['document_title'], 'total_stages': task['steps'],
                'sections': task['sections'], 'source_corpus': Path(manifest['corpus_file']).read_text(),
                'next_action': 'Generate one concise paragraph about the first section, then call this tool with --sentence. Cite source IDs. Do not copy these instructions.'}
    result = workload.execute(manifest_path, label, sentence, max_length=1200)
    directory = playground / label
    if result['completed']:
        content = '# ' + task['document_title'] + '\n\n' + '\n\n'.join(
            f'## {heading}\n\n{(directory / f"stage-{index}.txt").read_text().strip()}'
            for index, heading in enumerate(task['sections'], 1)) + '\n'
        artifact = directory / task['document_filename']
        if result.get('already_complete'):
            if not artifact.is_file() or artifact.read_text() != content:
                raise ValueError('Completed document is missing or inconsistent; preserve this failure')
        else:
            with artifact.open('x') as stream:
                stream.write(content)
        result['document'] = str(artifact.resolve())
        result['meta_attachment'] = f'./playground/{task["task_id"]}/{label}/{task["document_filename"]}'
        result['next_action'] = 'Finish with a short private report naming meta_attachment exactly; the Meta will attach this actual document to the Room.'
    else:
        result['next_section'] = task['sections'][result['stage']]
        result['next_action'] = 'Generate a new paragraph for next_section from the supplied source corpus, then make one separate tool call.'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--label', required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--read', action='store_true')
    group.add_argument('--sentence')
    args = parser.parse_args()
    print(json.dumps(run(args.manifest, args.label, args.sentence), ensure_ascii=True))


if __name__ == '__main__':
    main()
