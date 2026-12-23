const assert = require("node:assert/strict");
const {resolve} = require("node:path");
const {chromium} = require("playwright");

// Load the panel the way Home Assistant does: a new iframe per visit, with a shared hass object.
async function runFramed(browser) {
  const page = await browser.newPage({colorScheme: "dark"});
  page.setDefaultTimeout(10000);
  const errors = [];
  const prompts = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("dialog", dialog => { prompts.push(dialog.message()); dialog.accept(); });
  const url = "https://rezeptimport.test/";
  await page.route(url, route => route.fulfill({contentType: "text/html", body: "<main></main>"}));
  await page.route(url + "panel.js", route => route.fulfill({
    contentType: "text/javascript", path: resolve("custom_components/rezeptimport/panel.js"),
  }));
  await page.goto(url);
  await page.clock.install();
  await page.evaluate(() => {
    const id = "a".repeat(32);
    const token = "f".repeat(64);
    const pixel = Uint8Array.from(atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="),
      char => char.charCodeAt(0));
    const state = window.server = {
      held: {}, log: [], gone: false, version: 0, saveId: null, saves: 0,
      draft: {titel: "Suppe", portionen: 2, beschreibung: "", dauer: {}, zeiten: [], zutaten: [{name: "Salz"}],
        schritte: ["Kochen"], utensilien: [], pruefhinweise: [], naehrwerte: {}},
    };
    // Requests of a held kind wait until the test answers them.
    const hold = kind => kind in state.held ? new Promise(resolve => state.held[kind].push(resolve)) : "ok";
    const json = value => new Response(JSON.stringify(value));
    const error = status => new Response("Fehler " + status, {status});
    window.answer = (kind, reply = "ok") => state.held[kind].shift()(reply);
    const hass = window.hass = {user: {id: "user"}, themes: {darkMode: false}, fetchWithAuth: async (path, options = {}) => {
      const method = options.method || "GET";
      if (path === "/api/rezeptimport") {
        if (method === "POST") throw new TypeError("Upload unterbrochen");
        return json(state.gone ? [] : [{id, titel: state.draft.titel}]);
      }
      if (method === "PUT") {
        state.saves++;
        const draft = JSON.parse(options.body);
        const reply = await hold("save");
        if (reply === "offline") throw new TypeError("Offline");
        if (state.gone) return error(404);
        if (draft.speicher_id !== state.saveId) {
          if (draft.gespeicherte_version !== String(state.version)) return error(409);
          state.saveId = draft.speicher_id;
          state.version++;
          const {speicher_id, gespeicherte_version, ...changes} = draft;
          Object.assign(state.draft, changes);
        }
        return json({entwurf: state.draft, version: "v", gespeicherte_version: String(state.version)});
      }
      if (path.includes("/mealie?")) {
        state.log.push("import:" + (state.draft.titelbild ? "cover" : "none"));
        return json({titel: state.draft.titel});
      }
      if (path.endsWith("-vorschau")) return await hold("preview") === "ok" ? new Response(new Blob([pixel])) : error(400);
      if (path.endsWith("/titelbild")) return json({titelbild: token});
      if (path.endsWith(token)) return new Response(new Blob([pixel]));
      if (path.endsWith("/katalog")) return json({units: [], tools: [], unit_variants: [], tool_variants: []});
      return json({status: "fertig", entwurf: state.draft, bilder: ["seite-1.jpg"], nutrients: {},
        gespeicherte_version: String(state.version), speicher_id: state.saveId});
    }};
    window.openPanel = async () => {
      sessionStorage.setItem("rezeptimport-auftrag", id);
      const frame = document.createElement("iframe");
      frame.style = "width:900px;height:700px";
      document.body.append(frame);
      const inner = frame.contentWindow;
      inner.document.open();
      inner.document.write("<!doctype html><script src='https://rezeptimport.test/panel.js'></scr" + "ipt>");
      inner.document.close();
      await new Promise(resolve => inner.addEventListener("load", resolve));
      inner.addEventListener("pagehide", () => inner.document.body.replaceChildren());
      window.panel = inner.document.createElement("rezeptimport-panel");
      panel.hass = hass;
      inner.document.body.append(panel);
    };
    window.closePanel = () => document.querySelector("iframe").remove();
  });
  const view = page.frameLocator("iframe");
  const description = view.getByLabel("Beschreibung");
  const publish = view.getByRole("button", {name: "Neu in Mealie anlegen"});
  const open = () => page.evaluate(() => window.openPanel());
  const close = () => page.evaluate(() => window.closePanel());
  const answer = (kind, reply) => page.evaluate(([kind, reply]) => window.answer(kind, reply), [kind, reply]);
  const held = kind => page.waitForFunction(kind => window.server.held[kind].length === 1, kind);
  const log = () => page.evaluate(() => window.server.log);

  // Home Assistant's theme wins over the device setting, also when it changes later.
  await open();
  await description.waitFor();
  const card = () => page.evaluate(() => getComputedStyle(panel.root.querySelector("section")).backgroundColor);
  assert.equal(await card(), "rgb(255, 255, 255)");
  await page.evaluate(() => { panel.hass = {...window.hass, themes: {darkMode: true}}; });
  assert.equal(await card(), "rgb(32, 40, 50)");
  await close();

  // Leave during a save with newer edits, then return before and after it has finished.
  for (const returnEarly of [true, false]) {
    await page.evaluate(() => { window.server.held.save = []; });
    await open();
    await description.fill("Erster Stand " + returnEarly);
    await held("save");
    const latest = "Letzter Stand " + returnEarly;
    await description.fill(latest);
    await close();
    if (returnEarly) {
      await open();
      await view.getByText("Warte auf das Speichern des Entwurfs …").waitFor();
    }
    await answer("save");
    await held("save");
    await answer("save");
    await page.waitForFunction(() => window.rezeptimportRunningSaves.size === 0);
    if (!returnEarly) await open();
    await description.waitFor();
    assert.equal(await description.inputValue(), latest);
    await page.evaluate(() => { delete window.server.held.save; });
    await description.fill(latest + " ergänzt");
    await view.getByText("Automatisch gespeichert.").waitFor();
    assert.equal(await page.evaluate(() => window.server.draft.beschreibung), latest + " ergänzt");
    await close();
  }
  assert.deepEqual(prompts, []);

  // A save whose iframe never settles must not block the panel forever.
  await page.evaluate(() => window.rezeptimportRunningSaves.set("a".repeat(32), new Promise(() => {})));
  await open();
  await view.getByText("Warte auf das Speichern des Entwurfs …").waitFor();
  await page.clock.fastForward(66000);
  await description.waitFor();
  await close();

  // Every save in a chain gets its own time limit.
  await page.evaluate(() => { window.server.held.save = []; });
  await open();
  await description.fill("Kette eins");
  await held("save");
  await description.fill("Kette zwei");
  await close();
  await open();
  await view.getByText("Warte auf das Speichern des Entwurfs …").waitFor();
  await page.clock.fastForward(40000);
  await answer("save");
  await held("save");
  await page.clock.fastForward(40000);
  assert.equal(await page.evaluate(() => window.rezeptimportRunningSaves.size), 1);
  assert.equal(await description.isVisible(), false);
  await answer("save");
  await description.waitFor();
  assert.equal(await description.inputValue(), "Kette zwei");
  await page.evaluate(() => { delete window.server.held.save; });
  await close();
  assert.deepEqual(prompts, []);

  // Suggested cover: an import cannot overtake the page that is still loading.
  await page.evaluate(() => {
    window.server.held.preview = [];
    window.server.draft.bildvorschlag = {seite: 1, oben_links: [0, 0], oben_rechts: [1, 0],
      unten_rechts: [1, 1], unten_links: [0, 1], drehung: 0};
  });
  // Leaving while the suggested cover loads must not leave unsaved changes behind.
  await open();
  await held("preview");
  await page.evaluate(() => {
    const fetchWithAuth = window.hass.fetchWithAuth;
    window.hass.fetchWithAuth = async (path, options) => {
      const response = await fetchWithAuth(path, options);
      if (path.endsWith("f".repeat(64))) window.coverLoaded = true;
      return response;
    };
  });
  await close();
  await answer("preview");
  await page.waitForFunction(() => window.coverLoaded);
  await page.waitForTimeout(200);
  assert.deepEqual(await page.evaluate(() => Object.keys(sessionStorage).filter(key => key.includes("ungespeichert"))), []);

  await open();
  await held("preview");
  await publish.click();
  const preparing = view.getByText("Das Titelbild wird noch aufbereitet.");
  await preparing.waitFor();
  assert.deepEqual(await log(), []);
  await answer("preview", "error");
  await view.getByText("Fehler 400").waitFor();
  await publish.click();
  await view.getByText("In Mealie bestätigt: Suppe").waitFor();
  assert.deepEqual(await log(), ["import:none"]);
  await close();
  await open();
  await held("preview");
  await answer("preview");
  await view.getByText("Aufbereitetes Bild ausgewählt.").waitFor();
  await publish.click();
  await view.getByText("In Mealie bestätigt: Suppe").waitFor();
  assert.deepEqual(await log(), ["import:none", "import:cover"]);

  // An imported draft is closed, so later edits cannot be mistaken for changes in Mealie.
  assert.equal(await description.count(), 0);
  assert.equal(await page.evaluate(() => panel.dirty || !!panel.flushDraft), false);
  assert.equal(await page.evaluate(() => sessionStorage.getItem("rezeptimport-auftrag")), null);
  await close();

  // Separate dish photo: the same applies while the browser prepares the file.
  await page.evaluate(() => { delete window.server.held.preview; });
  await open();
  await description.waitFor();
  await page.evaluate(() => {
    panel.preparePhoto = () => new Promise((resolve, reject) => { window.rejectPhoto = reject; });
  });
  const separate = view.getByLabel("Separates Gerichtsfoto");
  await separate.setInputFiles({name: "gericht.jpg", mimeType: "image/jpeg", buffer: Buffer.from("test")});
  await publish.click();
  await preparing.waitFor();
  assert.equal((await log()).length, 2);
  await page.evaluate(() => window.rejectPhoto(new Error("Foto unlesbar")));
  await view.getByText("Foto unlesbar").waitFor();
  await publish.click();
  await view.getByText("In Mealie bestätigt: Suppe").waitFor();
  assert.equal((await log()).length, 3);
  await close();

  // An import whose answer was lost still frees the panel for the next recipe.
  await page.evaluate(() => {
    const original = window.hass.fetchWithAuth;
    let imported = false;
    window.restoreFetch = () => { window.hass.fetchWithAuth = original; };
    window.hass.fetchWithAuth = async (path, options = {}) => {
      if (path.includes("/mealie?")) {
        imported = true;
        throw new TypeError("Verbindung verloren");
      }
      const response = await original(path, options);
      if (options.method || !path.endsWith("/" + "a".repeat(32))) return response;
      return new Response(JSON.stringify({...await response.json(), importiert: imported}));
    };
  });
  const alreadyImported = view.getByText("Dieses Rezept ist bereits in Mealie importiert.");
  await open();
  await publish.click();
  await alreadyImported.waitFor();
  assert.equal(await description.count(), 0);
  await close();
  await open();
  await alreadyImported.waitFor();
  assert.equal(await description.count(), 0);
  assert.equal(await page.evaluate(() => sessionStorage.getItem("rezeptimport-auftrag")), null);
  await view.locator("#photos").setInputFiles({name: "neu.jpg", mimeType: "image/jpeg", buffer: Buffer.from("test")});
  assert.equal(await view.getByRole("button", {name: "Auslesen"}).isEnabled(), true);
  await close();
  await page.evaluate(() => window.restoreFetch());

  // While an import is unresolved its draft stays closed, however long the check takes.
  await page.evaluate(() => {
    const original = window.hass.fetchWithAuth;
    window.restoreFetch = () => { window.hass.fetchWithAuth = original; };
    window.checks = 0;
    window.importState = "offline";
    window.hass.fetchWithAuth = async (path, options = {}) => {
      if (path.includes("/mealie?")) throw new TypeError("Verbindung verloren");
      if (options.method || !path.endsWith("/" + "a".repeat(32)) || !window.importStarted) return original(path, options);
      window.checks++;
      if (window.importState === "offline") throw new TypeError("Offline");
      const response = await original(path, options);
      return new Response(JSON.stringify({...await response.json(), importiert: window.importState === "done"}));
    };
  });
  for (const outcome of ["open", "done"]) {
    await page.evaluate(() => { window.importStarted = false; window.importState = "offline"; window.checks = 0; });
    await open();
    await description.waitFor();
    await page.evaluate(() => { window.importStarted = true; });
    await publish.click();
    await view.getByText("Verbindung unterbrochen, neuer Versuch …").waitFor();
    await page.clock.runFor(30000);
    assert.ok(await page.evaluate(() => window.checks) > 3);
    assert.equal(await description.count(), 0);
    assert.equal(await view.locator("#drafts").isEnabled(), true);
    await page.evaluate(outcome => { window.importState = outcome; }, outcome);
    await page.clock.runFor(2500);
    if (outcome === "done") {
      await alreadyImported.waitFor();
      assert.equal(await description.count(), 0);
    } else {
      await view.getByText("Der Import wurde nicht abgeschlossen.").waitFor();
      await description.waitFor();
      assert.equal(await publish.isEnabled(), true);
    }
    await close();
  }
  await page.evaluate(() => window.restoreFetch());

  // While Mealie cannot confirm an import, its draft stays closed. A refused import is checked too.
  await page.evaluate(() => {
    const original = window.hass.fetchWithAuth;
    window.restoreFetch = () => { window.hass.fetchWithAuth = original; };
    window.reply = {};
    window.hass.fetchWithAuth = async (path, options = {}) => {
      if (path.includes("/mealie?")) {
        window.reply = {status: "import_offen", meldung: "Noch nicht in Mealie angekommen."};
        return new Response("Mealie konnte nicht erreicht werden.", {status: 409});
      }
      const response = await original(path, options);
      if (options.method || !path.endsWith("/" + "a".repeat(32))) return response;
      return new Response(JSON.stringify({...await response.json(), ...window.reply}));
    };
  });
  await open();
  await publish.click();
  await view.getByText("Noch nicht in Mealie angekommen.").waitFor();
  assert.equal(await description.count(), 0);
  assert.equal(await view.locator("#drafts").isEnabled(), true);
  await page.evaluate(() => { window.reply = {titelbild_offen: true}; });
  await page.clock.runFor(2500);
  await view.getByText("nur das Titelbild fehlt").waitFor();
  await publish.click();
  await view.getByText("Noch nicht in Mealie angekommen.").waitFor();
  await page.evaluate(() => { window.reply = {importiert: true, import_hinweis: "Tags fehlen."}; });
  await page.clock.runFor(2500);
  await view.getByText("Hinweis: Tags fehlen.").waitFor();
  assert.equal(await description.count(), 0);
  await close();
  await page.evaluate(() => window.restoreFetch());

  // Each ingredient row sends its own link, unless the ingredient was renamed.
  await page.evaluate(() => {
    window.previousIngredients = window.server.draft.zutaten;
    window.server.draft.zutaten = ["a", "b", "c"].map(id => ({name: "Karotte", mealie_food_id: id}));
  });
  await open();
  await view.getByLabel("Zutat", {exact: true}).nth(2).fill("Pfeffer");
  await view.getByText("Automatisch gespeichert.").waitFor();
  assert.deepEqual(await page.evaluate(() => window.server.draft.zutaten.map(row => row.mealie_food_id)), ["a", "b", null]);
  await close();
  await page.evaluate(() => { window.server.draft.zutaten = window.previousIngredients; });

  // A job that fails after the user switched away stays visible with its reason.
  await page.evaluate(() => {
    const [job, ready] = ["a".repeat(32), "b".repeat(32)];
    const original = window.hass.fetchWithAuth;
    window.restoreFetch = () => { window.hass.fetchWithAuth = original; };
    window.jobStatus = "liest";
    window.hass.fetchWithAuth = async (path, options = {}) => {
      if (path === "/api/rezeptimport" && !options.method) {
        return new Response(JSON.stringify([{id: ready, titel: "Fertiger Entwurf", created: 1, status: "fertig"},
          {id: job, titel: null, created: 1, status: window.jobStatus}]));
      }
      if (path.endsWith("/" + job)) {
        const resumable = window.jobStatus === "unterbrochen";
        return new Response(JSON.stringify({status: resumable ? "fehler" : window.jobStatus, wiederholbar: resumable,
          meldung: resumable ? "Kein Ergebnis." : "Foto unlesbar.", bilder: []}));
      }
      return original(path.replace(ready, job), options);
    };
  });
  await open();
  await view.getByText("Codex liest die Fotos aus …").waitFor();
  await page.evaluate(() => { window.jobStatus = "unterbrochen"; });
  await page.clock.runFor(10000);
  await view.getByText("Kein Ergebnis. Der Auftrag wird danach fortgesetzt.").waitFor();
  assert.equal(await view.getByRole("button", {name: "Entwurf löschen"}).isVisible(), false);
  await page.evaluate(() => { window.jobStatus = "liest"; });
  await page.clock.runFor(2500);
  await view.getByText("Codex liest die Fotos aus …").waitFor();
  await view.locator("#drafts").selectOption("b".repeat(32));
  await description.waitFor();
  await page.evaluate(() => { window.jobStatus = "fehler"; });
  await page.clock.runFor(10000);
  await view.getByText("Ein Fotoauftrag ist fehlgeschlagen.").waitFor();
  assert.equal(await description.isVisible(), true);
  await view.locator("#drafts").selectOption("a".repeat(32));
  await view.getByText("Foto unlesbar.").waitFor();
  await view.getByRole("button", {name: "Entwurf löschen"}).waitFor();
  await close();
  await page.evaluate(() => window.restoreFetch());

  // A job waiting for Codex leaves uploads and other drafts usable.
  await page.evaluate(() => {
    const [waiting, ready] = ["a".repeat(32), "b".repeat(32)];
    const original = window.hass.fetchWithAuth;
    window.restoreFetch = () => { window.hass.fetchWithAuth = original; };
    window.hass.fetchWithAuth = async (path, options = {}) => {
      if (path === "/api/rezeptimport" && !options.method) {
        return new Response(JSON.stringify([{id: ready, titel: "Fertiger Entwurf"}]));
      }
      if (path.endsWith("/" + waiting)) return new Response(JSON.stringify({status: "wartet", bilder: []}));
      return original(path.replace(ready, waiting), options);
    };
  });
  await open();
  const queued = view.getByText("Wartet auf CodexInHA …");
  await queued.waitFor();
  await page.evaluate(() => {
    panel.preparePhoto = async photo => photo;
    panel.photos = [new File(["test"], "foto.jpg")];
    panel.renderPages();
  });
  await view.getByRole("button", {name: "Auslesen"}).click();
  await view.getByText("Upload unterbrochen").waitFor();
  await page.clock.runFor(10000);
  await queued.waitFor();
  await view.locator("#drafts").selectOption("b".repeat(32));
  await description.waitFor();
  await page.clock.runFor(5000);
  assert.equal(await description.isVisible(), true);
  await close();
  await page.evaluate(() => window.restoreFetch());

  // Autosave resumes after a failed upload started with unsaved edits.
  await page.evaluate(() => { window.server.held.save = []; });
  await open();
  await description.fill("Vor dem Upload");
  await held("save");
  await answer("save", "offline");
  await view.getByText("Speicherung nicht bestätigt. Neuer Versuch folgt automatisch.").waitFor();
  await page.evaluate(() => {
    panel.preparePhoto = async photo => photo;
    panel.photos = [new File(["test"], "foto.jpg")];
    panel.submit();
  });
  await held("save");
  await answer("save", "offline");
  await view.getByText("Upload unterbrochen").waitFor();
  assert.match(prompts.pop(), /Trotzdem wechseln/);
  await page.evaluate(() => {
    const waiting = window.server.held.save;
    delete window.server.held.save;
    waiting.forEach(resolve => resolve("ok"));
  });
  await view.getByText("Automatisch gespeichert.").waitFor();
  assert.equal(await page.evaluate(() => window.server.draft.beschreibung), "Vor dem Upload");

  // A draft deleted elsewhere stops retrying but keeps the local text.
  await page.evaluate(() => { window.server.gone = true; });
  await description.fill("Nach dem Löschen");
  await view.getByText("Speicherung nicht bestätigt. Neuer Versuch folgt automatisch.").waitFor();
  await page.clock.fastForward(181000);
  await view.getByText("Dieser Entwurf existiert in Home Assistant nicht mehr.").waitFor();
  const saves = await page.evaluate(() => window.server.saves);
  await page.clock.fastForward(120000);
  assert.equal(await page.evaluate(() => window.server.saves), saves);
  assert.equal(await description.inputValue(), "Nach dem Löschen");
  assert.deepEqual(prompts, []);
  assert.deepEqual(errors, []);
  await page.close();
}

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
        return {json: async () => path === "/kartoffelpueree" ? stored : null};
      };
      const stored = {...window.savedDraft, status: "fertig", importiert: false, entwurf: {
        ...window.savedDraft.entwurf, titel: "Kartoffelpüree",
      }};
      await panel.showDraft("kartoffelpueree", stored);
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
    await page.getByText(/Der Import wurde nicht abgeschlossen/).waitFor();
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
    await runFramed(browser);
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
