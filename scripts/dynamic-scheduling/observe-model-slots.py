#!/usr/bin/env python3
"""Observe shared endpoint occupancy without reading other users' prompts or outputs."""
import argparse
import json
import time
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=3600)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 7200:
        raise ValueError('Observation must be bounded')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + args.seconds
    args.output.parent.mkdir(parents=True, exist_ok=True)
    while time.monotonic() < deadline:
        row = {'at_ms': time.time_ns() // 1_000_000, 'scope': 'shared_endpoint_aggregate'}
        try:
            with opener.open(args.endpoint.rstrip('/') + '/slots', timeout=3) as response:
                slots = json.load(response)
            row['total_slots'] = len(slots)
            row['active_slots'] = sum(bool(slot.get('is_processing')) for slot in slots)
            # Parameters distinguish observed workloads but do not identify owners.
            row['active_nonzero_temperature_slots'] = sum(bool(slot.get('is_processing')) and
                slot.get('params', {}).get('temperature', 0) != 0 for slot in slots)
        except Exception as error:
            row['unavailable'] = type(error).__name__
        with args.output.open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        time.sleep(min(5, max(0, deadline - time.monotonic())))


if __name__ == '__main__':
    main()
