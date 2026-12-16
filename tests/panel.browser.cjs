const assert = require("node:assert/strict");
const {resolve} = require("node:path");
const {chromium} = require("playwright");

async function run() {
  const browser = await chromium.launch({executablePath: process.env.REZEPTIMPORT_BROWSER || undefined});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const url = "https://rezeptimport.test/";
    await page.route(url, route => route.fulfill({contentType: "text/html", body: "<main></main>"}));
    await page.goto(url);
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
                status: "fertig", bilder: [], nutrients: {},
                gespeicherte_version: version,
                entwurf: {...draft, pruefhinweise: [],
                  zutaten: draft.zutaten.map(row => ({...row, name: row.name === "Ei" ? "Eier" : row.name}))},
              };
              window.savedDraft = lastReply;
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
      const reopened = document.createElement("rezeptimport-panel");
      window.draftReads = 0;
      reopened.coverEditor = async () => {};
      reopened.refreshDrafts = async () => {};
      reopened.request = async (path, options) => {
        if (options?.method === "PUT") return window.detachedPanel.request(path, options);
        if (path === "/test") {
          window.draftReads++;
          return {json: async () => window.savedDraft};
        }
        return {json: async () => null};
      };
      sessionStorage.setItem("rezeptimport-auftrag", "test");
      reopened.hass = {};
      document.querySelector("main").append(reopened);
    });
    await page.getByText("Warte auf das Speichern des Entwurfs …").waitFor();
    assert.equal(await page.evaluate(() => window.draftReads), 0);
    await page.evaluate(() => {
      window.replies.shift()();
    });
    await page.waitForFunction(() => window.saves.length === 9);
    assert.deepEqual(await page.evaluate(() => [
      window.saves.at(-1).titel, window.saves.at(-1).gespeicherte_version, window.keepalive.at(-1),
    ]), ["Alles gespeichert", "6", true]);
    assert.equal(await page.evaluate(() => window.draftReads), 0);
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Entwurf fertig.").waitFor();
    assert.equal(await title.inputValue(), "Alles gespeichert");
    await title.fill("Nach Rückkehr bearbeitet");
    await page.waitForFunction(() => window.saves.length === 10);
    assert.equal(await page.evaluate(() => window.saves.at(-1).gespeicherte_version), "7");
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Automatisch gespeichert.").waitFor();

    await page.clock.install();
    await page.evaluate(() => {
      const panel = document.querySelector("rezeptimport-panel");
      const responses = ["network", 404, 503, "liest", "fertig"];
      panel.request = async path => {
        if (path !== "/photo") return {json: async () => null};
        const next = responses.shift();
        if (next === "network") throw new TypeError("Connection lost");
        if (typeof next === "number") throw Object.assign(new Error("Unavailable"), {status: next});
        return {json: async () => ({...window.savedDraft, status: next})};
      };
      panel.poll("photo");
    });
    const interrupted = page.getByText("Verbindung unterbrochen, neuer Versuch …");
    await interrupted.waitFor();
    await page.clock.runFor(2500);
    const missing = page.getByText("Fotoauftrag nicht gefunden, erneute Prüfung …");
    await missing.waitFor();
    await page.clock.runFor(2500);
    await interrupted.waitFor();
    await page.clock.runFor(2500);
    await page.getByText("Codex liest die Fotos aus …").waitFor();
    await page.clock.runFor(2500);
    await page.getByText("Entwurf fertig.").waitFor();

    await page.evaluate(() => {
      const panel = document.querySelector("rezeptimport-panel");
      panel.request = async () => { throw Object.assign(new Error("Not found"), {status: 404}); };
      sessionStorage.setItem("rezeptimport-auftrag", "gone");
      panel.poll("gone");
    });
    await missing.waitFor();
    assert.equal(await page.locator("#drafts").isEnabled(), true);
    await page.clock.fastForward(181000);
    await page.getByText("Der Fotoauftrag wurde nicht gefunden.").waitFor();
    assert.equal(await page.evaluate(() => sessionStorage.getItem("rezeptimport-auftrag")), null);

    await page.evaluate(async () => {
      const panel = document.querySelector("rezeptimport-panel");
      window.savedDraft.speicher_id = window.saves.at(-1).speicher_id;
      await panel.showDraft("test", window.savedDraft);
      sessionStorage.setItem("rezeptimport-auftrag", "test");
      panel.preparePhoto = async photo => photo;
      panel.photos = [new File(["test"], "foto.jpg", {type: "image/jpeg"})];
      panel.renderPages();
      panel.request = async (_path, options) => {
        if (options?.method === "POST") {
          await new Promise((_, reject) => { window.rejectUpload = reject; });
        }
        return {json: async () => null};
      };
      panel.submit();
    });
    await page.getByText("Fotos werden hochgeladen …").waitFor();
    assert.equal(await page.locator("#result").evaluate(element => element.inert), true);
    await page.evaluate(() => window.rejectUpload(new TypeError("Upload unterbrochen")));
    await page.getByText("Upload unterbrochen").waitFor();
    assert.equal(await page.locator("#result").evaluate(element => element.inert), false);

    await page.evaluate(() => {
      const panel = document.querySelector("rezeptimport-panel");
      panel.request = async path => {
        if (path === "/other") throw new TypeError("Offline");
        return {json: async () => null};
      };
      const picker = panel.root.querySelector("#drafts");
      picker.append(new Option("Anderer Entwurf", "other"));
      picker.parentElement.hidden = false;
    });
    await page.locator("#drafts").selectOption("other");
    await interrupted.waitFor();
    assert.deepEqual(await page.locator("#result").evaluate(element => [element.inert, element.hidden]), [true, true]);
    await page.evaluate(async () => {
      const panel = document.querySelector("rezeptimport-panel");
      clearTimeout(panel.timer);
      panel.busy = false;
      await panel.showDraft("test", window.savedDraft);
      panel.request = async () => { throw new TypeError("Offline"); };
      sessionStorage.setItem("rezeptimport-auftrag", "test");
    });
    await title.fill("Lokal gesicherter Offline-Entwurf");
    await page.evaluate(() => document.querySelector("rezeptimport-panel").remove());
    await page.waitForFunction(() => !rezeptimportSaves.has("test"));
    assert.equal(await page.evaluate(() => JSON.parse(sessionStorage.getItem("rezeptimport-ungespeichert::test")).changes.titel),
      "Lokal gesicherter Offline-Entwurf");
    page.once("dialog", dialog => dialog.accept());
    await page.evaluate(() => {
      const panel = document.createElement("rezeptimport-panel");
      panel.coverEditor = async () => {};
      panel.refreshDrafts = async () => {};
      panel.request = async (path, options) => {
        if (options?.method === "PUT") return window.detachedPanel.request(path, options);
        return {json: async () => path === "/test" ? window.savedDraft : null};
      };
      panel.hass = {};
      document.querySelector("main").append(panel);
    });
    await title.waitFor();
    assert.equal(await title.inputValue(), "Lokal gesicherter Offline-Entwurf");
    await page.clock.runFor(900);
    await page.waitForFunction(() => window.saves.length === 11);
    assert.equal(await page.evaluate(() => window.saves.at(-1).gespeicherte_version), "8");
    await page.evaluate(() => window.replies.shift()());
    await page.getByText("Automatisch gespeichert.").waitFor();
    assert.equal(await page.evaluate(() => sessionStorage.getItem("rezeptimport-ungespeichert::test")), null);
    await page.evaluate(async () => {
      const panel = document.querySelector("rezeptimport-panel");
      window.imports = [];
      panel.coverEditor = async () => {}; // Simulate a preview whose request is still running.
      panel.request = async (path, options) => {
        if (options?.method === "PUT") {
          const draft = JSON.parse(options.body);
          return {json: async () => ({entwurf: draft, gespeicherte_version: "10", version: "publish-revision"})};
        }
        if (options?.method === "POST") {
          window.imports.push(path);
          if (window.imports.length === 1) {
            await new Promise((_, reject) => {
              options.signal.addEventListener("abort", () => reject(options.signal.reason), {once: true});
            });
          }
          return {json: async () => ({titel: "Kartoffelpüree"})};
        }
        return {json: async () => null};
      };
      await panel.showDraft("kartoffelpueree", {...window.savedDraft, entwurf: {
        ...window.savedDraft.entwurf, titel: "Kartoffelpüree",
      }});
      panel.root.querySelector("#form").addEventListener("submit", event => {
        event.preventDefault();
        event.stopImmediatePropagation();
      }, {capture: true});
    });
    const publish = page.getByRole("button", {name: "Neu in Mealie anlegen"});
    await publish.click();
    await page.getByText("Rezept wird in Mealie angelegt und geprüft …").waitFor();
    assert.equal(await publish.isEnabled(), false);
    await page.clock.fastForward(90001);
    await page.getByText(/Mealie hat den Import noch nicht bestätigt/).waitFor();
    assert.equal(await publish.isEnabled(), true);
    await publish.click();
    await page.getByText("In Mealie bestätigt: Kartoffelpüree").waitFor();
    assert.deepEqual(await page.evaluate(() => window.imports), [
      "/kartoffelpueree/mealie?version=publish-revision", "/kartoffelpueree/mealie?version=publish-revision",
    ]);
    await page.evaluate(async () => {
      const panel = document.querySelector("rezeptimport-panel");
      window.deletions = [];
      panel.request = async (path, options) => {
        if (options?.method === "DELETE") {
          window.deletions.push(path);
          if (window.deletions.length === 1) throw new Error("Auftrag läuft noch.");
        }
        return {json: async () => null};
      };
      await panel.showDraft("loeschen", window.savedDraft);
      const picker = panel.root.querySelector("#drafts");
      picker.append(new Option("Entwurf zum Löschen", "loeschen"));
      picker.value = "loeschen";
      picker.parentElement.hidden = false;
      panel.renderDraftActions();
      sessionStorage.setItem("rezeptimport-auftrag", "loeschen");
      sessionStorage.setItem(panel.recoveryKey("loeschen"), "{}");
    });
    const remove = page.getByRole("button", {name: "Entwurf löschen"});
    page.once("dialog", dialog => dialog.dismiss());
    await remove.click();
    assert.deepEqual(await page.evaluate(() => window.deletions), []);
    page.once("dialog", dialog => dialog.accept());
    await remove.click();
    await page.getByText("Entwurf konnte nicht gelöscht werden. Auftrag läuft noch.").waitFor();
    assert.equal(await title.isEditable(), true);
    page.once("dialog", dialog => dialog.accept());
    await remove.click();
    await page.getByText("Entwurf gelöscht.", {exact: true}).waitFor();
    assert.equal(await title.count(), 0);
    assert.equal(await page.evaluate(() => sessionStorage.getItem("rezeptimport-ungespeichert::loeschen")), null);
    assert.deepEqual(await page.evaluate(() => window.deletions), ["/loeschen", "/loeschen"]);
    assert.deepEqual(errors, []);

    await page.evaluate(() => {
      document.addEventListener("click", event => event.stopImmediatePropagation(), true);
      const frame = document.createElement("iframe");
      frame.id = "isolated-panel";
      document.body.append(frame);
    });
    const isolated = await (await page.locator("#isolated-panel").elementHandle()).contentFrame();
    await isolated.addScriptTag({path: resolve("custom_components/rezeptimport/panel.js")});
    await isolated.evaluate(async () => {
      const panel = document.createElement("rezeptimport-panel");
      panel.coverEditor = async () => {};
      panel.refreshDrafts = async () => {};
      panel.request = async (_path, options) => {
        if (options?.method === "PUT") {
          return {json: async () => ({entwurf: JSON.parse(options.body), version: "isolated"})};
        }
        return {json: async () => ({titel: "Kartoffelpüree"})};
      };
      document.body.append(panel);
      await panel.showDraft("isolated", window.parent.savedDraft);
    });
    for (const colorScheme of ["dark", "light"]) {
      await page.emulateMedia({colorScheme});
      const styles = await isolated.evaluate(() => {
        const panel = document.querySelector("rezeptimport-panel");
        const form = panel.root.querySelector("#form");
        const values = element => {
          const css = getComputedStyle(element);
          return [css.backgroundColor, css.borderTopStyle, css.borderTopColor, css.color];
        };
        return {
          card: values(form.closest("section")),
          input: values(form.querySelector("input")),
          button: values(form.querySelector(".actions button[type=submit]")),
          primary: values(form.querySelector(".actions .primary")),
          select: values(panel.root.querySelector("select")),
        };
      });
      for (const control of Object.values(styles)) {
        assert.equal(control[1], "solid");
        assert.notEqual(control[0], "rgba(0, 0, 0, 0)");
        assert.notEqual(control[2], "rgba(0, 0, 0, 0)");
        assert.notEqual(control[0], control[3]);
      }
      assert.notEqual(styles.card[0], styles.input[0]);
      assert.notEqual(styles.button[0], styles.primary[0]);
      assert.equal(styles.card[0], colorScheme === "dark" ? "rgb(32, 40, 50)" : "rgb(255, 255, 255)");
    }
    await isolated.getByRole("button", {name: "Neu in Mealie anlegen"}).click();
    await isolated.getByText("In Mealie bestätigt: Kartoffelpüree").waitFor();
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
