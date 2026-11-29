/** Real browser proof against an owned TeamHub fixture. No API mutations or model calls. */
import { readFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";
import { chromium } from "@playwright/test";

const [configFile, outputDirectory] = process.argv.slice(2);
if (!configFile || !outputDirectory)
  throw new Error(
    "Usage: node prove-task-ui.mjs PRIVATE_CONFIG OUTPUT_DIRECTORY",
  );
const config = JSON.parse(await readFile(configFile, "utf8"));
const output = path.resolve(outputDirectory);
await mkdir(output, { recursive: true });
process.env.TMPDIR = path.resolve(".linger-runtime/tmp");
await mkdir(process.env.TMPDIR, { recursive: true });
const base = config.web_url ?? "http://127.0.0.1:23000";
const target = `${base}/t/${encodeURIComponent(config.tenant_id)}/dashboard/${encodeURIComponent(config.task_id)}`;
const proof = {
  kind:
    config.proof_kind ?? "real_browser_real_teamhub_filtered_database_fixture",
  status: "running",
  fixture: config.fixture_description,
  modelInference: "not_performed",
  checks: [],
  sourceSha256: createHash("sha256")
    .update(await readFile(new URL(import.meta.url)))
    .digest("hex"),
};
function check(condition, name) {
  proof.checks.push({ name, passed: Boolean(condition) });
  if (!condition) throw new Error(`Proof check failed: ${name}`);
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
page.setDefaultTimeout(60_000);
let stage = "login";
try {
  await page.goto(`${base}/login`, { waitUntil: "domcontentloaded" });
  await page.getByLabel("Email", { exact: true }).fill(config.identifier);
  await page.getByLabel("Password", { exact: true }).fill(config.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((url) => !url.pathname.includes("login"));
  check(true, "native login form authenticated");
  stage = "open_existing_task";
  await page.goto(target, { waitUntil: "domcontentloaded" });
  const section = page.getByRole("region", {
    name: "Task scheduling",
    exact: true,
  });
  await section.waitFor({ state: "visible" });
  check(true, "existing Task drawer displays scheduling form");
  const beforeResponse = await page.request.get(
    `${base}/v0/work-items/${encodeURIComponent(config.task_id)}`,
  );
  const before = await beforeResponse.json();
  check(
    beforeResponse.ok() &&
      before.id === config.task_id &&
      before.kind === "task",
    "independent read identifies existing Task",
  );
  stage = "save_priority";
  const computerGate = page
    .getByRole("dialog")
    .filter({ hasText: "Connect your computer" });
  if (await computerGate.isVisible()) {
    proof.status = "blocked";
    proof.blocker = "computer_not_enrolled";
    proof.uiMutation = "not_performed";
    throw new Error("Native Computer connection gate blocks task controls");
  }
  await section.getByLabel("Priority (0–100)", { exact: true }).fill("90");
  await section
    .getByLabel("Keep this priority until I change it", { exact: true })
    .check();
  await section
    .getByLabel("Deadline (local time)", { exact: true })
    .fill("2026-11-29T18:00");
  await section
    .getByLabel("Reason for this change", { exact: true })
    .fill("Browser demonstration priority update");
  const acknowledged = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      new URL(response.url()).pathname ===
        `/v0/work-items/${encodeURIComponent(config.task_id)}`,
  );
  await section
    .getByRole("button", { name: "Save scheduling", exact: true })
    .click();
  check((await acknowledged).ok(), "native UI PATCH acknowledged");
  const savedResponse = await page.request.get(
    `${base}/v0/work-items/${encodeURIComponent(config.task_id)}`,
  );
  const saved = await savedResponse.json();
  check(
    savedResponse.ok() &&
      saved.id === before.id &&
      saved.version > before.version,
    "UI mutation updates same Task identity and version",
  );
  check(
    saved.scheduling?.base_priority === 90 &&
      saved.scheduling?.override_priority === 90,
    "priority and hard override persisted",
  );
  check(
    saved.scheduling?.deadline === "2026-11-29T10:00:00Z",
    "local deadline persisted with correct timezone",
  );
  check(
    saved.scheduling_history?.length ===
      (before.scheduling_history?.length ?? 0) + 1,
    "exactly one new committed audit event",
  );
  stage = "fresh_browser_read";
  const reopened = await context.newPage();
  await reopened.goto(target, { waitUntil: "domcontentloaded" });
  const reopenedSection = reopened.getByRole("region", {
    name: "Task scheduling",
    exact: true,
  });
  await reopenedSection.waitFor({ state: "visible" });
  check(
    (await reopenedSection
      .getByLabel("Priority (0–100)", { exact: true })
      .inputValue()) === "90",
    "fresh page reads persisted priority",
  );
  check(
    await reopenedSection
      .getByLabel("Keep this priority until I change it", { exact: true })
      .isChecked(),
    "fresh page reads hard override",
  );
  check(
    (
      await reopenedSection
        .getByRole("list", { name: "Scheduling history", exact: true })
        .innerText()
    ).includes("Browser demonstration priority update"),
    "fresh page displays audit reason",
  );
  await reopenedSection.scrollIntoViewIfNeeded();
  await reopened.screenshot({
    path: path.join(output, "task-scheduling-ui.png"),
    fullPage: true,
  });
  await reopenedSection.screenshot({
    path: path.join(output, "task-scheduling-form.png"),
  });
  proof.taskId = config.task_id;
  proof.observedPolicy = saved.scheduling;
  proof.auditCount = saved.scheduling_history.length;
  proof.status = "passed";
} catch (error) {
  if (proof.status !== "blocked") proof.status = "failed";
  proof.stage = stage;
  proof.errorType = error.name;
  // Do not retain login values, cookies, headers or exception arguments.
  await page
    .screenshot({
      path: path.join(
        output,
        proof.status === "blocked"
          ? "ui-computer-required.png"
          : "ui-failure.png",
      ),
      fullPage: true,
    })
    .catch(() => {});
  process.exitCode = proof.status === "blocked" ? 2 : 1;
} finally {
  await writeFile(
    path.join(output, "ui-proof.json"),
    JSON.stringify(proof, null, 2) + "\n",
  );
  await context.close();
  await browser.close();
  console.log(
    JSON.stringify({
      status: proof.status,
      stage: proof.stage,
      checks: proof.checks.length,
      output,
    }),
  );
}
