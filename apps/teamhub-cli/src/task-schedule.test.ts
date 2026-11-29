import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { runCli } from "./cli.js";
import { writeCliConfig } from "./test-support/cli-config.js";
import { requestBodyText, requestUrlText } from "./test-support/fetch-text.js";

const directories: string[] = [];
afterEach(async () => {
  await Promise.all(
    directories
      .splice(0)
      .map((directory) => rm(directory, { recursive: true, force: true })),
  );
});
const valid = [
  "--task-id",
  "task_existing",
  "--expected-version",
  "4",
  "--priority",
  "95.5",
  "--reason",
  "Human moved submission earlier",
];

async function fixture(scope: "room" | "task" = "room") {
  const directory = await mkdtemp(path.join(tmpdir(), "task-schedule-"));
  directories.push(directory);
  const env = writeCliConfig(directory, {
    scope: { kind: scope, id: `${scope}_meta` },
  });
  await writeFile(
    path.join(directory, "run.json"),
    JSON.stringify({ run_id: "run_human_1" }),
    { mode: 0o600 },
  );
  const calls: {
    url: string;
    body: Record<string, unknown>;
    headers: Headers;
  }[] = [];
  const fetcher = vi.fn<typeof fetch>(async (url, options) => {
    calls.push({
      url: requestUrlText(url),
      body: JSON.parse(requestBodyText(options?.body)),
      headers: new Headers(options?.headers),
    });
    return Response.json({
      accepted: true,
      task_id: "task_existing",
      version: 5,
      priority: 95.5,
      duplicate_request: false,
      source_message_id: "message_human_1",
    });
  });
  const stdout: string[] = [],
    stderr: string[] = [];
  const run = (flags: string[]) =>
    runCli(["task", "schedule", ...flags], {
      cwd: directory,
      env,
      fetch: fetcher,
      stdout: (value) => {
        stdout.push(value);
      },
      stderr: (value) => {
        stderr.push(value);
      },
    });
  return { run, calls, fetcher, stdout, stderr };
}

describe("existing Task scheduling CLI", () => {
  it("passes the captured version, explicit priority and native Run identity without choosing a source message", async () => {
    const f = await fixture();
    expect(
      await f.run([...valid, "--operation-id", "schedule-1", "--json"]),
    ).toBe(0);
    expect(f.calls).toHaveLength(1);
    expect(f.calls[0]!.url).toMatch(/\/api\/agent\/v1\/tasks\/schedule$/u);
    expect(f.calls[0]!.headers.get("x-teamhub-run-id")).toBe("run_human_1");
    expect(f.calls[0]!.headers.get("x-teamhub-context-id")).toBe("room_meta");
    expect(f.calls[0]!.body).toEqual({
      task_id: "task_existing",
      expected_version: 4,
      priority: 95.5,
      reason: "Human moved submission earlier",
      invocation_id: expect.stringMatching(
        /^agent-invocation-sha256:[a-f0-9]{64}$/u,
      ),
    });
    expect(JSON.parse(f.stdout.join(""))).toMatchObject({
      version: 5,
      priority: 95.5,
      source_message_id: "message_human_1",
    });
    expect(await f.run([...valid, "--operation-id", "schedule-1"])).toBe(0);
    expect(f.calls[1]!.body.invocation_id).toBe(f.calls[0]!.body.invocation_id);
    expect(f.stdout.join("")).toContain("Task scheduling updated");
    expect(f.stdout.join("")).not.toContain("Task completed");
  });

  it.each([["--deadline", "2026-11-30T18:00:00+08:00"], ["--clear-deadline"]])(
    "encodes the explicit deadline action %s",
    async (...flags) => {
      const f = await fixture();
      expect(await f.run([...valid, ...flags])).toBe(0);
      if (flags[0] === "--deadline")
        expect(f.calls[0]!.body.deadline).toBe(flags[1]);
      else expect(f.calls[0]!.body.clear_deadline).toBe(true);
    },
  );

  it("rejects an AlterEgo attempting to schedule from its Task context", async () => {
    const f = await fixture("task");
    expect(await f.run(valid)).not.toBe(0);
    expect(f.fetcher).not.toHaveBeenCalled();
  });

  it.each([
    ["--priority", "NaN"],
    ["--priority", "Infinity"],
    ["--priority", "101"],
    ["--priority", "-1"],
    ["--priority", "0x10"],
    ["--expected-version", "0"],
    ["--expected-version", "1.5"],
    ["--reason", "  "],
    ["--reason", "😀".repeat(1001)],
    ["--deadline", "2026-11-30T18:00:00"],
  ])("rejects invalid %s before reading configuration", async (flag, value) => {
    const flags = [...valid];
    const position = flags.indexOf(flag);
    if (position >= 0) flags[position + 1] = value;
    else flags.push(flag, value);
    const fetcher = vi.fn<typeof fetch>();
    const code = await runCli(["task", "schedule", ...flags], {
      cwd: "/",
      env: {},
      fetch: fetcher,
      stdout: () => undefined,
      stderr: () => undefined,
    });
    expect(code).toBe(2);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("rejects setting and clearing the deadline together", async () => {
    const f = await fixture();
    expect(
      await f.run([
        ...valid,
        "--deadline",
        "2026-11-30T18:00:00Z",
        "--clear-deadline",
      ]),
    ).toBe(2);
    expect(f.fetcher).not.toHaveBeenCalled();
  });
});
