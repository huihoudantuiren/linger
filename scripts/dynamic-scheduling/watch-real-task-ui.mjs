/** Passive browser capture during an independently driven real Task trial. */
import { chromium } from "@playwright/test";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const [configFile, label, outputDirectory, seconds = "600"] =
  process.argv.slice(2);
if (!outputDirectory || !Number.isFinite(Number(seconds)))
  throw new Error(
    "Usage: node watch-real-task-ui.mjs PRIVATE_CONFIG LABEL OUTPUT [SECONDS]",
  );
const config = JSON.parse(await readFile(configFile, "utf8"));
const output = path.resolve(outputDirectory);
await mkdir(output, { recursive: true });
process.env.TMPDIR = path.resolve(".linger-runtime/phase2/computer/tmp");
const proof = {
  kind: "passive_real_browser_during_native_task_execution",
  status: "observing",
  label,
  room_id: config.room_id,
  task_or_message_writes: 0,
  model_calls: 0,
  observations: [],
  limitation:
    "The browser renders native Task execution state. A waiting or preempted model lease may still render Working; lease transitions are separately recorded native metadata, never fabricated UI states.",
};
const browser = await chromium.launch({
  headless: true,
  args: ["--no-sandbox"],
});
const context = await browser.newContext({
  viewport: { width: 1440, height: 1100 },
  locale: "en-US",
});
const loginPage = await context.newPage();
loginPage.setDefaultTimeout(20_000);
const taskPages = new Map();
const root = path.resolve(
  ".linger-runtime/phase2/stack/agent/agent-manager/logs",
);
const readRows = async (file) => {
  const source = await readFile(file, "utf8");
  const lines = source.split("\n");
  if (!source.endsWith("\n")) lines.pop();
  return lines.filter(Boolean).map((line) => JSON.parse(line));
};
try {
  await loginPage.goto(config.web_url + "/login", {
    waitUntil: "domcontentloaded",
  });
  await loginPage.getByLabel("Email", { exact: true }).fill(config.identifier);
  await loginPage.getByLabel("Password", { exact: true }).fill(config.password);
  await loginPage.getByRole("button", { name: "Sign in", exact: true }).click();
  await loginPage.waitForURL((url) => !url.pathname.includes("login"));
  const startedAt = Date.now();
  let previous = "";
  while (Date.now() - startedAt < Number(seconds) * 1000) {
    const query = new URLSearchParams({
      kind: "task",
      origin_room_id: config.room_id,
      limit: "100",
    });
    const response = await loginPage.request.get(
      `${config.web_url}/v0/tenants/${config.tenant_id}/work-items?${query}`,
    );
    if (!response.ok())
      throw new Error(`Public task read failed: ${response.status()}`);
    const tasks = (await response.json()).items.filter((task) =>
      task.title.startsWith(label),
    );
    if (!tasks.length) {
      await loginPage.waitForTimeout(1000);
      continue;
    }
    const [agentRows, systemRows] = await Promise.all([
      readRows(path.join(root, `agents/${config.agent_id}/events.ndjson`)),
      readRows(path.join(root, "system/events.ndjson")),
    ]);
    const taskIds = new Set(tasks.map((task) => task.id));
    const taskContext = (row) =>
      typeof row.contextKey === "string"
        ? JSON.parse(row.contextKey)
        : (row.contextKey ?? []);
    const taskRuns = new Map(
      agentRows
        .filter(
          (row) =>
            row.event === "local_run.started" &&
            taskContext(row).some((part) => taskIds.has(part)),
        )
        .map((row) => [
          row.runId,
          taskContext(row).find((part) => taskIds.has(part)),
        ]),
    );
    const acquired = new Map();
    const relevant = [];
    for (const row of systemRows) {
      if (!taskRuns.has(row.key)) continue;
      if (row.event === "model_queue.acquired") acquired.set(row.key, row);
      else if (row.event === "model_queue.finished") acquired.delete(row.key);
      else continue;
      relevant.push(row);
    }
    const holders = [...acquired].map(([key, row]) => ({
      task_id: taskRuns.get(key),
      run_id: key,
      priority: row.priority,
      acquired_at: row.time,
    }));
    const states = tasks.map((task) => ({
      id: task.id,
      title: task.title,
      version: task.version,
      task_execution: task.task_execution,
      scheduling: task.scheduling,
    }));
    const signature = JSON.stringify({
      states,
      holders,
      transition_count: relevant.length,
    });
    if (signature !== previous) {
      previous = signature;
      const observation = {
        observed_at: new Date().toISOString(),
        tasks: states,
        native_lease_holders: holders,
        native_transition_count: relevant.length,
        screenshots: [],
      };
      for (const task of tasks) {
        let page = taskPages.get(task.id);
        if (!page) {
          page = await context.newPage();
          page.setDefaultTimeout(20_000);
          taskPages.set(task.id, page);
        }
        await page.goto(
          `${config.web_url}/t/${config.tenant_id}/dashboard/${task.id}`,
          { waitUntil: "domcontentloaded" },
        );
        const drawer = page.getByRole("complementary", {
          name: "Work Item details",
          exact: true,
        });
        await drawer.waitFor({ state: "visible" });
        const filename = `observation-${String(proof.observations.length + 1).padStart(3, "0")}-${task.title.slice(-1)}.png`;
        await page.screenshot({
          path: path.join(output, filename),
          fullPage: true,
        });
        observation.screenshots.push({
          task_id: task.id,
          filename,
          rendered_text: await drawer.innerText(),
          captured_at: new Date().toISOString(),
        });
      }
      proof.observations.push(observation);
      await writeFile(
        path.join(output, "observations.json"),
        JSON.stringify(proof, null, 2) + "\n",
      );
    }
    if (
      tasks.length === 3 &&
      tasks.every((task) => task.task_execution.status === "idle") &&
      relevant.length &&
      acquired.size === 0
    ) {
      proof.status = "all_tasks_idle_observed";
      break;
    }
    await loginPage.waitForTimeout(1000);
  }
  if (proof.status === "observing") proof.status = "observation_window_ended";
} catch (error) {
  proof.status = "failed";
  proof.error = String(error);
  throw error;
} finally {
  await writeFile(
    path.join(output, "observations.json"),
    JSON.stringify(proof, null, 2) + "\n",
  );
  await browser.close();
}
