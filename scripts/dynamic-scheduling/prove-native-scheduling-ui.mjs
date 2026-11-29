/** Browser Human instruction -> native Pi -> TeamHub task schedule -> fresh read.
 * This proof changes an existing completed scheduling fixture; it does not
 * claim to execute a literature review, report, or a new scheduling trial.
 */
import { chromium } from "@playwright/test";
import { createHash, randomUUID } from "node:crypto";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const [configFile, taskId, outputDirectory] = process.argv.slice(2);
if (!configFile || !taskId || !outputDirectory)
  throw new Error(
    "Usage: node prove-native-scheduling-ui.mjs PRIVATE_CONFIG EXISTING_TASK_ID OUTPUT",
  );
const config = JSON.parse(await readFile(configFile, "utf8"));
const repo = process.cwd();
const output = path.resolve(outputDirectory);
process.env.TMPDIR = path.join(repo, ".linger-runtime/phase2/computer/tmp");
await mkdir(process.env.TMPDIR, { recursive: true });
await mkdir(output, { recursive: true });
const proof = {
  kind: "real_browser_native_chinese_task_scheduling",
  status: "running",
  checks: [],
  task_id: taskId,
  room_id: config.room_id,
  request_budget: 8,
  timeout_seconds: 240,
};
const check = (condition, name) => {
  proof.checks.push({ name, passed: Boolean(condition) });
  if (!condition) throw new Error(name);
};
const jsonLines = async (file) => {
  const source = await readFile(file, "utf8");
  const lines = source.split("\n");
  // Ignore only an incomplete final write while the native logger is active.
  if (!source.endsWith("\n")) lines.pop();
  return lines.filter(Boolean).map((line) => JSON.parse(line));
};
const systemLog = path.join(
  repo,
  ".linger-runtime/phase2/stack/agent/agent-manager/logs/system/events.ndjson",
);
const agentLog = path.join(
  repo,
  `.linger-runtime/phase2/stack/agent/agent-manager/logs/agents/${config.agent_id}/events.ndjson`,
);
const requestLog = path.join(
  repo,
  ".linger-runtime/phase2/requests-8031.jsonl",
);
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
page.setDefaultTimeout(60_000);
let sentAt;
async function get(apiPath) {
  const response = await page.request.get(config.web_url + apiPath);
  if (!response.ok())
    throw new Error(`Read failed (${response.status()}): ${apiPath}`);
  return response.json();
}
async function taskIds() {
  const query = new URLSearchParams({
    kind: "task",
    limit: "100",
    origin_room_id: config.room_id,
  });
  return (
    await get(`/v0/tenants/${config.tenant_id}/work-items?${query}`)
  ).items
    .map((item) => item.id)
    .sort();
}
async function activeOwnRuns() {
  const [agent, system] = await Promise.all([
    jsonLines(agentLog),
    jsonLines(systemLog),
  ]);
  const finished = new Set(
    system
      .filter((event) => event.event === "model_queue.finished")
      .map((event) => event.key),
  );
  return agent
    .filter(
      (event) =>
        event.event === "local_run.started" &&
        event.startedAtUnixMs >= sentAt &&
        event.contextKey?.includes(config.room_id) &&
        !finished.has(event.runId),
    )
    .map((event) => event.runId);
}
async function* files(directory) {
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const filename = path.join(directory, entry.name);
    if (entry.isDirectory()) yield* files(filename);
    else if (entry.isFile() && filename.endsWith(".jsonl")) yield filename;
  }
}
async function nativeCommands() {
  const contextKey = JSON.stringify([
    "meta",
    config.agent_id,
    "room",
    config.room_id,
  ]);
  const expectedCwd = path.join(
    config.computer_state_directory,
    "context-views",
    createHash("sha256").update(contextKey).digest("hex").slice(0, 32),
    "workspace",
  );
  const commands = [];
  for await (const filename of files(
    path.join(config.computer_state_directory, "runtime-homes/pi"),
  )) {
    const rows = await jsonLines(filename);
    if (rows[0]?.cwd !== expectedCwd) continue;
    const results = new Map(
      rows
        .filter((row) => row.message?.role === "toolResult")
        .map((row) => [row.message.toolCallId, row.message]),
    );
    for (const row of rows) {
      if (
        Date.parse(row.timestamp) < sentAt ||
        row.message?.role !== "assistant"
      )
        continue;
      for (const content of row.message.content ?? []) {
        if (content.type !== "toolCall" || content.name !== "bash") continue;
        const command = content.arguments?.command ?? "";
        if (!/teamhub\s+task\s+(check|schedule)\b/u.test(command)) continue;
        const result = results.get(content.id);
        commands.push({
          native_call_id: content.id,
          command_sha256: createHash("sha256").update(command).digest("hex"),
          task_check: /teamhub\s+task\s+check\b/u.test(command),
          task_schedule: /teamhub\s+task\s+schedule\b/u.test(command),
          names_exact_task: command.includes(taskId),
          returned: Boolean(result),
          is_error: result?.isError ?? null,
        });
      }
    }
  }
  return commands;
}
try {
  await page.goto(config.web_url + "/login", { waitUntil: "domcontentloaded" });
  await page.getByLabel("Email", { exact: true }).fill(config.identifier);
  await page.getByLabel("Password", { exact: true }).fill(config.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((url) => !url.pathname.includes("login"));
  check(true, "native browser login");
  const before = await get(`/v0/work-items/${taskId}`);
  check(
    before.kind === "task" && before.task_execution.status === "idle",
    "existing Task completed before demonstration",
  );
  const computers = await get(
    `/v0/tenants/${config.tenant_id}/local-computers`,
  );
  check(
    computers.items.find(
      (computer) => computer.computer_id === config.computer_id,
    )?.active_operations === 0,
    "owned Computer is idle before this bounded model turn",
  );
  proof.before = before;
  const originalTaskIds = await taskIds();
  check(
    before.scheduling?.override_priority !== undefined &&
      (!before.scheduling.override_expires_at ||
        Date.parse(before.scheduling.override_expires_at) > Date.now()),
    "previous explicit Human override is active and must be cleared by the Human",
  );
  const taskUrl = `${config.web_url}/t/${config.tenant_id}/dashboard/${taskId}`;
  await page.goto(taskUrl, { waitUntil: "domcontentloaded" });
  const form = page.getByRole("region", {
    name: "Task scheduling",
    exact: true,
  });
  await form.waitFor({ state: "visible" });
  await form.getByLabel("Priority (0–100)", { exact: true }).fill("20");
  await form
    .getByLabel("Keep this priority until I change it", { exact: true })
    .uncheck();
  await form.getByLabel("Deadline (local time)", { exact: true }).fill("");
  await form
    .getByLabel("Reason for this change", { exact: true })
    .fill(
      "Human clears the previous experiment override before the native Chinese scheduling demonstration",
    );
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      new URL(response.url()).pathname === `/v0/work-items/${taskId}`,
  );
  await form
    .getByRole("button", { name: "Save scheduling", exact: true })
    .click();
  check(
    (await saved).ok(),
    "Human explicitly cleared the override through the native form",
  );
  const baseline = await get(`/v0/work-items/${taskId}`);
  check(
    baseline.scheduling.base_priority === 20 &&
      baseline.scheduling.override_priority === undefined &&
      baseline.scheduling.override_expires_at === undefined,
    "public fresh read confirms no active override remains",
  );
  check(
    baseline.version > before.version &&
      baseline.scheduling_history.length ===
        before.scheduling_history.length + 1,
    "Human baseline change advances the same Task and adds one audit event",
  );
  proof.human_baseline = baseline;
  const date = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  const [year, month, day] = date.split("-").map(Number);
  const deadline = new Date(
    Date.UTC(year, month - 1, day + 1, 8),
  ).toISOString();
  const prompt = `\u6211\u521a\u521a\u901a\u8fc7\u4efb\u52a1\u8868\u5355\u628a\u8fd9\u4e2a\u4efb\u52a1\u7684\u4f18\u5148\u7ea7\u6539\u56de20\uff0c\u5e76\u6e05\u9664\u4e86\u622a\u6b62\u65f6\u95f4\u548c\u4eba\u5de5\u8986\u76d6\u3002\u8bf7\u91cd\u65b0\u8bfb\u53d6\u5f53\u524d\u72b6\u6001\uff0c\u4e0d\u8981\u6cbf\u7528\u4e0a\u4e00\u6b21\u7684\u4fee\u6539\u7ed3\u679c\u3002\u4e3a\u4e86\u6f14\u793a\u8c03\u5ea6\u8bbe\u7f6e，\u8bf7\u628a\u73b0\u6709\u4efb\u52a1「${before.title}」\u7684\u4f18\u5148\u7ea7\u63d0\u9ad8\u5230\u7d27\u6025，\u622a\u6b62\u65f6\u95f4\u6539\u5230\u660e\u5929\u5317\u4eac\u65f6\u95f416:00。\u8bf7\u5148\u67e5\u770b\u5df2\u6709\u4efb\u52a1\u518d\u4fdd\u5b58\u8c03\u6574，\u5e76\u5728\u804a\u5929\u5ba4\u544a\u8bc9\u6211\u7ed3\u679c。\u53ea\u4fee\u6539\u8fd9\u4e2a\u5df2\u6709\u4efb\u52a1，\u4e0d\u8981\u521b\u5efa\u65b0\u4efb\u52a1，\u4e5f\u4e0d\u8981\u91cd\u65b0\u6267\u884c\u5df2\u7ecf\u5b8c\u6210\u7684\u5de5\u4f5c。`;
  proof.expected_deadline = deadline;
  await page.goto(
    `${config.web_url}/t/${config.tenant_id}/rooms/${config.room_id}/chat`,
    { waitUntil: "domcontentloaded" },
  );
  const composer = page.getByRole("textbox", {
    name: "Message Room",
    exact: true,
  });
  await composer.fill("@Ling");
  await page.getByRole("option", { name: /Linger/u }).click();
  await composer.focus();
  await composer.press("End");
  await page.keyboard.insertText(prompt);
  const posted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname ===
        `/v0/rooms/${config.room_id}/messages`,
  );
  sentAt = Date.now();
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  const committed = await posted;
  check(
    committed.status() === 201,
    "Chinese Human request committed through the native browser composer",
  );
  proof.human_message = await committed.json();
  check(
    proof.human_message.segments.some(
      (segment) =>
        segment.type === "reference" &&
        segment.target === config.agent_actor_id,
    ),
    "native mention picker addresses the registered Agent",
  );
  let final, reply;
  while (Date.now() - sentAt < proof.timeout_seconds * 1000) {
    const calls = (await jsonLines(requestLog)).filter(
      (event) => event.event === "started" && event.received_at_ms >= sentAt,
    );
    proof.observed_request_count = calls.length;
    if (calls.length > proof.request_budget)
      throw new Error("Bounded native Chat request budget exceeded");
    final = await get(`/v0/work-items/${taskId}`);
    const messages = await get(
      `/v0/rooms/${config.room_id}/messages?limit=100`,
    );
    const policyChangedAt =
      Date.parse(final.scheduling_history?.[0]?.occurred_at ?? "") || sentAt;
    reply = messages.items
      .filter(
        (message) =>
          message.author.id === config.agent_actor_id &&
          Date.parse(message.created_at) >= Math.max(sentAt, policyChangedAt),
      )
      .sort(
        (left, right) =>
          Date.parse(left.created_at) - Date.parse(right.created_at),
      )
      .at(-1);
    if (reply && !(await activeOwnRuns()).length) break;
    await page.waitForTimeout(1000);
  }
  proof.after = final;
  proof.observed_priority = final.scheduling.base_priority;
  proof.agent_message = reply;
  proof.model_requests = (await jsonLines(requestLog)).filter(
    (event) => event.event === "finished" && event.received_at_ms >= sentAt,
  );
  check(
    final.id === taskId &&
      final.version > baseline.version &&
      final.task_execution.status === "idle",
    "native Agent updated the same existing completed Task",
  );
  check(
    final.scheduling.base_priority >= 90 &&
      final.scheduling.base_priority <= 100 &&
      final.scheduling.base_priority > baseline.scheduling.base_priority &&
      Date.parse(final.scheduling.deadline) === Date.parse(deadline),
    "native model interpreted Chinese urgent priority and Beijing deadline",
  );
  check(
    final.scheduling.override_priority === undefined &&
      final.scheduling_history.length ===
        baseline.scheduling_history.length + 1 &&
      final.scheduling_history[0].actor_id === config.agent_actor_id,
    "one authenticated Agent audit records the change without bypassing a Human override",
  );
  check(
    JSON.stringify(await taskIds()) === JSON.stringify(originalTaskIds),
    "no replacement or duplicate Task was created",
  );
  proof.native_commands = await nativeCommands();
  check(
    proof.native_commands.some(
      (command) => command.task_check && command.returned && !command.is_error,
    ) &&
      proof.native_commands.some(
        (command) =>
          command.task_schedule &&
          command.names_exact_task &&
          command.returned &&
          !command.is_error,
      ),
    "actual native Pi called task check and successful task schedule for the exact existing Task",
  );
  check(
    Boolean(reply) && !(await activeOwnRuns()).length,
    "Agent delivered a visible reply and the native Run ended",
  );
  await page.reload({ waitUntil: "domcontentloaded" });
  const renderedReply = page.locator(`[data-message-id="${reply.id}"]`);
  await renderedReply.waitFor({ state: "visible" });
  proof.rendered_reply_text = await renderedReply.innerText();
  check(
    Boolean(proof.rendered_reply_text.trim()),
    "fresh browser read renders the exact committed Agent message",
  );
  await page.screenshot({
    path: path.join(output, "native-chinese-chat.png"),
    fullPage: true,
  });
  await page.goto(taskUrl, { waitUntil: "domcontentloaded" });
  await form.waitFor({ state: "visible" });
  check(
    (await form
      .getByLabel("Priority (0–100)", { exact: true })
      .inputValue()) === String(final.scheduling.base_priority),
    "fresh native form reads the persisted priority",
  );
  await form.screenshot({
    path: path.join(output, "native-chinese-task-form.png"),
  });
  proof.status = "passed";
} catch (error) {
  proof.status = "failed";
  proof.error = String(error);
  if (sentAt) {
    proof.cleanup = [];
    for (const runId of await activeOwnRuns()) {
      const response = await page.request.post(
        `${config.web_url}/v0/rooms/${config.room_id}/runs/${runId}/cancel`,
        { data: { request_id: randomUUID() } },
      );
      proof.cleanup.push({
        run_id: runId,
        status: response.status(),
        receipt: await response.json(),
      });
    }
  }
  await page
    .screenshot({
      path: path.join(output, "native-chinese-failure.png"),
      fullPage: true,
    })
    .catch(() => {});
  throw error;
} finally {
  await writeFile(
    path.join(output, "native-chinese-proof.json"),
    JSON.stringify(proof, null, 2).replace(
      /[\u4e00-\u9fff]/gu,
      (character) =>
        `\\u${character.codePointAt(0).toString(16).padStart(4, "0")}`,
    ) + "\n",
  );
  await browser.close();
}
