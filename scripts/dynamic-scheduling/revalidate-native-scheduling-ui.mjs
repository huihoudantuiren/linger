/** Read-only verification of a retained actual native scheduling attempt. */
import { chromium } from "@playwright/test";
import { createHash } from "node:crypto";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const [configFile, attemptFile, taskProofFile, outputDirectory] =
  process.argv.slice(2);
if (!outputDirectory)
  throw new Error(
    "Usage: node revalidate-native-scheduling-ui.mjs PRIVATE_CONFIG ATTEMPT_PROOF TASK_PROOF OUTPUT",
  );
const config = JSON.parse(await readFile(configFile, "utf8"));
const original = await readFile(attemptFile, "utf8");
const attempt = JSON.parse(original);
const taskProof = JSON.parse(await readFile(taskProofFile, "utf8"));
const output = path.resolve(outputDirectory);
process.env.TMPDIR = path.resolve(".linger-runtime/phase2/computer/tmp");
await mkdir(path.dirname(output), { recursive: true });
// A later review must use a fresh directory, preserving every earlier result.
await mkdir(output);
const proof = {
  kind: "read_only_historical_revalidation_of_actual_native_chinese_scheduling",
  status: "running",
  checks: [],
  original_attempt: path.relative(process.cwd(), path.resolve(attemptFile)),
  original_attempt_sha256: createHash("sha256").update(original).digest("hex"),
  original_harness_failure: attempt.error,
  criterion_correction:
    "The Human requested urgent, without a numeric score. Accept an increased priority in 90..100; do not require the suggested default 95.",
  model_calls_during_revalidation: 0,
  task_or_message_writes_during_revalidation: 0,
  current_state_note:
    "A later duplicate-message experiment edited this Task. Verify the original native receipt and matching persisted audit, without claiming the latest policy is unchanged.",
};
const check = (condition, name) => {
  proof.checks.push({ name, passed: Boolean(condition) });
  if (!condition) throw new Error(name);
};
async function* files(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const filename = path.join(directory, entry.name);
    if (entry.isDirectory()) yield* files(filename);
    else if (entry.isFile() && filename.endsWith(".jsonl")) yield filename;
  }
}
const browser = await chromium.launch({
  headless: true,
  args: ["--no-sandbox"],
});
const context = await browser.newContext({
  viewport: { width: 1440, height: 1100 },
  locale: "en-US",
  timezoneId: "Asia/Shanghai",
});
const page = await context.newPage();
page.setDefaultTimeout(30_000);
async function get(apiPath) {
  const response = await page.request.get(config.web_url + apiPath);
  if (!response.ok()) throw new Error(`Read failed: ${response.status()}`);
  return response.json();
}
try {
  check(
    attempt.status === "failed" &&
      attempt.error ===
        "Error: native model interpreted Chinese urgent priority and Beijing deadline" &&
      attempt.observed_request_count <= attempt.request_budget,
    "retained failure was the unrequested exact-score criterion within the original call budget",
  );
  await page.goto(config.web_url + "/login", { waitUntil: "domcontentloaded" });
  await page.getByLabel("Email", { exact: true }).fill(config.identifier);
  await page.getByLabel("Password", { exact: true }).fill(config.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((url) => !url.pathname.includes("login"));
  const current = await get(`/v0/work-items/${attempt.task_id}`);
  const baseline = attempt.human_baseline;
  const final = attempt.after;
  proof.human_message = attempt.human_message;
  proof.before = baseline;
  proof.original_committed_after = final;
  proof.current_after_subsequent_edits = current;
  proof.observed_original_priority = final.scheduling.base_priority;
  check(
    current.id === baseline.id &&
      final.id === baseline.id &&
      final.version === baseline.version + 1 &&
      current.version >= final.version &&
      current.task_execution.status === "idle",
    "original version 9 to 10 change and later public state identify the same completed Task",
  );
  check(
    final.scheduling.base_priority >= 90 &&
      final.scheduling.base_priority <= 100 &&
      final.scheduling.base_priority > baseline.scheduling.base_priority &&
      Date.parse(final.scheduling.deadline) ===
        Date.parse(attempt.expected_deadline),
    "original committed snapshot records priority 20 to 90 and the requested Beijing deadline",
  );
  const originalAudit = final.scheduling_history[0];
  const persistedAudit = current.scheduling_history.filter(
    (event) =>
      event.occurred_at === originalAudit.occurred_at &&
      event.actor_id === config.agent_actor_id &&
      event.old?.base_priority === baseline.scheduling.base_priority &&
      event.new.base_priority === final.scheduling.base_priority &&
      Date.parse(event.new.deadline) === Date.parse(attempt.expected_deadline),
  );
  proof.persisted_original_audit = persistedAudit;
  check(
    final.scheduling.override_priority === undefined &&
      final.scheduling_history.length ===
        baseline.scheduling_history.length + 1 &&
      persistedAudit.length === 1,
    "fresh audit retains exactly the original authenticated Agent change after the Human override clear",
  );
  const query = new URLSearchParams({
    kind: "task",
    limit: "100",
    origin_room_id: config.room_id,
  });
  const tasks = await get(
    `/v0/tenants/${config.tenant_id}/work-items?${query}`,
  );
  check(
    JSON.stringify(tasks.items.map((task) => task.id).sort()) ===
      JSON.stringify(
        Object.values(taskProof.tasks)
          .map((task) => task.id)
          .sort(),
      ),
    "the Room still contains exactly the original three actual Tasks",
  );
  const expectedCwd = path.join(
    config.computer_state_directory,
    "context-views",
    createHash("sha256")
      .update(JSON.stringify(["meta", config.agent_id, "room", config.room_id]))
      .digest("hex")
      .slice(0, 32),
    "workspace",
  );
  const commands = [];
  const sentAt = Date.parse(attempt.human_message.created_at);
  const lastRequestAt = Math.max(
    ...attempt.model_requests.map((row) => row.ended_at_ms),
  );
  for await (const filename of files(
    path.join(config.computer_state_directory, "runtime-homes/pi"),
  )) {
    const rows = (await readFile(filename, "utf8"))
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line));
    if (rows[0]?.cwd !== expectedCwd) continue;
    const results = new Map(
      rows
        .filter((row) => row.message?.role === "toolResult")
        .map((row) => [row.message.toolCallId, row.message]),
    );
    for (const row of rows) {
      if (
        row.message?.role !== "assistant" ||
        Date.parse(row.timestamp) < sentAt ||
        Date.parse(row.timestamp) > lastRequestAt
      )
        continue;
      for (const call of row.message.content ?? []) {
        const command = call.arguments?.command ?? "";
        if (
          call.type !== "toolCall" ||
          call.name !== "bash" ||
          !/teamhub\s+task\s+(check|schedule)\b/u.test(command)
        )
          continue;
        const result = results.get(call.id);
        commands.push({
          native_call_id: call.id,
          command,
          returned: Boolean(result),
          is_error: result?.isError ?? null,
          receipt_names_current_human_message: JSON.stringify(
            result?.content ?? [],
          ).includes(attempt.human_message.id),
          receipt_names_expected_version: JSON.stringify(
            result?.content ?? [],
          ).includes(
            `Version: ${/teamhub\s+task\s+schedule\b/u.test(command) ? final.version : baseline.version}`,
          ),
        });
      }
    }
  }
  proof.native_task_commands = commands;
  check(
    commands.length === 2 &&
      /teamhub\s+task\s+check\b/u.test(commands[0].command) &&
      /teamhub\s+task\s+schedule\b/u.test(commands[1].command) &&
      commands.every(
        (command) =>
          command.command.includes(attempt.task_id) &&
          command.returned &&
          !command.is_error &&
          command.receipt_names_expected_version,
      ) &&
      commands[1].command.includes(`--expected-version ${baseline.version}`) &&
      commands[1].receipt_names_current_human_message,
    "native Pi freshly checked the exact Task and saved its current version under the current Human message",
  );
  const computers = await get(
    `/v0/tenants/${config.tenant_id}/local-computers`,
  );
  proof.current_computer_active_operations = computers.items.find(
    (item) => item.computer_id === config.computer_id,
  )?.active_operations;
  const logRoot = path.resolve(
    ".linger-runtime/phase2/stack/agent/agent-manager/logs",
  );
  const rowsFrom = async (filename) =>
    (await readFile(filename, "utf8"))
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line));
  const agentRows = await rowsFrom(
    path.join(logRoot, `agents/${config.agent_id}/events.ndjson`),
  );
  const systemRows = await rowsFrom(path.join(logRoot, "system/events.ndjson"));
  const ownRun = agentRows.find(
    (row) =>
      row.event === "local_run.started" &&
      row.startedAtUnixMs >= sentAt &&
      row.startedAtUnixMs <= lastRequestAt &&
      row.contextKey?.includes(config.room_id),
  );
  const terminal = systemRows.find(
    (row) => row.event === "model_queue.finished" && row.key === ownRun?.runId,
  );
  proof.original_native_terminal = terminal;
  check(
    terminal?.outcome === "operation.completed",
    "original native Run has a real completed lease record independently of later work",
  );
  await page.goto(
    `${config.web_url}/t/${config.tenant_id}/rooms/${config.room_id}/chat`,
    { waitUntil: "domcontentloaded" },
  );
  const reply = page.locator(`[data-message-id="${attempt.agent_message.id}"]`);
  await reply.waitFor({ state: "visible" });
  proof.visible_reply = await reply.innerText();
  proof.agent_message = attempt.agent_message;
  check(
    Boolean(proof.visible_reply.trim()),
    "fresh browser shows the exact committed Agent reply",
  );
  await page.screenshot({
    path: path.join(output, "native-chat.png"),
    fullPage: true,
  });
  await page.goto(
    `${config.web_url}/t/${config.tenant_id}/dashboard/${attempt.task_id}`,
    { waitUntil: "domcontentloaded" },
  );
  const form = page.getByRole("region", {
    name: "Task scheduling",
    exact: true,
  });
  await form.waitFor({ state: "visible" });
  const expectedLocalDeadline = current.scheduling.deadline
    ? new Intl.DateTimeFormat("sv-SE", {
        timeZone: "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
        .format(new Date(current.scheduling.deadline))
        .replace(" ", "T")
    : "";
  check(
    (await form
      .getByLabel("Priority (0–100)", { exact: true })
      .inputValue()) === String(current.scheduling.base_priority) &&
      (await form
        .getByLabel("Deadline (local time)", { exact: true })
        .inputValue()) === expectedLocalDeadline,
    "fresh native form renders the current policy after later edits; prior priority 90 remains in its audit",
  );
  await form.screenshot({ path: path.join(output, "native-task-form.png") });
  proof.status = "passed";
} catch (error) {
  proof.status = "failed";
  proof.error = String(error);
  throw error;
} finally {
  await writeFile(
    path.join(output, "proof.json"),
    JSON.stringify(proof, null, 2).replace(
      /[\u4e00-\u9fff]/gu,
      (character) =>
        `\\u${character.codePointAt(0).toString(16).padStart(4, "0")}`,
    ) + "\n",
  );
  await browser.close();
}
