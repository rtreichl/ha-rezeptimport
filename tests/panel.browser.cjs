const assert = require("node:assert/strict");
const {resolve} = require("node:path");
const {chromium} = require("playwright");

async function run() {
  const browser = await chromium.launch({executablePath: process.env.REZEPTIMPORT_BROWSER || undefined});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.setContent("<main></main>");
    await page.addScriptTag({path: resolve("custom_components/rezeptimport/panel.js")});
    await page.evaluate(async () => {
      const panel = document.createElement("rezeptimport-panel");
      window.saves = [];
      window.replies = [];
      panel.coverEditor = async () => {};
      panel.refreshDrafts = async () => {};
      panel.request = async (_path, options) => {
        if (options?.method !== "PUT") return {json: async () => null};
        const draft = JSON.parse(options.body);
        window.saves.push(draft);
        const index = window.saves.length;
        return {json: () => new Promise(resolve => {
          window.replies.push(() => resolve({
            gespeicherte_version: String(index),
            entwurf: {zutaten: draft.zutaten.map(row => ({...row, name: row.name === "Ei" ? "Eier" : row.name}))},
          }));
        })};
      };
      document.querySelector("main").append(panel);
      await panel.showDraft("test", {
        bilder: [], nutrients: {}, gespeicherte_version: "0",
        entwurf: {titel: "Test", zeiten: [], schritte: ["Rühren"], utensilien: [], pruefhinweise: [],
          zutaten: [{name: "Salz"}, {name: "Mehl"}]},
      });
    });

    const names = page.getByLabel("Zutat", {exact: true});
    const first = names.first();
    await first.fill("Ei");
    await page.waitForFunction(() => window.saves.length === 1);
    assert.equal(await first.evaluate(el => el.getRootNode().activeElement === el), true);
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Automatisch gespeichert.").waitFor();
    assert.equal(await first.inputValue(), "Ei");
    assert.equal(await first.evaluate(el => el.getRootNode().activeElement === el), true);

    await first.press("End");
    await first.pressSequentially("sbergsalat");
    await page.waitForFunction(() => window.saves.length === 2);
    await page.getByRole("button", {name: "Zutat entfernen"}).nth(1).click();
    await page.getByRole("button", {name: "Zutat hinzufügen"}).click();
    await names.nth(1).fill("Pfeffer");
    await page.evaluate(() => window.replies.shift()());
    await page.waitForFunction(() => window.saves.length === 3);
    assert.deepEqual(await page.evaluate(() => window.saves.at(-1).zutaten.map(row => row.name)),
      ["Eisbergsalat", "Pfeffer"]);
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Automatisch gespeichert.").waitFor();
    assert.equal(await names.nth(1).inputValue(), "Pfeffer");
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
