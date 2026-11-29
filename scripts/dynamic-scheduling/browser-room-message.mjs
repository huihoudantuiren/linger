/** Native browser composer, or a read-only capture of a persisted reply. */
import { chromium } from "@playwright/test";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const [configFile, textFile, outputDirectory, messageId] =
  process.argv.slice(2);
if (!outputDirectory)
  throw new Error(
    "Usage: node browser-room-message.mjs PRIVATE_CONFIG TEXT_FILE_OR_DASH OUTPUT [READ_ONLY_MESSAGE_ID]",
  );
const config = JSON.parse(await readFile(configFile, "utf8"));
await mkdir(outputDirectory, { recursive: true });
process.env.TMPDIR = path.resolve(".linger-runtime/phase2/computer/tmp");
const proof = {
  kind:
    textFile === "-"
      ? "native_browser_read_only"
      : "native_browser_human_message",
  status: "running",
};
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
try {
  await page.goto(config.web_url + "/login", { waitUntil: "domcontentloaded" });
  await page.getByLabel("Email", { exact: true }).fill(config.identifier);
  await page.getByLabel("Password", { exact: true }).fill(config.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((url) => !url.pathname.includes("login"));
  await page.goto(
    `${config.web_url}/t/${config.tenant_id}/rooms/${config.room_id}/chat`,
    { waitUntil: "domcontentloaded" },
  );
  if (textFile !== "-") {
    const text = await readFile(textFile, "utf8");
    const composer = page.getByRole("textbox", {
      name: "Message Room",
      exact: true,
    });
    await composer.fill("@Ling");
    await page.getByRole("option", { name: /Linger/u }).click();
    await composer.focus();
    await composer.press("End");
    await page.keyboard.insertText(text);
    const posted = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        new URL(response.url()).pathname ===
          `/v0/rooms/${config.room_id}/messages`,
    );
    proof.sent_at_ms = Date.now();
    await page
      .getByRole("button", { name: "Send message", exact: true })
      .click();
    const response = await posted;
    if (response.status() !== 201)
      throw new Error(`Native composer rejected: ${response.status()}`);
    proof.message = await response.json();
    if (
      !proof.message.segments.some(
        (segment) =>
          segment.type === "reference" &&
          segment.target === config.agent_actor_id,
      )
    )
      throw new Error(
        "Native mention picker did not address the registered Agent",
      );
  } else if (messageId) {
    const message = page.locator(`[data-message-id="${messageId}"]`);
    await message.waitFor({ state: "visible" });
    proof.message_id = messageId;
    proof.visible_text = await message.innerText();
    if (!proof.visible_text.trim())
      throw new Error("Persisted reply is empty in the browser");
  }
  await page.screenshot({
    path: path.join(outputDirectory, "room.png"),
    fullPage: true,
  });
  proof.status = "passed";
} catch (error) {
  proof.status = "failed";
  proof.error = String(error);
  throw error;
} finally {
  await writeFile(
    path.join(outputDirectory, "browser.json"),
    JSON.stringify(proof, null, 2).replace(
      /[\u4e00-\u9fff]/gu,
      (character) =>
        `\\u${character.codePointAt(0).toString(16).padStart(4, "0")}`,
    ) + "\n",
  );
  await browser.close();
}
