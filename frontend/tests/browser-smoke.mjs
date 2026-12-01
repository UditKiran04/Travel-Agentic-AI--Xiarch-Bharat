import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const baseURL = process.env.FRONTEND_URL ?? "http://127.0.0.1:5173";
const output = process.env.BROWSER_ARTIFACT_DIR ?? "/tmp/roam-browser";
const browser = await chromium.launch({
  headless: true,
  ...(process.env.CHROMIUM_PATH
    ? { executablePath: process.env.CHROMIUM_PATH }
    : {}),
  args: ["--no-sandbox"],
});
const context = await browser.newContext({
  viewport: { width: 1440, height: 1050 },
});
const page = await context.newPage();
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
page.on("console", (message) => {
  if (message.type() === "error") errors.push(message.text());
});

// Keep offline QA independent of third-party asset delivery. API traffic stays real.
await context.route("https://fonts.googleapis.com/**", (route) =>
  route.fulfill({ contentType: "text/css", body: "" }),
);
await context.route("https://*.tile.openstreetmap.org/**", (route) =>
  route.fulfill({
    contentType: "image/png",
    body: Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=",
      "base64",
    ),
  }),
);

async function revise(action) {
  const responsePromise = page.waitForResponse(
    (response) =>
      /\/api\/trips\/[^/]+\/revise$/.test(response.url()) &&
      response.request().method() === "POST",
  );
  await action();
  const response = await responsePromise;
  assert.equal(response.ok(), true, await response.text());
  await response.finished();
  await page.locator(".plan-button:enabled").waitFor();
  assert.equal(
    await page.locator(".error-banner").count(),
    0,
    "A revision reported an error",
  );
}

try {
  await mkdir(output, { recursive: true });
  await page.goto(baseURL);
  await page
    .getByRole("button", { name: "Plan my trip", exact: true })
    .waitFor();
  await page.locator("#destination").fill("Jaipur");
  await page.getByRole("button", { name: "Plan my trip", exact: true }).click();
  await page
    .getByRole("heading", { name: "A little time in Jaipur." })
    .waitFor({ timeout: 30000 });
  await page.locator(".plan-button:enabled").waitFor();
  assert.ok(
    (await page.locator(".timeline-item").count()) > 0,
    "Itinerary is empty",
  );
  assert.ok(
    (await page.locator(".roam-map-marker").count()) > 0,
    "Map markers are missing",
  );
  await page.locator(".leaflet-marker-icon").first().click();
  await page.locator(".selected-map-place").waitFor();
  assert.ok(
    (await page.locator(".selected-map-place").textContent()).trim().length > 0,
  );
  const days = page.locator(".day-tabs button");
  assert.ok((await days.count()) >= 2, "Day filter is missing");
  await days.nth(1).click();
  assert.equal(await days.nth(1).getAttribute("aria-pressed"), "true");
  await days.first().click();

  await page
    .getByRole("button", { name: "Discover more", exact: true })
    .click();
  const scheduledCard = page
    .locator(".place-card")
    .filter({
      has: page.getByRole("button", { name: "Remove from trip", exact: true }),
    })
    .first();
  const placeName = await scheduledCard.locator("h4").textContent();
  await revise(() =>
    scheduledCard
      .getByRole("button", { name: "Remove from trip", exact: true })
      .click(),
  );
  const restoredCard = page
    .locator(".place-card")
    .filter({
      has: page.getByRole("heading", { name: placeName, exact: true }),
    });
  await restoredCard
    .getByRole("button", { name: "Add to trip", exact: true })
    .waitFor();
  await revise(() =>
    restoredCard
      .getByRole("button", { name: "Add to trip", exact: true })
      .click(),
  );
  await restoredCard
    .getByRole("button", { name: "Remove from trip", exact: true })
    .waitFor();

  await page.getByRole("button", { name: /Places to stay/ }).click();
  const hotels = page.locator(".hotel-card");
  assert.ok(
    (await hotels.count()) >= 2,
    "Need multiple hotel offers to compare",
  );
  const prices = await hotels.locator(".hotel-price strong").allTextContents();
  const largest = prices.reduce(
    (best, price, index) =>
      Number(price.replace(/[^\d.]/g, "")) >
      Number(prices[best].replace(/[^\d.]/g, ""))
        ? index
        : best,
    0,
  );
  const expensiveHotel = hotels.nth(largest);
  if (
    !(await expensiveHotel.getAttribute("class")).includes("selected-hotel")
  ) {
    await revise(() =>
      expensiveHotel
        .getByRole("button", { name: "Use this stay", exact: true })
        .click(),
    );
  }
  const before = Number(
    (await page.locator(".budget-main > strong").textContent()).replace(
      /[^\d.]/g,
      "",
    ),
  );
  await page.locator("#revision").fill("Choose a cheaper hotel");
  await revise(() =>
    page
      .getByRole("button", { name: "Send trip revision", exact: true })
      .click(),
  );
  const after = Number(
    (await page.locator(".budget-main > strong").textContent()).replace(
      /[^\d.]/g,
      "",
    ),
  );
  assert.ok(
    after <= before,
    "Cheaper-hotel revision increased the estimated total",
  );

  const chosenHotel = page.locator(".selected-hotel");
  await chosenHotel
    .getByRole("button", { name: "Ask agent to book", exact: true })
    .click();
  await page.getByRole("dialog").waitFor();
  assert.match(
    await page.getByRole("dialog").textContent(),
    /No real reservation or payment/,
  );
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByRole("dialog").waitFor({ state: "detached" });
  assert.equal(
    await page.locator(".confirmation-banner").count(),
    0,
    "Rejected quote produced confirmation",
  );
  await chosenHotel
    .getByRole("button", { name: "Ask agent to book", exact: true })
    .click();
  await page.getByRole("dialog").waitFor();
  await page
    .getByRole("button", { name: "Approve simulated booking", exact: true })
    .click();
  await page.locator(".confirmation-banner").waitFor();
  assert.match(
    await page.locator(".confirmation-banner").textContent(),
    /No hotel was booked|No real reservation|Simulated reservation/i,
  );
  await page
    .getByRole("button", { name: "Your itinerary", exact: true })
    .click();
  await page.screenshot({ path: `${output}/desktop.png`, fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${output}/mobile.png`, fullPage: true });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    ),
    true,
    "Mobile layout overflows horizontally",
  );
  await page.getByRole("button", { name: "Day 2", exact: false }).click();
  assert.equal(
    await page.locator(".day-tabs button").nth(1).getAttribute("aria-pressed"),
    "true",
  );
  assert.deepEqual(errors, [], "Browser reported errors");
  console.log(
    JSON.stringify({
      result: "passed",
      checks: [
        "create plan",
        "map selection",
        "day filters",
        "remove/add attraction",
        "hotel choice",
        "cheaper revision",
        "booking rejection",
        "booking approval",
        "responsive layout",
        "browser errors",
      ],
      screenshots: output,
    }),
  );
} finally {
  await browser.close();
}
