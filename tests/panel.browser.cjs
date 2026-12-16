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
      window.keepalive = [];
      let lastSaveId;
      let version = "0";
      let lastReply;
      window.dropReply = false;
      panel.coverEditor = async () => {};
      panel.refreshDrafts = async () => {};
      panel.request = async (_path, options) => {
        if (options?.method !== "PUT") return {json: async () => null};
        const draft = JSON.parse(options.body);
        window.saves.push(draft);
        window.keepalive.push(options.keepalive);
        return {json: () => new Promise((resolve, reject) => {
          window.replies.push(() => {
            if (window.unavailable) {
              window.unavailable = false;
              reject(Object.assign(new Error("Not found"), {status: 404}));
              return;
            }
            if (draft.speicher_id !== lastSaveId) {
              if (draft.gespeicherte_version !== version) {
                reject(Object.assign(new Error("Conflict"), {status: 409}));
                return;
              }
              lastSaveId = draft.speicher_id;
              version = String(Number(version) + 1);
              lastReply = {
                gespeicherte_version: version,
                entwurf: {zutaten: draft.zutaten.map(row => ({...row, name: row.name === "Ei" ? "Eier" : row.name}))},
              };
            }
            if (window.dropReply) {
              window.dropReply = false;
              reject(new TypeError("Connection lost"));
            } else resolve(lastReply);
          });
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

    await page.getByRole("button", {name: "Zutat hinzufügen"}).click();
    const title = page.getByLabel("Titel", {exact: true});
    await title.fill("Mit leerer Zutatenzeile");
    await page.waitForFunction(() => window.saves.length === 4);
    assert.equal(await page.evaluate(() => window.saves.at(-1).zutaten.length), 2);
    await page.evaluate(() => {
      window.dropReply = true;
      window.replies.shift()();
    });
    await page.getByText("Speicherung nicht bestätigt. Neuer Versuch folgt automatisch.").waitFor();
    await page.waitForFunction(() => window.saves.length === 5);
    assert.deepEqual(await page.evaluate(() => window.saves.at(-1)), await page.evaluate(() => window.saves.at(-2)));
    await page.evaluate(() => {
      window.unavailable = true;
      window.replies.shift()();
    });
    await page.waitForFunction(() => window.saves.length === 6);
    assert.deepEqual(await page.evaluate(() => window.saves.at(-1)), await page.evaluate(() => window.saves.at(-2)));
    await title.fill("Neuere Eingabe");
    await page.evaluate(() => window.replies.shift()());
    await page.waitForFunction(() => window.saves.length === 7);
    assert.deepEqual(await page.evaluate(() => [window.saves.at(-1).titel, window.saves.at(-1).gespeicherte_version]),
      ["Neuere Eingabe", "4"]);
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Automatisch gespeichert.").waitFor();
    assert.equal(await names.count(), 3);
    await title.fill("");
    await page.getByText("Nicht gespeichert. Bitte „Titel“ prüfen.").waitFor();
    assert.equal(await page.evaluate(() => window.saves.length), 7);
    await page.getByRole("button", {name: "Entwurf speichern"}).click();
    assert.equal(await title.evaluate(el => el.getRootNode().activeElement === el), true);

    await title.fill("A");
    await page.waitForFunction(() => window.saves.length === 8);
    await title.fill("Alles gespeichert");
    await page.evaluate(() => {
      window.detachedPanel = document.querySelector("rezeptimport-panel");
      window.detachedPanel.remove();
      window.replies.shift()();
    });
    await page.waitForFunction(() => window.saves.length === 9);
    assert.deepEqual(await page.evaluate(() => [
      window.saves.at(-1).titel, window.saves.at(-1).gespeicherte_version, window.keepalive.at(-1),
    ]), ["Alles gespeichert", "6", true]);
    await page.evaluate(() => window.replies.shift()());
    await page.waitForFunction(() => !window.detachedPanel.dirty);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
