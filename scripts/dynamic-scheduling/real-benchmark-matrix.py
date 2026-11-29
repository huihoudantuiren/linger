#!/usr/bin/env python3
"""Bounded serial controller for real native scheduling trials.

Planning is offline. Running changes only the owned node-services strategy
after sustained quiescence. A failed trial stops the matrix and retains all
native work; this controller never cancels Tasks or restarts the model server.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
import uuid


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


bench = module('matrix_benchmark', 'real-benchmark.py')
native = module('matrix_native', 'real-runtime-proof.py')
ORDERS = [('native', 'dynamic', 'proposed'), ('dynamic', 'proposed', 'native'),
          ('proposed', 'native', 'dynamic'), ('native', 'proposed', 'dynamic'),
          ('proposed', 'dynamic', 'native')]
TRIAL_OVERHEAD_SECONDS = 600  # Two180s quiet windows, setup APIs and evidence formatting.
MIN_TEMP_BYTES = 1024 ** 3
MIN_TEMP_INODES = 10000


class BoundaryStop(Exception):
    """A measured between-trial condition stops admission without a failed Task."""


def matrix_cells(repetitions=5):
    scenarios = list(bench.SCENARIOS)
    cells = []
    for repetition in range(1, repetitions + 1):
        offset = (repetition - 1) % len(scenarios)
        for scenario in scenarios[offset:] + scenarios[:offset]:
            for strategy in ORDERS[repetition - 1]:
                cells.append({'id': f'r{repetition}/{scenario}/{strategy}', 'repeat': repetition,
                              'scenario': scenario, 'strategy': strategy, 'attempts': []})
    return cells


def atomic_json(path, value, private=False):
    temporary = path.with_name(path.name + '.pending')
    with temporary.open('w') as stream:
        if private:
            os.fchmod(stream.fileno(), 0o600)
        json.dump(value, stream, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def computer_environment_digest(computer, expected=None):
    """Bind the private launch environment without publishing its values."""
    path = computer / 'environment.json'
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise ValueError('Computer environment must be an owned regular file')
    actual = digest(path)
    if expected is not None and actual != expected:
        raise ValueError('Computer environment changed within the benchmark matrix')
    return actual


def verify_private_configuration(args, configuration):
    computer_environment_digest(args.computer, configuration['private_computer_environment_sha256'])
    if digest(args.account) != configuration['private_account_sha256'] or \
            digest(args.runtime_config) != configuration['private_runtime_sha256']:
        raise ValueError('Private account or Runtime configuration changed within the benchmark matrix')


def private_temp_root(computer):
    environment = json.loads((computer / 'environment.json').read_text())
    root = Path(environment.get('TMPDIR', ''))
    # Match the largest current Go MkdirTemp suffix and pinned Playwright budget.
    socket = root / 'linger-pw-4294967295/dashboard/0123456789abcdef.sock'
    if not root.is_absolute() or root.is_symlink() or not root.is_dir() or \
            root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077 or len(str(socket).encode()) > 103:
        raise ValueError('Computer TMPDIR must be a short, private, owned absolute directory')
    return root


def temp_capacity(root):
    samples = {}
    for name, path in (('private_computer_temp', root), ('shared_tmp_interference', Path('/tmp'))):
        stat = os.statvfs(path)
        samples[name] = {'available_bytes': stat.f_bavail * stat.f_frsize, 'available_inodes': stat.f_favail}
    private = samples['private_computer_temp']
    samples['private_capacity_low'] = private['available_bytes'] < MIN_TEMP_BYTES or private['available_inodes'] < MIN_TEMP_INODES
    return samples


def source_fingerprint():
    roots = ['apps/node-services', 'apps/computer', 'apps/teamhub', 'apps/teamhub-cli',
             'packages/service-kit', 'contracts', 'scripts/dynamic-scheduling']
    paths = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *roots], cwd=REPO).decode().split('\0')
    checksum = hashlib.sha256()
    paths = {name for name in paths if name and '__pycache__' not in Path(name).parts and not name.endswith('.pyc')}
    for name in sorted(paths):
        path = REPO / name
        payload = os.readlink(path).encode() if path.is_symlink() else path.read_bytes() if path.is_file() else b'<deleted>'
        checksum.update(name.encode() + b'\0' + hashlib.sha256(payload).digest())
    return {'git_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPO, text=True).strip(),
            'source_sha256': checksum.hexdigest(), 'paths': len(paths),
            'scope': roots}


def owned_process(repo, stack):
    """Bind a restart to the exact recorded PID, start time, cwd and Agent home."""
    for path in (stack, stack / 'state.json', stack / 'environment.json'):
        if path.is_symlink() or path.stat().st_uid != os.getuid():
            raise ValueError('Stack records must be owned regular paths')
    if not stack.resolve().is_relative_to(repo / '.linger-runtime'):
        raise ValueError('Only this checkout retained experiment stack may be restarted')
    state = json.loads((stack / 'state.json').read_text())
    pid = state['processes']['node-services']
    process = Path('/proc') / str(pid)
    command = process.joinpath('cmdline').read_bytes().decode().strip('\0').split('\0')
    environment = dict(item.split('=', 1) for item in process.joinpath('environ').read_bytes().decode().split('\0') if '=' in item)
    if process.stat().st_uid != os.getuid() or process.joinpath('cwd').resolve() != repo / 'apps/node-services' or \
            Path(command[0]).name != 'node' or command[1:] != ['--import', 'tsx', 'src/main.ts'] or \
            Path(environment.get('AGENT_HOME', '/')).resolve() != stack / 'agent':
        raise ValueError('Recorded PID is not the exact owned experiment node-services process')
    ticks = process.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19]
    return {'pid': pid, 'start_ticks': ticks, 'exe': str(process.joinpath('exe').resolve()),
            'environment': environment, 'state': state}


def strategy_of(environment):
    enabled = environment.get('AGENT_DYNAMIC_SCHEDULING_ENABLED', '').lower() == 'true'
    policy = json.loads(environment.get('AGENT_DYNAMIC_SCHEDULING_POLICY') or '{}')
    if not enabled:
        return 'native'
    for name in ('dynamic', 'proposed'):
        if policy.get('preemption', {}) == bench.STRATEGIES[name]['preemption'] and not policy.get('priority'):
            return name
    raise ValueError('Existing Agent has an undeclared scheduling policy')


def strategy_environment(environment, strategy):
    result = dict(environment)
    result['AGENT_DYNAMIC_SCHEDULING_ENABLED'] = str(bench.STRATEGIES[strategy]['enabled']).lower()
    result['AGENT_DYNAMIC_SCHEDULING_MAX_CONCURRENCY'] = '1'
    result.pop('AGENT_DYNAMIC_SCHEDULING_METRICS_URL', None)
    result.pop('AGENT_DYNAMIC_SCHEDULING_POLICY', None)
    if strategy == 'dynamic':
        result['AGENT_DYNAMIC_SCHEDULING_POLICY'] = json.dumps({'preemption': bench.STRATEGIES[strategy]['preemption']})
    return result


def local_json(url):
    if urllib.parse.urlsplit(url).hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Only loopback experiment health endpoints are permitted')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=3) as response:
        return json.load(response)


def restart_strategy(args, client, strategy, emit, deadline, check_shared_load=True):
    stack = args.stack.resolve()
    before = owned_process(REPO, stack)
    current = strategy_of(before['environment'])
    configuration = bench.verify_strategy(REPO, current, stack, allow_metrics=True)
    remaining = deadline - time.monotonic()
    if remaining < 60:
        raise TimeoutError('Insufficient wall budget for a safe strategy transition')
    idle = bench.verify_idle(REPO, client, args.computer.resolve(), args.logs, configuration,
                             timeout=min(180, remaining - 30), quiet_seconds=15)
    emit('strategy_quiescence_verified', strategy=current, **idle)
    if local_json(args.proxy_health).get('active_requests') != 0:
        raise ValueError('Measurement proxy must confirm zero active upstream requests before a strategy transition')
    if check_shared_load:
        load = shared_load(bench.read_rows(args.slot_observations), native.now(), idle_seconds=idle['continuous_quiet_seconds'])
        if load != 'clear':
            raise BoundaryStop(load)
    if current == strategy and not before['environment'].get('AGENT_DYNAMIC_SCHEDULING_METRICS_URL'):
        return
    checked = owned_process(REPO, stack)
    if (checked['pid'], checked['start_ticks']) != (before['pid'], before['start_ticks']):
        raise ValueError('Owned process changed during quiescence; refusing to signal it')
    environment = strategy_environment(checked['environment'], strategy)
    # pidfd binds the signal to this process even if the numeric PID is recycled.
    descriptor = os.pidfd_open(checked['pid'])
    try:
        again = owned_process(REPO, stack)
        if (again['pid'], again['start_ticks']) != (checked['pid'], checked['start_ticks']):
            raise ValueError('Process identity changed before the owned restart')
        signal.pidfd_send_signal(descriptor, signal.SIGTERM)
        until = min(deadline, time.monotonic() + 30)
        while time.monotonic() < until:
            process = Path('/proc') / str(checked['pid'])
            if not process.exists() or process.joinpath('stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
                break
            time.sleep(0.25)
        else:
            raise TimeoutError('Owned Agent did not terminate gracefully; no SIGKILL or replacement was attempted')
    finally:
        os.close(descriptor)
    with (stack / 'node-services.log').open('a') as log:
        process = subprocess.Popen([checked['exe'], '--import', 'tsx', 'src/main.ts'],
            cwd=REPO / 'apps/node-services', env=environment, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
    state = json.loads((stack / 'state.json').read_text())
    state['processes']['node-services'] = process.pid
    atomic_json(stack / 'state.json', state, private=True)
    atomic_json(stack / 'environment.json', environment, private=True)
    emit('owned_agent_restarted', previous_pid=checked['pid'], pid=process.pid, strategy=strategy)
    until = min(deadline, time.monotonic() + 60)
    while time.monotonic() < until:
        if process.poll() is not None:
            raise RuntimeError('Owned Agent exited after restart; retained append log contains diagnostics')
        try:
            local_json(state['urls']['agent'] + '/healthz')
            local_json(state['urls']['agent'] + '/readyz')
            local_json(state['urls']['document'] + '/healthz')
            bench.verify_strategy(REPO, strategy, stack)
            return
        except (OSError, ValueError):
            time.sleep(1)
    raise TimeoutError('Owned restarted services did not become healthy within the bounded wait')


def shared_load(rows, now, idle_seconds=None):
    window = min(35_000, idle_seconds * 1000) if idle_seconds is not None else 35_000
    recent = [row for row in rows if now - window <= row.get('at_ms', 0) <= now]
    recent.sort(key=lambda row: row['at_ms'])
    if not recent or now - recent[-1]['at_ms'] > 10_000 or recent[-1].get('unavailable'):
        return 'observations_unavailable'
    if idle_seconds is not None and len(recent) >= 3 and recent[-1]['at_ms'] - recent[0]['at_ms'] >= 10_000 and all(
            row.get('active_slots', 0) > 0 for row in recent):
        return 'persistent_endpoint_load_while_owned_runtime_idle'
    if len(recent) >= 5 and recent[-1]['at_ms'] - recent[0]['at_ms'] >= 20_000 and all(
            row.get('active_nonzero_temperature_slots', 0) > 0 for row in recent):
        return 'persistent_nonzero_temperature_load'
    return 'clear'


def verified_cell(cell, output, stack=None):
    passed = [attempt for attempt in cell['attempts'] if attempt.get('status') == 'verified']
    if not passed:
        return False
    if len(passed) != 1:
        raise ValueError('Multiple passed attempts would duplicate a matrix cell')
    attempt = passed[0]
    if stack is not None:
        archive = attempt['native_log_archive']
        expected = 'benchmark-log-archives/' + attempt['label'] + '.tar.gz'
        if archive['private_archive'] != expected or digest(stack / expected) != archive['sha256']:
            raise ValueError('Retained private native log snapshot changed')
    directory = output / attempt['label']
    for name in ('trial.ndjson', 'proof.json', 'metrics.json'):
        if digest(directory / name) != attempt['sha256'][name]:
            raise ValueError('Retained passed-trial evidence changed; refusing to skip it')
    metrics = json.loads((directory / 'metrics.json').read_text())
    proof = json.loads((directory / 'proof.json').read_text())
    if metrics.get('status') != 'verified' or proof.get('status') != 'passed' or \
            metrics['label'] != attempt['label'] or proof['label'] != attempt['label'] or any(
                metrics[key] != cell[key] for key in ('strategy', 'scenario', 'repeat')):
        raise ValueError('Retained passed result does not belong to this exact matrix cell')
    return True


def trial_command(args, cell, label, remaining):
    if remaining < args.trial_timeout + TRIAL_OVERHEAD_SECONDS:
        raise ValueError('Insufficient wall time for the full trial and evidence overhead')
    command = [sys.executable, str(HERE / 'real-benchmark.py'), 'run', '--label', label,
               '--strategy', cell['strategy'], '--scenario', cell['scenario'], '--repeat', str(cell['repeat']),
               '--timeout', str(args.trial_timeout)]
    for name in ('account', 'runtime_config', 'stack', 'computer', 'computer_state', 'logs', 'requests',
                 'gpu_observations', 'slot_observations', 'output'):
        command.extend(['--' + name.replace('_', '-'), str(getattr(args, name).resolve())])
    return command


def stop_observer(child):
    """Stop only our Python evidence driver; genuine native Tasks keep their state."""
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def archive_native_logs(args, label):
    """Preserve bounded original bytes before native log rotation discards them."""
    directory = args.stack.resolve() / 'benchmark-log-archives'
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid():
        raise ValueError('Native log archive directory must be owned and regular')
    paths = sorted(args.logs.rglob('*.ndjson'))
    if len(paths) > 1000:
        raise ValueError('Native log snapshot exceeds its bounded file inventory')
    archive = directory / (label + '.tar.gz')
    raw_bytes = 0
    with archive.open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        with tarfile.open(fileobj=stream, mode='w:gz') as bundle:
            for path in paths:
                metadata = path.lstat()
                if path.is_symlink() or not path.is_file() or metadata.st_uid != os.getuid():
                    raise ValueError('Native log snapshots may contain only owned regular log files')
                if raw_bytes + metadata.st_size > 256 * 1024 * 1024:
                    raise ValueError('Native log snapshot exceeds256MiB; no unbounded archive is permitted')
                payload = path.read_bytes()
                raw_bytes += len(payload)
                if raw_bytes > 256 * 1024 * 1024:
                    raise ValueError('Native logs grew beyond the bounded snapshot size')
                entry = tarfile.TarInfo(str(path.relative_to(args.logs)))
                entry.size, entry.mtime, entry.mode = len(payload), metadata.st_mtime, 0o600
                bundle.addfile(entry, io.BytesIO(payload))
    return {'private_archive': 'benchmark-log-archives/' + archive.name, 'sha256': digest(archive),
            'compressed_bytes': archive.stat().st_size, 'raw_bytes': raw_bytes, 'files': len(paths),
            'scope': 'Original native log bytes at observer exit; ignored private archive, no rewritten records'}
def run_matrix(args):
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise RuntimeError('This Python lacks Linux pidfd support; run the live controller with /usr/bin/python3')
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / '.matrix.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        execute_matrix(args)


def execute_matrix(args):
    path = args.output / 'matrix.json'
    if path.exists():
        if not args.resume:
            raise ValueError('Existing matrix requires explicit --resume; passed cells will be hash-verified and skipped')
        matrix = json.loads(path.read_text())
        if matrix.get('version') != 1 or matrix['repetitions'] != args.repetitions:
            raise ValueError('Cannot change an existing matrix plan')
    else:
        matrix = {'version': 1, 'id': dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S') + uuid.uuid4().hex[:6].upper(),
                  'repetitions': args.repetitions, 'status': 'prepared', 'cells': matrix_cells(args.repetitions), 'invocations': []}
    binding = {name: str(getattr(args, name).resolve()) for name in
               ('account', 'runtime_config', 'stack', 'computer', 'computer_state', 'logs', 'requests', 'gpu_observations', 'slot_observations')}
    binding['proxy_health'] = args.proxy_health
    binding_hash = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    if matrix.get('private_configuration_binding_sha256', binding_hash) != binding_hash:
        raise ValueError('Resume must use the same private identities, native logs and proxy epoch')
    matrix['private_configuration_binding_sha256'] = binding_hash
    fingerprint = source_fingerprint()
    if matrix.get('source_fingerprint', fingerprint) != fingerprint:
        raise ValueError('Runtime or verification source changed; do not mix versions within one benchmark matrix')
    matrix['source_fingerprint'] = fingerprint
    runtime = json.loads(args.runtime_config.read_text())
    configuration = {'runtime': 'pi', 'runtime_model_selection': runtime['model'], 'requested_model': bench.wire_model_id(runtime), 'temperature': 0, 'max_tokens': 1024,
                     'strategies': bench.STRATEGIES, 'urgent_deadline_ms_after_event_request': 30_000,
                     'private_account_sha256': digest(args.account), 'private_runtime_sha256': digest(args.runtime_config),
                     'private_computer_environment_sha256': computer_environment_digest(args.computer)}
    if matrix.get('batch_configuration', configuration) != configuration:
        raise ValueError('Identity or actual model configuration changed within the benchmark matrix')
    matrix['batch_configuration'] = configuration
    temp_root = private_temp_root(args.computer)
    health = local_json(args.proxy_health)
    epoch = health.get('measurement_epoch')
    if not epoch or matrix.get('measurement_epoch', epoch) != epoch:
        raise ValueError('Live/resumed matrix requires the same explicit measurement proxy epoch')
    startup = [row for row in bench.read_rows(args.requests) if row.get('event') == 'proxy_started' and row.get('measurement_epoch') == epoch]
    if len(startup) != 1 or startup[0].get('max_tokens') != 1024 or startup[0].get('concurrency') != 1 or \
            urllib.parse.urlsplit(startup[0].get('upstream', '')).port != 8031:
        raise ValueError('Proxy epoch must record exactly the declared8031 endpoint,1024tokens and concurrency1')
    matrix['measurement_epoch'] = epoch
    for cell in matrix['cells']:
        verified_cell(cell, args.output, args.stack)
        if any(attempt.get('status') != 'verified' for attempt in cell['attempts']):
            raise ValueError('A failed/interrupted trial requires inspection; --resume never retries it automatically')
    invocation = {'started_at_ms': native.now(), 'phase': args.phase, 'wall_limit_seconds': args.wall_seconds, 'status': 'running'}
    matrix['invocations'].append(invocation)
    matrix['status'] = 'running'
    atomic_json(path, matrix)

    def emit(event, **values):
        row = {'event': event, 'at_ms': native.now(), **values}
        with (args.output / 'matrix.ndjson').open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        print(json.dumps(row), flush=True)

    restoration_deadline = time.monotonic() + args.wall_seconds
    deadline = restoration_deadline - 60
    client = None
    targets = matrix['cells'][:3] if args.phase == 'smoke' else matrix['cells']
    try:
        client = native.Client(json.loads(args.account.read_text()))
        for index, cell in enumerate(targets):
            if verified_cell(cell, args.output, args.stack):
                emit('passed_cell_skipped', cell=cell['id'])
                continue
            if deadline - time.monotonic() < args.trial_timeout + TRIAL_OVERHEAD_SECONDS + 180:
                matrix['status'] = 'stopped_wall_budget'
                break
            if source_fingerprint() != fingerprint:
                raise ValueError('Source changed during the batch; stopping before another trial')
            verify_private_configuration(args, configuration)
            capacity = temp_capacity(temp_root)
            emit('temporary_capacity_observed', **capacity)
            if capacity['private_capacity_low']:
                matrix['status'] = 'stopped_private_temp_capacity'
                break
            load = shared_load(bench.read_rows(args.slot_observations), native.now())
            if load != 'clear':
                matrix['status'] = 'stopped_' + load
                emit('matrix_load_stop', reason=load)
                break
            budget = local_json(args.proxy_health)
            if budget.get('measurement_epoch') != epoch:
                raise ValueError('Measurement proxy epoch changed within the batch')
            if budget.get('active_requests') != 0:
                matrix['status'] = 'stopped_active_proxy_request'
                break
            minimum = max(40, bench.SCENARIOS[cell['scenario']]['a_steps'] + 3 + 12)
            if budget['maximum'] - budget['requests_started'] < minimum:
                matrix['status'] = 'stopped_request_budget'
                break
            restart_strategy(args, client, cell['strategy'], emit, deadline)
            if deadline - time.monotonic() < args.trial_timeout + TRIAL_OVERHEAD_SECONDS:
                matrix['status'] = 'stopped_wall_budget'
                break
            if source_fingerprint() != fingerprint:
                raise ValueError('Source changed during the strategy transition')
            verify_private_configuration(args, configuration)
            capacity = temp_capacity(temp_root)
            emit('temporary_capacity_observed', **capacity)
            if capacity['private_capacity_low']:
                matrix['status'] = 'stopped_private_temp_capacity'
                break
            budget = local_json(args.proxy_health)
            if budget.get('measurement_epoch') != epoch:
                raise ValueError('Measurement proxy epoch changed during the strategy transition')
            if budget.get('active_requests') != 0:
                matrix['status'] = 'stopped_active_proxy_request'
                break
            if budget['maximum'] - budget['requests_started'] < minimum:
                matrix['status'] = 'stopped_request_budget'
                break
            label = f"DYNAMIC-BENCH-{matrix['id']}-C{matrix['cells'].index(cell) + 1:02d}-T{len(cell['attempts']) + 1}"
            attempt = {'label': label, 'status': 'running', 'started_at_ms': native.now(),
                       'measurement_epoch': budget.get('measurement_epoch'),
                       'proxy_requests_started_before': budget['requests_started']}
            cell['attempts'].append(attempt)
            atomic_json(path, matrix)
            stop_after = None
            with (args.output / (label + '.log')).open('x') as log:
                child = subprocess.Popen(trial_command(args, cell, label, deadline - time.monotonic()),
                                         cwd=REPO, stdout=log, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        if time.monotonic() >= deadline:
                            stop_observer(child)
                            stop_after = 'wall_budget'
                            break
                        capacity = temp_capacity(temp_root)
                        emit('temporary_capacity_observed', **capacity)
                        if capacity['private_capacity_low'] and stop_after is None:
                            stop_after = 'private_temp_capacity'
                            emit('finish_current_trial_then_stop', reason=stop_after, cell=cell['id'])
                        load = shared_load(bench.read_rows(args.slot_observations), native.now())
                        if load != 'clear' and stop_after is None:
                            stop_after = load
                            emit('finish_current_trial_then_stop', reason=load, cell=cell['id'])
                        time.sleep(2)
                except BaseException:
                    stop_observer(child)
                    attempt.update(status='observer_interrupted', ended_at_ms=native.now())
                    attempt['native_log_archive'] = archive_native_logs(args, label)
                    raise
            attempt['ended_at_ms'] = native.now()
            attempt['native_log_archive'] = archive_native_logs(args, label)
            directory = args.output / label
            if child.returncode != 0:
                attempt.update(status='failed', observer_exit_code=child.returncode)
                matrix['status'] = 'stopped_' + stop_after if stop_after else 'stopped_failed_trial'
                emit('trial_failed_native_work_retained', cell=cell['id'], label=label, exit_code=child.returncode)
                break
            if source_fingerprint() != fingerprint:
                attempt.update(status='failed_source_changed')
                matrix['status'] = 'stopped_source_changed'
                break
            try:
                verify_private_configuration(args, configuration)
            except (OSError, ValueError):
                attempt.update(status='failed_private_configuration_changed')
                matrix['status'] = 'stopped_private_configuration_changed'
                break
            attempt.update(status='verified', sha256={name: digest(directory / name) for name in ('trial.ndjson', 'proof.json', 'metrics.json')})
            try:
                verified_cell(cell, args.output, args.stack)
                bench.validate_trial_result(directory, cell, attempt['sha256'])
            except Exception:
                attempt['status'] = 'failed_evidence_validation'
                raise
            atomic_json(path, matrix)
            emit('matrix_cell_verified', cell=cell['id'], label=label)
            if stop_after:
                matrix['status'] = 'stopped_' + stop_after
                break
        else:
            matrix['status'] = 'smoke_complete' if args.phase == 'smoke' else 'complete'
    except BoundaryStop as error:
        matrix['status'] = 'stopped_' + str(error)
        emit('matrix_load_stop', reason=str(error))
    except BaseException as error:
        matrix['status'] = 'stopped_error'
        invocation['failure_type'] = type(error).__name__
        raise
    finally:
        restoration = {'status': 'skipped', 'reason': 'Failed or active native work must be inspected before any restart'}
        try:
            verify_private_configuration(args, configuration)
            invocation['private_configuration_unchanged'] = True
        except (OSError, ValueError):
            invocation['private_configuration_unchanged'] = False
            matrix['status'] = 'stopped_private_configuration_changed'
        safe_stop = matrix['status'] not in ('stopped_error', 'stopped_failed_trial', 'stopped_source_changed') and all(
            all(attempt.get('status') == 'verified' for attempt in cell['attempts']) for cell in matrix['cells'])
        if safe_stop and invocation['private_configuration_unchanged'] and client is not None:
            try:
                restart_strategy(args, client, 'proposed', emit, restoration_deadline, check_shared_load=False)
                verify_private_configuration(args, configuration)
                restoration = {'status': 'restored', 'configuration': bench.verify_strategy(REPO, 'proposed', args.stack.resolve())}
            except Exception as error:
                restoration = {'status': 'not_restored', 'failure_type': type(error).__name__,
                               'reason': 'No forced cancellation or restart without verified quiescence'}
        try:
            verify_private_configuration(args, configuration)
        except (OSError, ValueError):
            invocation['private_configuration_unchanged'] = False
            matrix['status'] = 'stopped_private_configuration_changed'
        invocation['restoration'] = restoration
        emit('final_strategy_restoration', **restoration)
        invocation.update(ended_at_ms=native.now(), status=matrix['status'])
        atomic_json(path, matrix)
        emit('matrix_stopped', status=matrix['status'],
             verified_cells=sum(verified_cell(cell, args.output, args.stack) for cell in matrix['cells']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'run'])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--phase', choices=['smoke', 'full'], default='smoke')
    parser.add_argument('--repetitions', type=int, default=5)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--wall-seconds', type=int, default=5400)
    parser.add_argument('--trial-timeout', type=int, default=600)
    parser.add_argument('--proxy-health', default='http://127.0.0.1:28031/healthz')
    for name in ('account', 'runtime-config', 'stack', 'computer', 'computer-state', 'logs', 'requests', 'gpu-observations', 'slot-observations'):
        parser.add_argument('--' + name, type=Path)
    args = parser.parse_args()
    if not 1 <= args.repetitions <= 5 or not 120 <= args.wall_seconds <= 5400 or not 60 <= args.trial_timeout <= 1800:
        parser.error('Use1..5 repetitions, wall120..5400s and trial60..1800s')
    if args.action == 'plan':
        args.output.mkdir(parents=True, exist_ok=True)
        atomic_json(args.output / 'matrix-plan.json', {'status': 'planned_not_executed', 'cells': matrix_cells(args.repetitions),
            'smoke_cells': 3, 'smoke_is_part_of_full_matrix': True, 'maximum_wall_seconds_per_invocation': args.wall_seconds,
            'order_note': 'Strategy order varies by repetition; scenario order rotates. Five repetitions cannot be perfectly balanced across three positions.'})
        print(json.dumps({'status': 'planned_not_executed', 'trials': 9 * args.repetitions}))
        return
    if any(getattr(args, name) is None for name in ('account', 'runtime_config', 'stack', 'computer', 'computer_state', 'logs', 'requests', 'gpu_observations', 'slot_observations')):
        parser.error('Live matrix requires all private identity/state/log/request/observation paths')
    run_matrix(args)


if __name__ == '__main__':
    main()
