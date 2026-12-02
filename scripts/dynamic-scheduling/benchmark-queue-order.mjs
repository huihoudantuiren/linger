/** Bounded CPU comparison of ModelQueue implementations; no model or network. */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  appendFileSync,
  mkdirSync,
  readFileSync,
  statfsSync,
  writeFileSync,
} from "node:fs";
import { cpus, freemem, loadavg, platform } from "node:os";
import { dirname, parse, resolve } from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import ts from "typescript";
import { RunPriority } from "../../apps/node-services/src/model-tasks.ts";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const queuePath = "apps/node-services/src/agent/runner-gateway/model-queue.ts";
const endpoint = { computerId: "cpu-microbenchmark", runtimeType: "pi" };
const done = { outcome: "completed" };
const { values } = parseArgs({
  options: {
    base: { type: "string" },
    output: { type: "string" },
    timing: { type: "string", default: "short" },
    "baseline-control": { type: "boolean", default: false },
  },
  strict: true,
});
assert.ok(
  values.base && values.output,
  "Usage: AGENT_LOG_LEVEL=off node --expose-gc --import tsx scripts/dynamic-scheduling/benchmark-queue-order.mjs --base <commit> --output <new.jsonl> [--timing short|steady|calibrated] [--baseline-control]",
);
assert.ok(
  ["short", "steady", "calibrated"].includes(values.timing),
  "Timing must be short, steady or calibrated",
);
const sizes =
  values.timing === "short" ? [1, 8, 32, 128] : [1, 8, 16, 32, 64, 128];
const settleMs = values.timing === "calibrated" ? 50 : 0;
const modes = ["burst", "refresh", "priority-churn"];
const measuredRounds = 7;
const hash = (value) => createHash("sha256").update(value).digest("hex");
const git = (...args) =>
  execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();

