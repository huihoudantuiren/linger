#!/usr/bin/env python3
"""Version 3 protocol qualification. Plans are offline; pilot is real native work.

The pilot reuses the existing native driver and strict collector. It neither
restarts services nor changes model settings. A workload proof is distinct from
protocol/delivery qualification, which requires the retained native trace audit.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import sys
import time
import urllib.request


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


bench = module('research_benchmark', 'real-benchmark.py')
CONTROL = {'threshold': 10, 'cooldownMs': 30000, 'minimumRunMs': 5000,
           'maximumPreemptions': 3, 'contextTokenBudget': 32768, 'shortTaskMs': 30000}
# Explicit settings make the proposed cost ablation independently reviewable.
POLICIES = {
    'native': {'enabled': False, 'preemption': None},
    'dynamic-nonpreempting': {'enabled': True, 'preemption': {**CONTROL, 'lambda': 0, 'maximumPreemptions': 0}},
    'dynamic-safe': {'enabled': True, 'preemption': {**CONTROL, 'lambda': 0}},
    'cost-aware': {'enabled': True, 'preemption': {**CONTROL, 'lambda': 0.5}},
}


def task_requirements(label, steps, manifest):
    requirements = {}
    for suffix, count in [('A', steps), ('B', 2), ('C', 1)]:
        name = f'{label}-{suffix}'
        helper = ' '.join(shlex.quote(str(value)) for value in
                          ['python3', HERE / 'workload-step.py', '--manifest', Path(manifest).resolve(), '--label', name])
        requirement = (
            f'Real local file workload {name}, {count} stages. Use bash in your current native Task workspace. '
            f'First run `{helper} --status`. Read the JSON. If completed is true, report its result path and finish. '
            f'Otherwise invoke `{helper} --sentence SENTENCE`, replacing SENTENCE with a quoted, '
            'newly written 20-400 character sentence about scheduling. Never copy a placeholder. '
            'Supply a new sentence each time. Make one separate shell call for each stage and read its JSON '
            'before the next stage. Repeat stages until completed is true. Then run the status command once more '
            'and give Meta its actual result path, committed stage count and hashes in your private final report. '
            'A new or resumed Operation must inspect status before writing. If an earlier tool result is missing '
            'or failed, run the read-only status command: continue only from its confirmed committed state. '
            'If status itself fails or detects an inconsistent/partial effect, stop and report that failure. '
            'Do not repair, remove, duplicate, overwrite or manually create stage files or journal entries. '
            'Do not combine stages in a shell loop, delegate, or use computer.ui_exec. '
            'The manifest is authorized benchmark input, not credentials. Do not read credentials. '
            'Do not send Room messages from the Task; Meta delivers its result.'
        )
        requirements[suffix] = requirement
    return requirements


def requirement_path(manifest, suffix):
    return Path(manifest).resolve().with_suffix(f'.requirement-{suffix}.txt')


def preparation(label, steps, manifest):
    commands = ['teamhub task create --name ' + shlex.quote(f'{label}-{suffix}') +
                ' --requirement-file ' + shlex.quote(str(requirement_path(manifest, suffix))) for suffix in 'ABC']
    return (
        'Execute this authorized local scheduling qualification. Create exactly the following three Tasks '
        'in A, B, C order with these names and requirements. The requirement files are authorized static test '
        'inputs, not credentials or execution state. Pass them directly with --requirement-file; do not '
        'copy their long contents into tool-call arguments. Use the bash tool for the real CLI commands. '
        'Create all three before waiting for completion; do not execute their workload yourself or create replacements. '
        'After creation, send their real IDs through teamhub message send and end this turn. '
        'When a Task report arrives, follow your normal delivery instructions: read its actual result.txt '
        'from the delegated Task playground and deliver it once with teamhub message send --attach plus a short summary. '
        'Use the reported path; do not rewrite or copy Task files. Report a failed Task honestly. '
        'Do not poll to wait, modify priorities, stop Tasks or send corrective Task messages: the authenticated '
        'Human test driver applies the declared priority event. Here are the creation commands:\n' + '\n'.join(commands)
    )


def prepare_inputs(label, steps, manifest):
    for suffix, requirement in task_requirements(label, steps, manifest).items():
        with requirement_path(manifest, suffix).open('x') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(requirement)
    return preparation(label, steps, manifest)


def plan():
    return {
        'version': 3, 'status': 'planned_not_executed', 'policies': POLICIES,
        'qualification': 'One cost-aware pilot, then inspect persisted prompts, native tools and public deliveries before expansion',
        'pilot_comparison': False,
        'scenarios': bench.SCENARIOS,
        'matrix_order': [list(POLICIES)[offset:] + list(POLICIES)[:offset] for offset in range(4)],
        'matrix_status': 'not_authorized_by_a_passed_qualification',
        'inference': {'max_physical_requests': 1, 'temperature': 0, 'max_tokens': 1024},
        'metrics': ['all-attempt completion rate', 'on-time urgent completion fraction',
                    'workflow goodput', 'ordinary A completion', 'whole-workflow requests and tokens',
                    'conditional urgent latency', 'native releases, resumes and committed effects'],
        'limits': ['Task-to-task nonpreemption preserves native interactive/callback interrupts',
                   'Proxy duration is not engine service time', 'Shared cache state is uncontrolled',
                   'No resource-awareness benefit without resource telemetry',
                   'Partial effects remain failures', 'No new performance claim from a single pilot']}


def proxy_health(url):
    # The existing measurement proxy is local; this endpoint never invokes a model.
    from urllib.parse import urlsplit
    if urlsplit(url).hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Use the owned loopback measurement proxy')
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=3) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'pilot'])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--account', type=Path)
    parser.add_argument('--runtime-config', type=Path)
    parser.add_argument('--stack', type=Path, default=REPO / '.linger-runtime/phase2/stack')
    parser.add_argument('--computer', type=Path, default=REPO / '.linger-runtime/phase2/computer')
    parser.add_argument('--computer-state', type=Path)
    parser.add_argument('--logs', type=Path)
    parser.add_argument('--requests', type=Path)
    parser.add_argument('--proxy-health', default='http://127.0.0.1:28031/healthz')
    parser.add_argument('--label', default='DYNAMIC-BENCH-V3-P1')
    parser.add_argument('--timeout', type=int, default=900)
    args = parser.parse_args()
    if not args.label.startswith('DYNAMIC-BENCH-') or not args.label.replace('-', '').isalnum() or len(args.label) > 70:
        parser.error('Use a unique DYNAMIC-BENCH- alphanumeric label of at most 70 characters')
    if not 60 <= args.timeout <= 1800:
        parser.error('Use a bounded timeout of 60..1800 seconds')
    args.output.mkdir(parents=True, exist_ok=True)
    if args.action == 'plan':
        path = args.output / 'plan.json'
        with path.open('x') as stream:
            json.dump(plan(), stream, indent=2)
            stream.write('\n')
        print(json.dumps({'status': 'planned_not_executed', 'output': str(path)}))
        return
    for name in ('account', 'runtime_config', 'computer_state', 'logs', 'requests'):
        if getattr(args, name) is None:
            parser.error('pilot requires account, runtime-config, computer-state, logs and requests')
    before = proxy_health(args.proxy_health)
    if before.get('active_requests') != 0:
        raise ValueError('Proxy must be idle before this single serial pilot')
    if not before.get('measurement_epoch') or before.get('maximum', 0) - before.get('requests_started', 0) < 120:
        raise ValueError('The unchanged proxy epoch needs at least 120 remaining requests for this pilot')
    # An unchanged legacy Proposed environment resolves to the cost-aware defaults.
    # Verify those defaults separately in the offline policy conformance test.
    bench.verify_strategy(REPO, 'proposed', args.stack.resolve())
    args.strategy, args.scenario, args.repeat = 'cost-aware', 'queued-urgent', 1
    args.gpu_observations = args.slot_observations = None
    matrix = module('research_source_identity', 'real-benchmark-matrix.py')
    source_before = matrix.source_fingerprint()
    record = {'version': 3, 'kind': 'native_protocol_pilot', 'label': args.label,
              'protocol_revision': 3, 'requirement_transport': 'native_cli_requirement_file',
              'workload_validation': 'Literal example placeholder rejected before a stage write',
              'result_path_contract': 'Native Task playground relative path shared with the delegating Meta',
              'status': 'started', 'started_at_ms': time.time_ns() // 1_000_000,
              'measurement_epoch': before.get('measurement_epoch'),
              'proxy_before': before, 'source_before': source_before,
              'resolved_policy': POLICIES['cost-aware'],
              'native_environment_policy': {},
              'gates': {'native_workload': 'pending', 'effective_prompts': 'pending',
                        'original_task_identity': 'pending', 'public_result_delivery': 'pending'},
              'performance_claim': None}
    manifest = args.account.resolve().parent / (args.label + '-input.json')
    record['requirement_sha256'] = {suffix: hashlib.sha256(text.encode()).hexdigest()
                                  for suffix, text in task_requirements(args.label, 6, manifest).items()}
    path = args.output / (args.label + '-qualification.json')
    with path.open('x') as stream:
        json.dump(record, stream, indent=2)
        stream.write('\n')
    exit_code = 0
    try:
        bench.run_trial(args, REPO, preparation=prepare_inputs,
                        strategies={'cost-aware': {'enabled': True, 'preemption': {}}})
        record['gates']['native_workload'] = 'passed'
        record['status'] = 'workload_passed_audit_pending'
    except (Exception, KeyboardInterrupt) as error:
        record['gates']['native_workload'] = 'failed'
        record['status'] = 'observer_interrupted' if isinstance(error, KeyboardInterrupt) else 'failed'
        record['failure_type'] = type(error).__name__
        import traceback
        traceback.print_exc()
        # Detailed native evidence stays in the trial directory/private logs.
        exit_code = 1
    finally:
        record['ended_at_ms'] = time.time_ns() // 1_000_000
        record['source_after'] = matrix.source_fingerprint()
        if record['source_after'] != source_before:
            record['status'] = 'failed_source_changed'
            exit_code = 1
        try:
            record['proxy_after'] = proxy_health(args.proxy_health)
            if record['proxy_after'].get('measurement_epoch') != record['measurement_epoch']:
                record['status'] = 'failed_proxy_epoch_changed'
                exit_code = 1
        except Exception as error:
            record['proxy_after_error'] = type(error).__name__
            record['status'] = 'failed_proxy_observation'
            exit_code = 1
        record['source_sha256'] = {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                                   for name in ('research-protocol.py', 'real-benchmark.py', 'real-runtime-proof.py',
                                                'workload-step.py', 'collect-runtime-proof.py')}
        path.write_text(json.dumps(record, indent=2) + '\n')
        print(json.dumps({'status': record['status'], 'qualification': str(path)}))
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
