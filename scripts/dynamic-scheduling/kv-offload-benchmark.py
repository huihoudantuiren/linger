#!/usr/bin/env python3
"""Opt-in, owned CPU llama.cpp experiment; never connects to a shared server."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "apps/computer/local-daemon/internal/provider/native/testdata/tool_granularity.py"
ARMS = ("native-ram", "recompute", "offload-demand", "offload-prefetch",
        "warm-native-ram", "warm-offload-prefetch")
MODEL_SHA256 = "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(2**20), b""):
            result.update(chunk)
    return result.hexdigest()


def json_write(path, value):
    with path.open("x") as output:
        json.dump(value, output, indent=2, allow_nan=False)
        output.write("\n")


def resource_snapshot(directory):
    def free(path):
        status = os.statvfs(path)
        return status.f_bavail * status.f_frsize / 2**30
    memory = {line.split(":", 1)[0]: line.split(":", 1)[1].strip()
              for line in Path("/proc/meminfo").read_text().splitlines()}
    return {"root_free_gib": free("/"), "work_free_gib": free(directory),
            "mem_available_gib": int(memory["MemAvailable"].split()[0]) / 2**20,
            "load_1": os.getloadavg()[0], "logical_cpus": os.cpu_count()}


def check_resources(resources):
    if (resources["root_free_gib"] < 1 or resources["work_free_gib"] < 5
            or resources["mem_available_gib"] < 8
            or resources["load_1"] > resources["logical_cpus"] / 2):
        raise RuntimeError("resource stop before new work")


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=45)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class OwnedServer:
    def __init__(self, args, directory, native_ram):
        self.args, self.directory, self.native_ram = args, directory, native_ram
        self.process = None
        self.requests = []
        self.temporary = None
        self.log = None

    def __enter__(self):
        flash_attn = getattr(self.args, "flash_attn", "auto")
        if flash_attn not in ("auto", "off"):
            raise ValueError("owned CPU flash attention must be auto or off")
        prefill_threads = getattr(self.args, "prefill_threads", 1)
        if type(prefill_threads) is not int or prefill_threads not in (1, 2):
            raise ValueError("owned CPU prefill threads must be 1 or 2")
        self.temporary = tempfile.TemporaryDirectory(prefix="kv-", dir=self.args.temp_parent)
        self.socket = Path(self.temporary.name) / "s.sock"
        if len(str(self.socket).encode()) >= 100:
            self.temporary.cleanup()
            raise ValueError("choose a short owned temporary parent for the Unix socket")
        self.states = self.directory / "states"
        self.states.mkdir(mode=0o700)
        cache_ram_mib = getattr(self.args, "cache_ram_mib", 128)
        if type(cache_ram_mib) is not int or not 1 <= cache_ram_mib <= 128:
            self.temporary.cleanup()
            raise ValueError("owned native RAM cache must be between 1 and 128 MiB")
        command = [str(self.args.server), "--model", str(self.args.model),
                   "--host", str(self.socket), "--offline", "--no-webui",
                   "--device", "none", "--n-gpu-layers", "0", "--no-kv-offload",
                   "--threads", "1", "--threads-batch", str(prefill_threads), "--threads-http", "2",
                   "--poll", "0", "--poll-batch", "0", "--parallel", "1",
                   "--ctx-size", "1024", "--batch-size", "128", "--ubatch-size", "128",
                   "--flash-attn", flash_attn,
                   "--cache-ram", str(cache_ram_mib) if self.native_ram else "0",
                   "--cache-idle-slots" if self.native_ram else "--no-cache-idle-slots",
                   "--slots", "--slot-save-path", str(self.states), "--n-predict", "4"]
        environment = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_ARG_")}
        environment.update(CUDA_VISIBLE_DEVICES="", HIP_VISIBLE_DEVICES="",
                           OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
                           TMPDIR=self.temporary.name)
        self.log = (self.directory / "server.log").open("x")
        began = time.perf_counter()
        try:
            self.process = subprocess.Popen(command, env=environment, stdout=self.log,
                                            stderr=subprocess.STDOUT, start_new_session=True)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("owned server exited during startup; inspect retained log")
                if self.socket.exists():
                    try:
                        if self.request("GET", "/health", record=False)["status"] == "ok":
                            self.startup_ms = (time.perf_counter() - began) * 1000
                            self.props = self.request("GET", "/props", record=False)
                            return self
                    except (OSError, RuntimeError):
                        pass
                time.sleep(0.1)
            raise TimeoutError("owned server startup exceeded 45 seconds")
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise

    def request(self, method, path, body=None, record=True, label="administration"):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("owned child is not alive")
        started = time.perf_counter()
        connection = UnixHTTP(self.socket)
        entry = {"label": label, "path": path, "status": "started"}
        if record:
            self.requests.append(entry)
        try:
            encoded = None if body is None else json.dumps(body).encode()
            connection.request(method, path, encoded, {"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(2**21 + 1)
            if len(raw) > 2**21 or response.status != 200:
                raise RuntimeError(f"owned backend request failed: HTTP {response.status}")
            value = json.loads(raw)
            entry.update(status="completed", response=value)
        except Exception as error:
            entry.update(status="failed", error_type=type(error).__name__)
            raise
        finally:
            connection.close()
            entry["elapsed_ms"] = (time.perf_counter() - started) * 1000
        return value

    def tokenize(self, content):
        return self.request("POST", "/tokenize", {"content": content, "add_special": False},
                            label="tokenize")["tokens"]

    def infer(self, tokens, predict, label):
        response = self.request("POST", "/completion",
                                {"prompt": tokens, "n_predict": predict, "temperature": 0,
                                 "seed": 0, "cache_prompt": True, "return_tokens": True},
                                label=label)
        generated = response["tokens"]
        if (not isinstance(generated, list) or len(generated) > predict
                or (predict > 0 and not generated)):
            raise ValueError("invalid generated-token sequence")
        if predict == 0 and (generated or response["tokens_predicted"] != 0):
            raise ValueError("static warm-up generated output")
        if response["timings"]["prompt_n"] < 0 or response["timings"]["cache_n"] < 0:
            raise ValueError("invalid prompt/cache counters")
        return response

    def state(self, action):
        return self.request("POST", f"/slots/0?action={action}", {"filename": "a.bin"}, label=action)

    def __exit__(self, *unused):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            if self.process.poll() is None:
                raise RuntimeError("owned process cleanup unconfirmed")
        if self.log is not None:
            self.log.close()
        if self.temporary is not None:
            self.temporary.cleanup()


def prepare_tool(directory):
    directory.mkdir(mode=0o700)
    with (directory / "input.jsonl").open("x") as output:
        for key in range(20000):
            output.write(json.dumps({"key": key, "value": key % 997}, separators=(",", ":")) + "\n")


def run_tool(directory, started):
    begin = time.perf_counter()
    started.set()
    with (directory / "tool.log").open("x") as output:
        for stage in ("left", "right", "merge"):
            subprocess.run([sys.executable, str(TOOL), stage], cwd=directory,
                           stdout=output, stderr=subprocess.STDOUT, check=True, timeout=15)
    result = json.loads((directory / "merge.json").read_text())
    total = sum(key % 997 for key in range(20000))
    if result != {"rows": 20000, "sum": total}:
        raise ValueError("tool effect mismatch")
    return {"elapsed_ms": (time.perf_counter() - begin) * 1000,
            "output_sha256": digest(directory / "merge.json"), "result": result}


def verify_snapshot(saved, restored, path):
    if (saved["n_saved"] <= 0 or saved["n_written"] != path.stat().st_size
            or restored["n_restored"] != saved["n_saved"]
            or restored["n_read"] != saved["n_written"]):
        raise ValueError("KV snapshot count/size mismatch")


def run_trial(args, round_, arm, expected):
    name = f"r{round_}-{arm}"
    directory = args.output / name
    directory.mkdir(mode=0o700)
    row = {"id": name, "round": round_, "arm": arm, "status": "failed", "errors": []}
    server = None
    try:
        row["resources"] = resource_snapshot(args.output)
        check_resources(row["resources"])
        prepare_tool(directory / "tool")
        with OwnedServer(args, directory, "native-ram" in arm) as server:
            row["startup_ms"] = server.startup_ms
            row["build_info"] = server.props["build_info"]
            static = server.tokenize("Static context for a cache experiment.\n" + "".join(
                f"Reference entry {i}: value {i % 31}.\n" for i in range(200)))[:256]
            if len(static) != 256:
                raise ValueError("wrong static prefix length")
            first_tokens = static + server.tokenize("\nQuestion A: Complete the sequence one, two, three,")
            other_tokens = server.tokenize("Independent session B: Complete the sequence red, green,")
            suffix = server.tokenize('\nTool result: {"rows":20000,"sum":' + str(sum(i % 997 for i in range(20000))) + '}\nContinue the numbered list:')
            row["input_sha256"] = hashlib.sha256(json.dumps([static, first_tokens, other_tokens, suffix]).encode()).hexdigest()
            sequence_start = time.perf_counter()
            if arm.startswith("warm-"):
                # The declared amendment uses one token, charged to warm-up cost.
                # This build returned one token even when zero was requested.
                server.infer(static, 1, "warmup")
            arrival = time.perf_counter()
            first = server.infer(first_tokens, 4, "first")
            manual = "offload" in arm
            saved = server.state("save") if manual else None
            other = server.infer(other_tokens, 1, "other")
            tool_started = threading.Event()
            if "prefetch" in arm:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(run_tool, directory / "tool", tool_started)
                    if not tool_started.wait(timeout=5):
                        raise TimeoutError("owned tool failed to start")
                    restored = server.state("restore")
                    tool = future.result(timeout=45)
            else:
                tool = run_tool(directory / "tool", tool_started)
                restored = server.state("restore") if manual else None
            if manual:
                snapshot = server.states / "a.bin"
                verify_snapshot(saved, restored, snapshot)
            continuation = first_tokens + first["tokens"] + suffix
            result = server.infer(continuation, 4, "resume")
            ended = time.perf_counter()
            row.update(total_ms=(ended-sequence_start)*1000, after_warmup_ms=(ended-arrival)*1000,
                       tool=tool, static_tokens=len(static), first_tokens=len(first_tokens),
                       resume_tokens=len(continuation), generation=[first["tokens"], other["tokens"], result["tokens"]])
            # Cold recomputation is a diagnostic comparator, not the strong baseline.
            if manual and result["timings"]["cache_n"] < len(first_tokens):
                raise ValueError("HTTP restore succeeded without the expected prefix reuse")
            if arm.startswith("warm-") and first["timings"]["cache_n"] < len(static)-1:
                raise ValueError("static prefill did not produce observable cache reuse")
            if expected is not None and row["generation"] != expected:
                raise ValueError("generated token sequences differ across arms")
            row["request_count"] = sum(r["path"] == "/completion" for r in server.requests)
            if row["request_count"] != (4 if arm.startswith("warm-") else 3):
                raise ValueError("unexpected inference request count")
            if manual:
                row.update(snapshot_bytes=snapshot.stat().st_size, snapshot_sha256=digest(snapshot))
            process_status = {line.split(":", 1)[0]: line.split(":", 1)[1].strip()
                              for line in Path(f"/proc/{server.process.pid}/status").read_text().splitlines()}
            row["server_peak_rss_kib"] = int(process_status["VmHWM"].split()[0])
            row["status"] = "passed"
        print(json.dumps({"id": name, "status": row["status"], "total_ms": row["total_ms"],
                          "resume_cache_n": result["timings"]["cache_n"]}), flush=True)
        return row["generation"]
    except Exception as error:
        row["errors"].append({"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        if server is not None:
            json_write(directory / "requests.json", server.requests)
            row["cleanup_confirmed"] = server.process is None or server.process.poll() is not None
        json_write(directory / "trial.json", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--temp-parent", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, choices=(1, 3), required=True)
    args = parser.parse_args()
    args.server, args.model = args.server.resolve(strict=True), args.model.resolve(strict=True)
    args.temp_parent = args.temp_parent.resolve(strict=True)
    if not args.server.is_file() or not args.model.is_file():
        raise ValueError("explicit server executable and model file required")
    if digest(args.model) != MODEL_SHA256:
        raise ValueError("model differs from the declared Qwen3-0.6B Q8_0 artifact")
    args.output = args.output.resolve()
    args.output.mkdir(mode=0o700)
    plan = {"rounds": args.rounds, "arms": ARMS, "planned": args.rounds * len(ARMS),
            "source_sha256": digest(Path(__file__)), "tool_source_sha256": digest(TOOL),
            "model_sha256": MODEL_SHA256, "executable_sha256": digest(args.server),
            "scope": "real CPU model/KV state; no GPU transfer or full Linger workflow claim"}
    json_write(args.output / "plan.json", plan)
    started = time.monotonic()
    expected = None
    for round_ in range(args.rounds):
        for offset in range(len(ARMS)):
            if time.monotonic() - started > 900:
                raise TimeoutError("phase lifetime exceeded 900 seconds; no more trials")
            arm = ARMS[(offset + round_) % len(ARMS)]
            expected = run_trial(args, round_, arm, expected)


if __name__ == "__main__":
    main()