async function loadQueue(source) {
  const result = ts.transpileModule(source, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.ESNext,
    },
    reportDiagnostics: true,
  });
  assert.equal(
    result.diagnostics.filter(
      (row) => row.category === ts.DiagnosticCategory.Error,
    ).length,
    0,
  );
  // Only the selected queue source differs; both modules use the same live dependencies.
  const code = result.outputText.replace(
    /from (["'])(\.[^"']+)\1/g,
    (_, quote, specifier) => {
      const path = resolve(
        root,
        dirname(queuePath),
        specifier.replace(/\.js$/, ".ts"),
      );
      return `from ${quote}${pathToFileURL(path).href}${quote}`;
    },
  );
  return (
    await import(
      `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`
    )
  ).ModelQueue;
}

function resources() {
  const gib = 1024 ** 3;
  const available =
    platform() === "linux"
      ? Number(
          /^MemAvailable:\s+(\d+)/m.exec(
            readFileSync("/proc/meminfo", "utf8"),
          )?.[1],
        ) * 1024
      : freemem();
  const rootDisk = statfsSync(parse(root).root);
  const workDisk = statfsSync(root);
  const row = {
    load_1m: loadavg()[0],
    available_memory_gib: available / gib,
    root_free_gib: (rootDisk.bavail * rootDisk.bsize) / gib,
    work_free_gib: (workDisk.bavail * workDisk.bsize) / gib,
  };
  assert.ok(
    row.load_1m <= cpus().length / 2,
    `Host load exceeds the bounded CPU admission limit: ${JSON.stringify(row)}`,
  );
  assert.ok(
    row.available_memory_gib >= 8 &&
      row.root_free_gib >= 1 &&
      row.work_free_gib >= 5,
    `Insufficient free resources: ${JSON.stringify(row)}`,
  );
  return row;
}

async function prepare(Queue, size) {
  const queue = new Queue(() => ({ initial: 1, max: 1 }));
  const holder = await queue.acquire(
    endpoint,
    { key: "holder", kind: "task", priority: 12 },
    new AbortController().signal,
  );
  const rows = Array.from({ length: size }, (_, index) => {
    const priority = new RunPriority(12);
    priority.setTaskScore(((index * 17) % 5) * 20);
    return { key: String(index), kind: "task", priority, index };
  });
  const order = [];
  const promises = rows.map((work) =>
    queue
      .acquire(endpoint, work, new AbortController().signal)
      .then((lease) => {
        order.push(work.index);
        lease.release(done);
      }),
  );
  return { queue, holder, rows, order, promises };
}

function verify(context) {
  const expected = [...context.rows]
    .sort((a, b) => a.priority.value - b.priority.value || a.index - b.index)
    .map((row) => row.index);
  assert.deepEqual(context.order, expected, "Dispatch order changed");
  const snapshot = context.queue.snapshot(endpoint);
  assert.deepEqual(
    [snapshot.active, snapshot.waiting, snapshot.suspended],
    [0, 0, 0],
    "Leaked queue work",
  );
  return hash(JSON.stringify(context.order));
}

function startTimer() {
  return { cpu: process.cpuUsage(), wall: performance.now() };
}

function endTimer(start) {
  const wallMs = performance.now() - start.wall;
  const cpu = process.cpuUsage(start.cpu);
  return { wall_ms: wallMs, cpu_ms: (cpu.user + cpu.system) / 1000 };
}

async function measure(Queue, mode, size) {
  let timing = { wall_ms: 0, cpu_ms: 0 };
  let dispatchHash;
  const operations = operationCount(mode, size);
  if (mode === "burst") {
    for (let operation = 0; operation < operations; operation++) {
      const start = startTimer();
      const context = await prepare(Queue, size);
      context.holder.release(done);
      await Promise.all(context.promises);
      const elapsed = endTimer(start);
      timing.wall_ms += elapsed.wall_ms;
      timing.cpu_ms += elapsed.cpu_ms;
      dispatchHash = verify(context);
    }
  } else {
    const context = await prepare(Queue, size);
    const start = startTimer();
    for (let operation = 0; operation < operations; operation++) {
      if (mode === "priority-churn")
        context.rows[operation % size].priority.setTaskScore(
          (operation * 17) % 101,
        );
      context.queue.refreshEndpoint(endpoint);
    }
    timing = endTimer(start);
    context.holder.release(done);
    await Promise.all(context.promises);
    dispatchHash = verify(context);
  }
  return {
    ...timing,
    operations,
    microseconds_per_operation: (timing.wall_ms * 1000) / operations,
    dispatch_sha256: dispatchHash,
  };
}

function operationCount(mode, size) {
  if (values.timing === "short")
    return mode === "burst" ? 128 : mode === "refresh" ? 4096 : 256;
  if (mode === "burst") return Math.max(128, 4096 / size);
  if (mode === "refresh") {
    if (values.timing === "calibrated") return size < 16 ? 524288 : 131072;
    return 65536;
  }
  return size < 16 ? 16384 : 8192;
}

assert.equal(
  process.env.AGENT_LOG_LEVEL,
  "off",
  "Set AGENT_LOG_LEVEL=off equally for both arms",
);
assert.equal(typeof global.gc, "function", "Run Node with --expose-gc");
const base = git(
  "rev-parse",
  "--verify",
  "--end-of-options",
  `${values.base}^{commit}`,
);
const changed = git(
  "diff",
  "--name-only",
  base,
  "--",
  "apps/node-services/src",
  "packages",
  "contracts",
  "package.json",
  "pnpm-lock.yaml",
)
  .split("\n")
  .filter(Boolean);
assert.ok(
  changed.every((path) => path === queuePath || path.endsWith(".md")),
  "Benchmark requires identical runtime dependencies outside ModelQueue",
);
const sources = {
  baseline: git("show", `${base}:${queuePath}`),
  candidate: readFileSync(resolve(root, queuePath), "utf8").trim(),
};
const candidateInput = sources.candidate;
if (values["baseline-control"]) sources.candidate = sources.baseline;
const constructors = {
  baseline: await loadQueue(sources.baseline),
  candidate: await loadQueue(sources.candidate),
};
const output = resolve(values.output);
mkdirSync(dirname(output), { recursive: true });
writeFileSync(
  output,
  JSON.stringify({
    type: "manifest",
    version: 2,
    base_commit: base,
    node: process.version,
    typescript: ts.version,
    cpu: cpus()[0].model,
    logical_cpus: cpus().length,
    platform: platform(),
    measured_rounds: measuredRounds,
    sizes,
    modes,
    warmup_rounds: 2,
    timing: values.timing,
    settle_ms: settleMs,
    baseline_control: values["baseline-control"],
    operations: Object.fromEntries(
      modes.map((mode) => [
        mode,
        Object.fromEntries(
          sizes.map((size) => [size, operationCount(mode, size)]),
        ),
      ]),
    ),
    logging: "off",
    gc: "before each cell; automatic in-cell GC stays included",
    source_sha256: Object.fromEntries(
      Object.entries(sources).map(([arm, source]) => [arm, hash(source)]),
    ),
    harness_sha256: hash(readFileSync(fileURLToPath(import.meta.url))),
    scope:
      "ModelQueue CPU microbenchmark; excludes inference, tools, network and application end-to-end latency",
  }) + "\n",
  { flag: "wx" },
);
const write = (row) => appendFileSync(output, JSON.stringify(row) + "\n");
const started = performance.now();
let current;
try {
  for (const phase of ["warmup", "measured"]) {
    for (
      let round = 0;
      round < (phase === "warmup" ? 2 : measuredRounds);
      round++
    ) {
      for (const mode of modes) {
        for (const size of sizes) {
          const arms =
            round % 2 ? ["candidate", "baseline"] : ["baseline", "candidate"];
          let expected;
          for (const arm of arms) {
            current = { phase, round, mode, size, arm };
            assert.ok(
              performance.now() - started < 120_000,
              "Invocation exceeded its time budget",
            );
            const before = resources();
            global.gc();
            if (settleMs)
              await new Promise((resolve) => setTimeout(resolve, settleMs));
            const result = await measure(constructors[arm], mode, size);
            expected ??= result.dispatch_sha256;
            assert.equal(
              result.dispatch_sha256,
              expected,
              "Paired dispatch traces differ",
            );
            write({
              type: "sample",
              ...current,
              status: "passed",
              ...result,
              resources: before,
              rss_bytes: process.memoryUsage().rss,
            });
          }
        }
      }
    }
  }
  assert.equal(
    readFileSync(resolve(root, queuePath), "utf8").trim(),
    candidateInput,
    "Candidate source changed during measurement",
  );
  write({
    type: "complete",
    measured_cells: measuredRounds * sizes.length * modes.length * 2,
  });
  console.log(
    `Saved ${measuredRounds * sizes.length * modes.length * 2} measured cells and ${2 * sizes.length * modes.length * 2} excluded warm-up cells to ${values.output}`,
  );
} catch (error) {
  write({
    type: "failure",
    ...current,
    error:
      error instanceof Error ? error.message.slice(0, 500) : "Benchmark failed",
  });
  throw error;
}
