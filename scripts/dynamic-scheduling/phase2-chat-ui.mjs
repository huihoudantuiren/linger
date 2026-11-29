/** Genuine browser login, Computer readiness, native tool, and committed reply. */
import { chromium } from "@playwright/test";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { createHash } from "node:crypto";

const repo = process.cwd();
const deliveryCorrection = process.argv.includes("--delivery-correction");
const proofName = deliveryCorrection
  ? "computer-chat-corrected"
  : "computer-chat";
const privateRoot = path.join(repo, ".linger-runtime/phase2/stack");
// Chromium profiles and artifacts must stay on this checkout's data volume.
process.env.TMPDIR = path.join(repo, ".linger-runtime/phase2/computer/tmp");
await mkdir(process.env.TMPDIR, { recursive: true });
const config = JSON.parse(
  await readFile(path.join(privateRoot, "account.json"), "utf8"),
);
const output = path.join(repo, "docs/dynamic-scheduling/results/phase2");
await mkdir(output, { recursive: true });
const proof = {
  kind: "real_browser_native_pi_chat",
  delivery_correction: deliveryCorrection,
  checks: [],
  status: "running",
};
function check(condition, name) {
  proof.checks.push({ name, passed: Boolean(condition) });
  if (!condition) throw new Error(name);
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
try {
  await page.goto(config.web_url + "/login", { waitUntil: "domcontentloaded" });
  await page.getByLabel("Email", { exact: true }).fill(config.identifier);
  await page.getByLabel("Password", { exact: true }).fill(config.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((url) => !url.pathname.includes("login"));
  const anotherMe = await (
    await page.request.get(
      `${config.web_url}/v0/tenants/${config.tenant_id}/another-me`,
    )
  ).json();
  check(
    Boolean(anotherMe.agent_actor_id && anotherMe.room_id),
    "real Computer readiness created Another Me and its Chat",
  );
  const agents = await (
    await page.request.get(
      `${config.web_url}/v0/tenants/${config.tenant_id}/agents`,
    )
  ).json();
  const agent = agents.items.find(
    (item) => item.actor.id === anotherMe.agent_actor_id,
  );
  check(Boolean(agent), "Another Me is a registered native Agent");
  const runtime = {
    ...config,
    agent_actor_id: anotherMe.agent_actor_id,
    agent_id: agent.agent_management_id,
    room_id: anotherMe.room_id,
    computer_id: agent.runtime.placement.computer_id,
    workspace_grant_id: agent.runtime.placement.workspace_grant_id,
    model: agent.runtime.model,
  };
  const computer = JSON.parse(
    await readFile(
      path.join(
        repo,
        ".linger-runtime/phase2/computer/installation/config.json",
      ),
      "utf8",
    ),
  );
  runtime.computer_state_directory = computer.state_directory;
  runtime.workspace_root = computer.workspace_grants.find(
    (grant) => grant.grant_id === runtime.workspace_grant_id,
  ).root_path;
  const key = (id) =>
    createHash("sha256").update(id).digest("hex").slice(0, 48);
  runtime.task_playground_root = path.join(
    computer.state_directory,
    "task-workspaces",
    "tenants",
    key(config.tenant_id),
    "agents",
    key(runtime.agent_id),
    "rooms",
    key(runtime.room_id),
    "tasks",
  );
  await writeFile(
    path.join(privateRoot, "runtime-config.json"),
    JSON.stringify(runtime, null, 2),
    { mode: 0o600 },
  );
  const target = `${config.web_url}/t/${config.tenant_id}/rooms/${runtime.room_id}/chat`;
  await page.goto(target, { waitUntil: "domcontentloaded" });
  const composer = page.getByRole("textbox", {
    name: "Message Room",
    exact: true,
  });
  await composer.waitFor({ state: "visible" });
  check(
    !(await page
      .getByRole("dialog")
      .filter({ hasText: "Connect your computer" })
      .isVisible()),
    "Computer gate cleared through genuine enrollment",
  );
  const prompt = deliveryCorrection
    ? 'Your shell check already passed. Use the bash tool exactly once to run: teamhub message send --content "LINGER_PHASE2_READY" . Do not use computer.ui_exec; returning an object there cannot send a chat message. After this shell command succeeds, finish.'
    : "Please run the shell command printf 'LINGER_PHASE2_READY\\n' in your workspace, then send its exact output back in this chat. This is a one-step local connectivity check; do not delegate it.";
  const posted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname ===
        `/v0/rooms/${runtime.room_id}/messages`,
  );
  await composer.fill(prompt);
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  const response = await posted;
  check(
    response.status() === 201,
    "native Chat composer committed the Human request",
  );
  proof.request = {
    path: new URL(response.url()).pathname,
    body: response.request().postDataJSON(),
    status: response.status(),
  };
  proof.human_message = await response.json();
  const start = Date.now();
  let answer;
  while (Date.now() - start < 240_000) {
    const messages = await (
      await page.request.get(
        `${config.web_url}/v0/rooms/${runtime.room_id}/messages?limit=100`,
      )
    ).json();
    answer = messages.items.find(
      (message) =>
        message.author.id === runtime.agent_actor_id &&
        message.raw_message.includes("LINGER_PHASE2_READY"),
    );
    if (answer) break;
    await page.waitForTimeout(1000);
  }
  check(Boolean(answer), "native Agent committed the requested model reply");
  proof.agent_message = answer;
  proof.elapsed_ms = Date.now() - start;
  await page.reload({ waitUntil: "domcontentloaded" });
  await page
    .getByText("LINGER_PHASE2_READY", { exact: true })
    .last()
    .waitFor({ state: "visible" });
  check(true, "fresh browser read displays the committed Agent result");
  await page.screenshot({
    path: path.join(output, `${proofName}.png`),
    fullPage: true,
  });
  proof.status = "passed";
} catch (error) {
  proof.status = "failed";
  proof.error = String(error);
  await writeFile(
    path.join(privateRoot, "chat-failure.txt"),
    await page
      .locator("body")
      .innerText()
      .catch(() => "Browser unavailable"),
    { mode: 0o600 },
  );
  await page
    .screenshot({
      path: path.join(output, `${proofName}-failure.png`),
      fullPage: true,
    })
    .catch(() => {});
  throw error;
} finally {
  await writeFile(
    path.join(output, `${proofName}.json`),
    JSON.stringify(proof, null, 2) + "\n",
  );
  await browser.close();
}
