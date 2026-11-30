"""Bounded real SQLite tools for the optional native Pi experiment."""

import argparse
import json
from pathlib import Path
import resource
import sqlite3
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("left", "right", "merge"))
    parser.add_argument("--dependent", action="store_true")
    args = parser.parse_args()
    started = time.perf_counter()
    before = resource.getrusage(resource.RUSAGE_SELF)

    if args.stage == "merge":
        left = json.loads(Path("left.json").read_text())
        right = json.loads(Path("right.json").read_text())
        result = {"rows": left["rows"] + right["rows"], "sum": left["sum"] + right["sum"]}
    else:
        if args.dependent and args.stage == "right":
            previous = json.loads(Path("left.json").read_text())
            if previous["rows"] != 10000:
                raise ValueError("dependency result is incomplete")
        database = Path(args.stage + ".sqlite")
        if database.exists():
            raise FileExistsError(database)
        with Path("input.jsonl").open() as source:
            rows = [json.loads(line) for line in source]
        if len(rows) != 20000:
            raise ValueError("unexpected fixture size")
        selected = [
            (row["key"], row["value"])
            for row in rows
            if (row["key"] < 10000) == (args.stage == "left")
        ]
        connection = sqlite3.connect(database)
        try:
            connection.execute("CREATE TABLE entries (key INTEGER PRIMARY KEY, value INTEGER)")
            connection.executemany("INSERT INTO entries VALUES (?, ?)", selected)
            connection.commit()
            count, total = connection.execute("SELECT COUNT(*), SUM(value) FROM entries").fetchone()
        finally:
            connection.close()
        result = {"rows": count, "sum": total}

    rendered = json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
    with Path(args.stage + ".json").open("x") as output:
        output.write(rendered)
    after = resource.getrusage(resource.RUSAGE_SELF)
    metrics = {
        "wall_ms": (time.perf_counter() - started) * 1000,
        "cpu_ms": (after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime) * 1000,
        "max_rss_kib": after.ru_maxrss,
    }
    with Path(args.stage + "-metrics.json").open("x") as output:
        json.dump(metrics, output, sort_keys=True)
        output.write("\n")
    print(rendered, end="")


if __name__ == "__main__":
    main()
