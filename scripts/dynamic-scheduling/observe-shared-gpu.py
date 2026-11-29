#!/usr/bin/env python3
"""Bounded read-only shared GPU observations; measurements are not per-Task utilization."""
import argparse
import json
import subprocess
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=1800)
    parser.add_argument('--interval', type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 7200 or not 2 <= args.interval <= 60:
        raise ValueError('Use a bounded, low-frequency observation interval')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.seconds
    while time.monotonic() < deadline:
        row = {'at_ms': time.time_ns() // 1_000_000, 'scope': 'shared_device_not_per_task'}
        try:
            result = subprocess.run(['nvidia-smi',
                '--query-gpu=index,utilization.gpu,memory.used,memory.total,power.draw',
                '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5, check=True)
            row['gpus'] = [dict(zip(('index', 'utilization_percent', 'memory_used_mib',
                'memory_total_mib', 'power_watts'), map(float, line.split(','))))
                for line in result.stdout.strip().splitlines()]
            row['host_load_average'] = Path('/proc/loadavg').read_text().split()[:3]
        except Exception as error:
            row['unavailable'] = type(error).__name__
        with args.output.open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        time.sleep(min(args.interval, max(0, deadline - time.monotonic())))


if __name__ == '__main__':
    main()
