const rezeptimportMissingJobLimit = 3 * 60 * 1000;
// One save can send two requests of up to 30 seconds each.
const rezeptimportSaveWaitLimit = 65 * 1000;
// Home Assistant creates a new iframe for every visit. The parent window outlives it.
const rezeptimportHost = (() => {
  try {
    return window.parent.sessionStorage ? window.parent : window;
  } catch {
    return globalThis;
  }
})();
const rezeptimportSaves = rezeptimportHost.rezeptimportRunningSaves ??= new Map();

class RezeptimportPanel extends HTMLElement {
  constructor() {
    super();
    this.root = this.attachShadow({mode: "open"});
    this.photos = [];
    this.urls = [];
    this.dirty = false;
    this.warnBeforeUnload = event => {
      if (this.dirty) event.preventDefault();
    };
    this.build();
  }

  async timedRequest(path, options, timeout, timeoutMessage, read = response => response.json()) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(new Error(timeoutMessage)), timeout);
    try {
      return await read(await this.request(path, {...options, signal: controller.signal}));
    } finally {
      clearTimeout(timer);
    }
  }

  set hass(value) {
    this._hass = value;
    const dark = value?.themes?.darkMode;
    this.style.colorScheme = typeof dark === "boolean" ? (dark ? "dark" : "light") : "";
    if (!this.restored && this.isConnected) this.restore();
  }

  connectedCallback() {
    window.addEventListener("beforeunload", this.warnBeforeUnload);
    if (this._hass) this.restore();
  }

  disconnectedCallback() {
    window.removeEventListener("beforeunload", this.warnBeforeUnload);
    this.flushAfterDisconnect = this.busy && this.dirty;
    clearTimeout(this.autosaveTimer);
    if (this.dirty && !this.busy) this.flushDraft?.();
    clearTimeout(this.timer);
    clearTimeout(this.draftsTimer);
    this.pollState = undefined;
    this.urls.forEach(URL.revokeObjectURL);
    this.urls = [];
    this.restored = false;
  }

  build() {
    this.root.innerHTML = `
      <style>
        :host {
          color-scheme:light dark;
          --panel-bg:var(--primary-background-color, light-dark(#f0f3f6, #14191f));
          --panel-text:var(--primary-text-color, light-dark(#17212b, #eff4f9));
          --panel-muted:var(--secondary-text-color, light-dark(#465666, #aebdcb));
          --panel-card:var(--card-background-color, light-dark(#fff, #202832));
          --panel-divider:var(--divider-color, light-dark(#ccd5de, #435264));
          --control-bg:light-dark(#f7f9fb, #141b23);
          --control-border:light-dark(#697c90, #778ba0);
          --button-bg:light-dark(#e8eef5, #2d3b49);
          --button-hover:light-dark(#dbe7f3, #3a4b5c);
          --accent:light-dark(#075985, #8bd1f5);
          --accent-hover:light-dark(#064768, #b4e3fb);
          --on-accent:light-dark(#fff, #102634);
          display:block; min-height:100vh; background:var(--panel-bg); color:var(--panel-text);
          font:16px/1.45 system-ui,sans-serif;
        }
        header {display:flex; align-items:center; gap:1rem; padding:.75rem 1rem; background:var(--panel-card); border-bottom:1px solid var(--panel-divider)}
        h1 {font-size:1.35rem; margin:0}
        main {max-width:62rem; margin:0 auto; padding:1rem}
        section {min-width:0; background:var(--panel-card); border:1px solid var(--panel-divider); border-radius:12px; padding:1rem; margin-bottom:1rem}
        h2 {margin-top:0; font-size:1.15rem}
        button, input[type=file]::file-selector-button {font:inherit; font-weight:600; border:1px solid var(--control-border); color:inherit; background:var(--button-bg); border-radius:8px; min-height:2.5rem; padding:.45rem .75rem; cursor:pointer}
        button:hover:not(:disabled), input[type=file]::file-selector-button:hover {background:var(--button-hover)}
        button.primary {background:var(--accent); color:var(--on-accent); border-color:var(--accent)}
        button.primary:hover:not(:disabled) {background:var(--accent-hover); border-color:var(--accent-hover)}
        button:disabled {background:var(--control-bg); color:var(--panel-muted); border-color:var(--panel-divider); cursor:default}
        :is(button,input,textarea,select,summary):focus-visible {outline:2px solid var(--accent); outline-offset:2px}
        .grid {display:grid; grid-template-columns:minmax(0,1.3fr) minmax(0,1fr); gap:1rem}
        #pages {padding-left:1.5rem}
        li {margin:.5rem 0; overflow-wrap:anywhere}
        li button {margin-left:.3rem; padding:.3rem .5rem}
        label {display:block; margin:.6rem 0}
        input:not([type=checkbox]),textarea,select {box-sizing:border-box; max-width:100%; min-height:2.5rem; padding:.45rem .6rem; background:var(--control-bg); color:inherit; border:1px solid var(--control-border); border-radius:6px; font:inherit}
        label input:not([type=checkbox]),label textarea,label select {display:block; width:100%; margin-top:.25rem}
        input[type=file] {width:100%; padding:.3rem}
        input[type=file]::file-selector-button {margin-inline-end:.65rem}
        textarea {min-height:4rem; resize:vertical}
        fieldset {min-width:0; border:1px solid var(--panel-divider); border-radius:8px; margin:.6rem 0}
        .fields {display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:0 .6rem}
        .match {font-size:.85rem; color:var(--panel-muted); margin:.4rem 0}
        summary {cursor:pointer}
        .actions {display:flex; align-items:center; gap:.5rem; flex-wrap:wrap; margin:.65rem 0}
        .image-editor {position:relative; margin:.5rem 0; touch-action:manipulation}
        .image-editor img {margin:0}
        .cover-comparison {display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.55rem; align-items:start}
        .cover-comparison > fieldset {min-width:0; padding:.4rem; margin:0}
        .cover-comparison:has(> [hidden]) {grid-template-columns:1fr}
        @media(max-width:850px) {.cover-comparison {grid-template-columns:1fr}}
        .image-editor svg {position:absolute; inset:0; width:100%; height:100%; pointer-events:none}
        input[type=checkbox] {display:inline; width:auto; margin:0 .4rem 0 0; accent-color:var(--accent)}
        img {display:block; width:100%; margin:.5rem 0; border-radius:6px}
        [hidden] {display:none!important}
        @media(max-width:700px){.grid{grid-template-columns:1fr}}
        @media(max-width:420px){main{padding:.75rem}.fields{grid-template-columns:1fr}}
      </style>
      <header><button id="menu" type="button" aria-label="Seitenleiste umschalten">☰</button><h1>Rezeptimport</h1></header>
      <main>
        <section>
          <h2>Rezeptfotos</h2>
          <input id="photos" type="file" multiple accept="image/jpeg,image/png,image/webp">
          <ol id="pages"></ol>
          <button id="submit" class="primary" disabled>Auslesen</button>
          <p id="status" role="status" aria-live="polite"></p>
          <label id="draft-picker" hidden>Offene Entwürfe und Fotoaufträge
            <select id="drafts"><option value="">Entwurf öffnen …</option></select>
          </label>
          <button id="delete-draft" type="button" hidden>Entwurf löschen</button>
          <p id="failed-jobs" role="status"></p>
        </section>
        <div class="grid" id="result" hidden>
          <section><h2>Entwurf</h2><form id="form"></form><p id="save-status" role="status"></p></section>
          <section id="original"><h2>Originalfotos</h2></section>
        </div>
      </main>`;
    this.root.querySelector("#photos").addEventListener("change", (event) => {
      this.photos.push(...Array.from(event.target.files).slice(0, 6 - this.photos.length));
      event.target.value = "";
      this.renderPages();
    });
    this.root.querySelector("#submit").addEventListener("click", () => this.submit());
    this.root.querySelector("#menu").addEventListener("click", () => {
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", {bubbles: true, composed: true}));
    });
    this.root.querySelector("#delete-draft").addEventListener("click", () => this.deleteDraft());
    this.root.querySelector("#drafts").addEventListener("change", async event => {
      if (!event.target.value || this.busy || this.transitioning) return;
      const target = event.target.value;
      if (!await this.beginDraftTransition()) {
        event.target.value = rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag") || "";
        return;
      }
      rezeptimportHost.sessionStorage.setItem("rezeptimport-auftrag", target);
      this.root.querySelector("#result").hidden = true;
      this.transitioning = false;
      this.poll(target);
    });
  }

  status(message) {
    this.root.querySelector("#status").textContent = message;
  }

  renderPages() {
    const list = this.root.querySelector("#pages");
    list.replaceChildren();
    this.photos.forEach((photo, index) => {
      const row = document.createElement("li");
      row.textContent = photo.name;
      [["Nach oben", -1], ["Nach unten", 1], ["Entfernen", 0]].forEach(([name, offset]) => {
        const button = document.createElement("button");
        button.textContent = name;
        button.disabled = !!offset && !this.photos[index + offset];
        button.addEventListener("click", () => {
          if (offset) [this.photos[index], this.photos[index + offset]] =
            [this.photos[index + offset], this.photos[index]];
          else this.photos.splice(index, 1);
          this.renderPages();
        });
        row.append(button);
      });
      list.append(row);
    });
    const blocked = this.busy || this.transitioning;
    this.root.querySelector("#submit").disabled = blocked || !this.photos.length;
    this.root.querySelector("#drafts").disabled = !!blocked;
    this.renderDraftActions();
  }

  renderDraftActions() {
    const select = this.root.querySelector("#drafts");
    const remove = this.root.querySelector("#delete-draft");
    const selected = select.value && select.value === this.openDraftId;
    remove.hidden = !selected;
    remove.disabled = !!(this.busy || this.transitioning);
  }

  async request(path, options = {}) {
    const response = await this._hass.fetchWithAuth("/api/rezeptimport" + path, options);
    if (!response.ok) {
      const error = new Error(await response.text() || response.status);
      error.status = response.status;
      throw error;
    }
    return response;
  }

  restore() {
    if (this.restored) return;
    this.restored = true;
    const id = rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag");
    if (id) this.poll(id);
    this.refreshDrafts();
  }

  draftLabel(draft) {
    const label = {wartet: "Fotoauftrag wartet", liest: "Fotoauftrag wird ausgelesen",
      unterbrochen: "Fotoauftrag unterbrochen", fehler: "Fotoauftrag fehlgeschlagen"}[draft.status];
    return label ? label + " · " + new Date(draft.created * 1000).toLocaleString("de-DE",
      {dateStyle: "short", timeStyle: "short"}) : draft.titel;
  }

  async refreshDrafts() {
    clearTimeout(this.draftsTimer);
    try {
      const drafts = await (await this.request("")).json();
      if (!this.isConnected) return;
      this.pendingJobs = drafts.some(draft => ["wartet", "liest", "unterbrochen"].includes(draft.status));
      const select = this.root.querySelector("#drafts");
      const options = [["", "Entwurf öffnen …"], ...drafts.map(draft => [draft.id, this.draftLabel(draft)])];
      // Replacing unchanged options would close a menu the user has just opened.
      if (JSON.stringify(options) !== JSON.stringify(Array.from(select.options, option => [option.value, option.textContent]))) {
        select.replaceChildren(...options.map(([id, label]) => new Option(label, id)));
      }
      const failed = drafts.filter(draft => draft.status === "fehler").length;
      const notice = !failed ? "" : (failed === 1 ? "Ein Fotoauftrag ist" : failed + " Fotoaufträge sind") +
        " fehlgeschlagen. Den Grund siehst du, wenn du den Auftrag in der Liste öffnest.";
      const failedJobs = this.root.querySelector("#failed-jobs");
      if (failedJobs.textContent !== notice) failedJobs.textContent = notice;
      select.value = rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag") || "";
      this.root.querySelector("#draft-picker").hidden = !drafts.length;
      this.renderDraftActions();
    } catch (error) {
      console.warn("Rezeptimport konnte offene Entwürfe nicht laden:", error.message);
    }
    // Follow jobs that are not open, so their result shows up in the list.
    if (this.isConnected && this.pendingJobs) {
      clearTimeout(this.draftsTimer);
      this.draftsTimer = setTimeout(() => this.refreshDrafts(), 10000);
    }
  }

  recoveryKey(id) {
    return "rezeptimport-ungespeichert:" + (this._hass?.user?.id || "") + ":" + id;
  }

  closeDraft(id) {
    clearTimeout(this.autosaveTimer);
    this.openDraftId = undefined;
    this.dirty = false;
    this.flushDraft = undefined;
    this.urls.forEach(URL.revokeObjectURL);
    this.urls = [];
    this.root.querySelector("#result").hidden = true;
    this.root.querySelector("#form").replaceChildren();
    this.root.querySelector("#original").replaceChildren();
    if (rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag") === id) rezeptimportHost.sessionStorage.removeItem("rezeptimport-auftrag");
    rezeptimportHost.sessionStorage.removeItem(this.recoveryKey(id));
  }

  closeImported(id, hint) {
    this.closeDraft(id);
    this.status("Dieses Rezept ist bereits in Mealie importiert. Weitere Änderungen nimmst du direkt in Mealie vor. Du kannst jetzt das nächste Rezept auswählen." +
      (hint ? " Hinweis: " + hint : ""));
    this.refreshDrafts();
  }

  // The server answers only after a running import has ended, so its state is final.
  checkImport(id) {
    const open = rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag") === id;
    this.closeDraft(id);
    if (open) rezeptimportHost.sessionStorage.setItem("rezeptimport-auftrag", id);
    if (!this.isConnected) return;
    this.status("Der Import ist noch nicht bestätigt. Das Ergebnis wird geprüft …");
    const state = {id, missingSince: null, waiting: true,
      note: "Der Import wurde nicht abgeschlossen. Der Entwurf ist gespeichert, du kannst es erneut versuchen."};
    this.pollState = state;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.poll(id, state), 0);
  }

  async deleteDraft() {
    const select = this.root.querySelector("#drafts");
    const id = select.value;
    if (!id || id !== this.openDraftId || this.busy || this.transitioning) return;
    const title = select.selectedOptions[0].textContent;
    if (!window.confirm(`Entwurf „${title}“ samt Fotos aus Home Assistant löschen?`)) return;
    this.busy = true;
    this.root.querySelector("#result").inert = true;
    clearTimeout(this.autosaveTimer);
    this.renderPages();
    this.status("Entwurf wird gelöscht …");
    try {
      await this.request("/" + id, {method: "DELETE"});
    } catch (error) {
      this.busy = false;
      this.unlockDraft();
      this.status("Entwurf konnte nicht gelöscht werden. " + error.message);
      return;
    }
    this.closeDraft(id);
    select.querySelector(`option[value="${CSS.escape(id)}"]`)?.remove();
    select.value = "";
    this.root.querySelector("#draft-picker").hidden = select.options.length <= 1;
    this.busy = false;
    this.unlockDraft();
    this.status("Entwurf gelöscht.");
    this.refreshDrafts();
  }

  async submit() {
    const waiting = this.pollState?.waiting && this.pollState.id;
    if (this.busy || this.transitioning || !await this.beginDraftTransition()) return;
    this.busy = true;
    this.renderPages();
    try {
      this.status("Fotos werden für den Upload vorbereitet …");
      const body = new FormData();
      for (const photo of this.photos) {
        body.append("foto", await this.preparePhoto(photo), "rezeptfoto.jpg");
      }
      this.status("Fotos werden hochgeladen …");
      const {id} = await (await this.request("", {method: "POST", body})).json();
      this.photos = [];
      rezeptimportHost.sessionStorage.setItem("rezeptimport-auftrag", id);
      this.root.querySelector("#result").hidden = true;
      this.openDraftId = undefined;
      this.root.querySelector("#drafts").value = "";
      this.transitioning = false;
      this.poll(id);
      this.refreshDrafts();
    } catch (error) {
      this.busy = false;
      this.unlockDraft();
      this.status(error.message);
      // Leave time to read the error before the earlier job reports again.
      if (waiting && this.isConnected) this.timer = setTimeout(() => this.poll(waiting), 10000);
    }
  }

  confirmDraftSwitch() {
    return !this.dirty || window.confirm("Der Entwurf konnte nicht gespeichert werden. Trotzdem wechseln?");
  }

  async saveBeforeSwitch() {
    if (!this.dirty) return true;
    return !!(await this.flushDraft?.()) || this.confirmDraftSwitch();
  }

  async beginDraftTransition() {
    this.transitioning = true;
    this.root.querySelector("#result").inert = true;
    this.renderPages();
    if (!await this.saveBeforeSwitch()) {
      this.unlockDraft();
      const state = this.pollState;
      if (state?.missingSince != null) {
        clearTimeout(this.timer);
        this.poll(rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag"), {...state});
      }
      return false;
    }
    clearTimeout(this.autosaveTimer);
    clearTimeout(this.timer);
    this.pollState = undefined;
    return true;
  }

  unlockDraft() {
    this.transitioning = false;
    this.root.querySelector("#result").inert = false;
    this.renderPages();
    if (this.dirty && this.isConnected) {
      clearTimeout(this.autosaveTimer);
      this.autosaveTimer = setTimeout(() => this.flushDraft?.(), 900);
    }
  }

  coverSelection(cover) {
    return cover.selected && !cover.pending ? {titelbild: cover.token} : {};
  }

  async preparePhoto(photo) {
    const bitmap = await createImageBitmap(photo, {imageOrientation: "from-image"});
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 2500 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    try {
      const context = canvas.getContext("2d", {alpha: false});
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    } finally {
      bitmap.close();
    }
    const prepared = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!prepared) throw new Error("Ein Rezeptfoto konnte nicht vorbereitet werden.");
    return prepared;
  }

  async poll(id, state = {id, missingSince: null, waiting: false}) {
    this.pollState = state;
    const active = () => this.isConnected && this.pollState === state && !this.transitioning;
    const block = blocked => {
      if (this.busy === blocked) return;
      this.busy = blocked;
      this.renderPages();
    };
    const wait = (message, blocked = true) => {
      block(blocked);
      this.status(message);
      this.timer = setTimeout(() => this.poll(id, state), 2500);
    };
    let result;
    try {
      if (!active()) return;
      block(state.missingSince === null && !state.waiting);
      if (rezeptimportSaves.has(id)) {
        this.busy = true;
        this.renderPages();
        this.root.querySelector("#result").hidden = true;
        this.status("Warte auf das Speichern des Entwurfs …");
        // A removed iframe may never settle its promise.
        while (active() && rezeptimportSaves.has(id)) {
          const save = rezeptimportSaves.get(id);
          let timer;
          const limit = new Promise(resolve => {
            timer = setTimeout(() => {
              if (rezeptimportSaves.get(id) === save) rezeptimportSaves.delete(id);
              resolve();
            }, rezeptimportSaveWaitLimit);
          });
          await Promise.race([save, limit]);
          clearTimeout(timer);
        }
      }
      if (!active()) return;
      result = await (await this.request("/" + id)).json();
    } catch (error) {
      if (!active()) return;
      state.missingSince = error.status === 404 ? state.missingSince ?? Date.now() : null;
      const missing = state.missingSince !== null && Date.now() - state.missingSince >= rezeptimportMissingJobLimit;
      if (!missing && (!error.status || error.status === 404 || error.status >= 500)) {
        if (error.status === 404) wait("Fotoauftrag nicht gefunden, erneute Prüfung …", false);
        else wait("Verbindung unterbrochen, neuer Versuch …", !state.waiting);
        return;
      }
      this.busy = false;
      this.renderPages();
      if (missing && rezeptimportHost.sessionStorage.getItem("rezeptimport-auftrag") === id) {
        rezeptimportHost.sessionStorage.removeItem("rezeptimport-auftrag");
        this.refreshDrafts();
      }
      this.status(missing ? "Der Fotoauftrag wurde nicht gefunden." : error.message);
      return;
    }
    if (!active()) return;
    state.missingSince = null;
    if (result.status === "wartet" || result.status === "liest") {
      state.waiting = true;
      wait(result.status === "wartet" ? "Wartet auf CodexInHA …" : "Codex liest die Fotos aus …", false);
      return;
    }
    if (result.wiederholbar || result.status === "import_offen") {
      state.waiting = true;
      wait(result.wiederholbar ? result.meldung + " Der Auftrag wird danach fortgesetzt."
        : "Mealie ist nicht erreichbar. Ob der Import abgeschlossen wurde, wird weiter geprüft …", false);
      return;
    }
    state.waiting = false;
    try {
      this.busy = false;
      this.renderPages();
      if (result.status === "fehler") {
        this.openDraftId = id;
        this.status(result.meldung);
        this.refreshDrafts();
      }
      else if (result.importiert) this.closeImported(id, result.import_hinweis);
      else {
        this.status(result.titelbild_offen
          ? "Das Rezept ist in Mealie gespeichert, nur das Titelbild fehlt. Starte den Import erneut, um es hochzuladen. Andere Änderungen nimmst du direkt in Mealie vor."
          : state.note || "Entwurf fertig.");
        await this.showDraft(id, result);
        this.refreshDrafts();
      }
    } catch (error) {
      if (!active()) return;
      this.busy = false;
      this.renderPages();
      this.status(error.message);
    }
  }

  field(container, label, value, multiline = false, type = "text") {
    const wrapper = document.createElement("label");
    wrapper.textContent = label;
    const input = document.createElement(multiline ? "textarea" : "input");
    if (!multiline) input.type = type;
    if (type === "number") input.step = "any";
    input.value = value ?? "";
    wrapper.append(input);
    container.append(wrapper);
    return input;
  }

  async showDraft(id, result) {
    clearTimeout(this.autosaveTimer);
    this.dirty = false;
    const {bilder} = result;
    const recoveryKey = this.recoveryKey(id);
    let recovery;
    const remember = value => {
      try {
        if (value) rezeptimportHost.sessionStorage.setItem(recoveryKey, JSON.stringify(value));
        else rezeptimportHost.sessionStorage.removeItem(recoveryKey);
      } catch (error) {
        console.warn("Rezeptimport konnte die lokale Entwurfssicherung nicht aktualisieren:", error.message);
      }
    };
    try {
      recovery = JSON.parse(rezeptimportHost.sessionStorage.getItem(recoveryKey));
    } catch (error) {
      console.warn("Rezeptimport konnte die lokale Entwurfssicherung nicht laden:", error.message);
    }
    if (recovery?.saveId && recovery.saveId === result.speicher_id && !recovery.newerEdits) {
      remember(null);
      recovery = null;
    }
    const conflict = recovery && recovery.version !== result.gespeicherte_version &&
      (!recovery.saveId || recovery.saveId !== result.speicher_id);
    if (recovery && !window.confirm(conflict
      ? "Der Entwurf auf dem Server hat sich geändert. Lokale Änderungen trotzdem wiederherstellen und den Serverstand beim nächsten Speichern ersetzen?"
      : "Ungespeicherte Änderungen aus diesem Browser-Tab wiederherstellen?")) {
      remember(null);
      recovery = null;
    }
    const draft = {...result.entwurf, ...recovery?.changes};
    const catalogRequest = this.request(`/${id}/katalog`).then(response => response.json()).catch(() => null);
    const section = this.root.querySelector("#result");
    this.openDraftId = id;
    section.hidden = false;
    section.inert = false;
    this.renderDraftActions();
    const form = this.root.querySelector("#form");
    let editCount = 0;
    const markDirty = () => {
      editCount++;
      this.dirty = true;
      rememberEdits();
      clearTimeout(this.autosaveTimer);
      this.autosaveTimer = setTimeout(() => this.flushDraft?.(), 900);
    };
    form.oninput = null;
    form.onchange = null;
    form.replaceChildren();
    const title = this.field(form, "Titel", draft.titel);
    title.required = true;
    const portions = this.field(form, "Portionen", draft.portionen, false, "number");
    portions.min = "0.01";
    const description = this.field(form, "Beschreibung", draft.beschreibung, true);
    const timeFields = document.createElement("div");
    timeFields.className = "fields";
    form.append(timeFields);
    const durations = Object.fromEntries(Object.entries({prepTime: "Vorbereitung", performTime: "Zubereitung / Garzeit", totalTime: "Gesamtzeit"})
      .map(([field, label]) => {
        const input = this.field(timeFields, label + " (Minuten)", draft.dauer?.[field], false, "number");
        Object.assign(input, {min: "1", max: "525600", step: "1"});
        return [field, input];
      }));
    const times = this.field(form, "Weitere Zeiten und Geräteeinstellungen", draft.zeiten.join("\n"), true);
    const unitList = document.createElement("datalist");
    unitList.id = "mealie-einheiten";
    form.append(unitList);
    let catalog = null;
    const unitMatch = row => this.showUnitMatch(row, catalog);
    const ingredientList = document.createElement("div");
    const addIngredient = document.createElement("button");
    addIngredient.type = "button";
    addIngredient.textContent = "Zutat hinzufügen";
    form.append(ingredientList, addIngredient);
    const rows = [];
    const addRow = (item, isNew = false) => {
      const row = document.createElement("fieldset");
      const legend = document.createElement("legend");
      legend.textContent = "Zutat";
      const fields = document.createElement("div");
      fields.className = "fields";
      row.append(legend, fields);
      ingredientList.append(row);
      const inputs = {
        name: this.field(fields, "Zutat", item.name),
        menge: this.field(fields, "Menge", item.menge, false, "number"),
        einheit: this.field(fields, "Einheit", item.einheit),
        gruppe: this.field(fields, "Abschnitt (bei eindeutiger Zuordnung)", item.gruppe),
        notiz: this.field(row, "Notiz", item.notiz),
      };
      inputs.name.required = true;
      const match = document.createElement("p");
      match.className = "match";
      const foodChoice = this.catalogSelect(row, "Mealie-Zutat auswählen");
      const unitChoice = this.catalogSelect(row, "Mealie-Einheit auswählen");
      const createFood = document.createElement("input");
      createFood.type = "checkbox";
      createFood.checked = !!item.mealie_food_create;
      const createLabel = document.createElement("label");
      createLabel.append(createFood, "Fehlende Zutat beim Import in Mealie anlegen");
      createLabel.hidden = item.mealie_status !== "offen";
      row.append(createLabel);
      row.append(match);
      this.showMatch(match, item);
      this.showChoices(foodChoice, item.mealie_food_candidates || [], item.mealie_food_choice);
      inputs.name.addEventListener("input", () => {
        foodChoice.value = "";
        foodChoice.parentElement.hidden = true;
        createFood.checked = false;
        createLabel.hidden = true;
        match.textContent = "Zuordnung wird beim Speichern geprüft.";
      });
      const unitStatus = document.createElement("p");
      unitStatus.className = "match";
      row.append(unitStatus);
      inputs.einheit.setAttribute("list", unitList.id);
      const fieldsRow = {...inputs, match, item, unitStatus, foodChoice, unitChoice, createFood, createLabel, isNew};
      const removeIngredient = document.createElement("button");
      removeIngredient.type = "button";
      removeIngredient.textContent = "Zutat entfernen";
      removeIngredient.addEventListener("click", () => {
        rows.splice(rows.indexOf(fieldsRow), 1);
        markDirty();
        row.remove();
        form.dispatchEvent(new Event("rezeptimport-ingredients-changed"));
      });
      row.append(removeIngredient);
      this.showChoices(unitChoice, [], item.mealie_unit_choice);
      inputs.einheit.addEventListener("input", () => {
        unitChoice.value = "";
        unitMatch(fieldsRow);
      });
      unitMatch(fieldsRow);
      rows.push(fieldsRow);
      return fieldsRow;
    };
    draft.zutaten.forEach(item => addRow(item));
    addIngredient.addEventListener("click", () => {
      addRow({}, true).name.focus();
      markDirty();
      form.dispatchEvent(new Event("rezeptimport-ingredients-changed"));
    });
    const steps = this.field(form, "Schritte (ein Schritt pro Zeile)", draft.schritte.join("\n"), true);
    const tools = this.field(form, "Utensilien (eins pro Zeile)", draft.utensilien.join("\n"), true);
    const toolStatuses = document.createElement("div");
    form.append(toolStatuses);
    const approvedTools = new Set(draft.utensilien_anlegen || []);
    const lines = input => input.value.split("\n").map(line => line.trim()).filter(Boolean);
    const showTools = () => this.showToolMatches(toolStatuses, lines(tools), catalog, approvedTools);
    tools.addEventListener("input", showTools);
    showTools();
    catalogRequest.then(result => {
      if (!form.contains(unitList)) return;
      catalog = result;
      for (const unit of catalog?.units || []) {
        const option = document.createElement("option");
        option.value = unit.abbreviation || unit.name;
        option.label = unit.name;
        unitList.append(option);
      }
      rows.forEach(unitMatch);
      showTools();
    });
    const source = this.field(form, "Ursprüngliche URL", draft.urspruengliche_url, false, "url");
    const nutrition = this.nutritionFields(form, draft, portions, rows, result.nutrients);
    if (draft.pruefhinweise.length) {
      const list = document.createElement("ul");
      list.setAttribute("aria-label", "Prüfhinweise");
      draft.pruefhinweise.forEach(note => {
        const line = document.createElement("li");
        line.textContent = note;
        list.append(line);
      });
      form.append(list);
    }
    const cover = {token: draft.titelbild ?? null, busy: true, pending: false,
      selected: Object.hasOwn(draft, "titelbild"), markDirty};
    const formActions = document.createElement("div");
    formActions.className = "actions";
    const save = document.createElement("button");
    save.type = "submit";
    save.textContent = "Entwurf speichern";
    const publish = document.createElement("button");
    publish.type = "button";
    publish.className = "primary";
    publish.textContent = "Neu in Mealie anlegen";
    const feedback = this.root.querySelector("#save-status");
    feedback.textContent = "";
    formActions.append(save, publish);
    form.append(formActions);
    form.noValidate = true;
    let storedVersion = result.gespeicherte_version;
    let pendingSave;
    let retryDelay = 1500;
    let missingSince = null;
    const collectChanges = submittedRows => ({
      titel: title.value.trim(), portionen: portions.value ? portions.valueAsNumber : null,
      beschreibung: description.value, zeiten: lines(times), schritte: lines(steps), utensilien: lines(tools),
      utensilien_anlegen: lines(tools).filter(name => approvedTools.has(name)),
      dauer: Object.fromEntries(Object.entries(durations).filter(([, input]) => input.value)
        .map(([field, input]) => [field, input.valueAsNumber])),
      naehrwerte: Object.fromEntries(Object.entries(nutrition).filter(([, row]) => row.input.value)
        .map(([field, row]) => [field, {wert: row.input.valueAsNumber, herkunft: row.source}])),
      ...this.coverSelection(cover),
      urspruengliche_url: source.value || null, zutaten: submittedRows.map(row => ({
        name: row.name.value, menge: row.menge.value ? row.menge.valueAsNumber : null,
        mealie_food_choice: row.foodChoice.value || null,
        mealie_food_create: row.createFood.checked,
        mealie_unit_choice: row.unitChoice.value || null,
        mealie_food_id: row.name.value.trim() === row.item.name && !row.item.mealie_food_choice ? row.item.mealie_food_id ?? null : null,
        mealie_originalname: row.name.value.trim() === row.item.name ? row.item.mealie_originalname : undefined,
        einheit: row.einheit.value || null, gruppe: row.gruppe.value || null, notiz: row.notiz.value || null,
      })),
    });
    const filledRows = () => rows.filter(row => !row.isNew || row.menge.validity.badInput ||
      [row.name, row.menge, row.einheit, row.gruppe, row.notiz].some(input => input.value.trim()));
    const rememberEdits = () => remember({
      changes: collectChanges(filledRows()),
      version: storedVersion,
      saveId: pendingSave?.id,
      newerEdits: pendingSave?.editCount !== editCount,
    });
    const sendDraft = (body, keepalive) => this.timedRequest("/" + id, {method: "PUT", keepalive,
      headers: {"Content-Type": "application/json"}, body}, 30000, "Home Assistant hat das Speichern nicht bestätigt.");
    const saveDraft = async (publishRequested, automatic = false) => {
      if (this.busy) return false;
      const submittedRows = automatic ? filledRows() : rows.slice();
      const omittedNames = new Set(rows.filter(row => !submittedRows.includes(row)).map(row => row.name));
      const invalid = Array.from(form.elements).find(input => input.willValidate &&
        !omittedNames.has(input) && (!input.validity.valid || (input.required && !input.value.trim())));
      if (invalid) {
        const label = invalid.labels?.[0]?.textContent.trim();
        feedback.textContent = label ? "Nicht gespeichert. Bitte „" + label + "“ prüfen." :
          "Nicht gespeichert. Bitte die Eingaben prüfen.";
        if (!automatic) invalid.focus();
        return false;
      }
      const savedEditCount = editCount;
      let retry = false;
      let importing = false;
      if (publishRequested && cover.pending) {
        feedback.textContent = cover.busy ? "Das Titelbild wird noch aufbereitet. Bitte starte den Import danach erneut."
          : "Bereite den gewählten Bildausschnitt auf oder wähle „Ohne Titelbild“.";
        return false;
      }
      clearTimeout(this.autosaveTimer);
      save.disabled = true;
      publish.disabled = true;
      this.busy = true;
      this.renderPages();
      if (!automatic) {
        this.root.querySelector("#result").inert = true;
        addIngredient.disabled = true;
      }
      feedback.textContent = "Entwurf wird gespeichert …";
      try {
        let saved;
        const keepalive = automatic && !this.isConnected;
        const changes = pendingSave?.editCount === savedEditCount && automatic ? undefined : collectChanges(submittedRows);
        if (pendingSave) {
          saved = await sendDraft(pendingSave.body, keepalive);
          storedVersion = saved.gespeicherte_version;
          pendingSave = undefined;
        }
        if (changes) {
          const saveId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
            byte => byte.toString(16).padStart(2, "0")).join("");
          const body = JSON.stringify({...changes, speicher_id: saveId, gespeicherte_version: storedVersion});
          pendingSave = {id: saveId, body, editCount: savedEditCount};
          rememberEdits();
          saved = await sendDraft(body, keepalive);
          pendingSave = undefined;
        }
        retryDelay = 1500;
        missingSince = null;
        storedVersion = saved.gespeicherte_version;
        this.dirty = editCount !== savedEditCount;
        if (this.dirty) rememberEdits();
        else remember(null);
        if (!this.dirty) {
          saved.entwurf.zutaten.forEach((item, index) => {
            const row = submittedRows[index];
            if (!automatic) row.name.value = item.name;
            row.item = {...item, name: row.name.value};
            row.createLabel.hidden = item.mealie_status !== "offen";
            this.showMatch(row.match, item);
            this.showChoices(row.foodChoice, item.mealie_food_candidates || [], item.mealie_food_choice);
          });
        }
        if (publishRequested) {
          importing = true;
          feedback.textContent = "Rezept wird in Mealie angelegt und geprüft …";
          const result = await this.timedRequest(`/${id}/mealie?version=${saved.version}`, {method: "POST"}, 90000,
            "Mealie hat den Import noch nicht bestätigt. Prüfe, ob das Rezept bereits in Mealie steht.");
          // Later edits would only reach the local job, not the recipe in Mealie.
          this.closeDraft(id);
          this.status((result.nur_titelbild
            ? "Titelbild in Mealie ergänzt. Änderungen am Rezept kannst du direkt in Mealie speichern."
            : "In Mealie bestätigt: " + result.titel) +
            (result.offene_utensilien?.length ? " · Als Notiz übernommen: " + result.offene_utensilien : ""));
          this.refreshDrafts();
        } else {
          feedback.textContent = automatic ? "Automatisch gespeichert." : "Entwurf in Home Assistant gespeichert.";
          this.refreshDrafts();
        }
        return true;
      } catch (error) {
        if (importing && (!error.status || error.status >= 500)) {
          this.checkImport(id);
          return false;
        }
        // Another tab or an earlier attempt may have imported this draft.
        if (publishRequested && error.status === 409) {
          const state = await this.timedRequest("/" + id, {}, 30000, "").catch(() => null);
          if (state?.importiert) {
            this.closeImported(id, state.import_hinweis);
            return true;
          }
          if (importing && (!state || state.status === "import_offen")) {
            this.checkImport(id);
            return false;
          }
        }
        const unconfirmed = !!pendingSave && (!error.status || error.status === 404 || error.status >= 500);
        missingSince = pendingSave && error.status === 404 ? missingSince ?? Date.now() : null;
        const missing = missingSince !== null && Date.now() - missingSince >= rezeptimportMissingJobLimit;
        retry = unconfirmed && !missing;
        if (unconfirmed) this.dirty = true;
        else pendingSave = undefined;
        if (missing) {
          feedback.textContent = "Nicht gespeichert. Dieser Entwurf existiert in Home Assistant nicht mehr. Kopiere deine Änderungen, falls du sie noch brauchst.";
          this.refreshDrafts();
        } else if (retry && publishRequested) {
          feedback.textContent = "Speicherung nicht bestätigt. Der Entwurf wird erneut gespeichert. Starte den Mealie-Import danach erneut.";
        } else {
          feedback.textContent = retry ? "Speicherung nicht bestätigt. Neuer Versuch folgt automatisch." :
            (importing ? "Import nicht bestätigt. " : "Nicht gespeichert. ") + error.message;
        }
        return false;
      } finally {
        const flushAfterDisconnect = this.flushAfterDisconnect;
        this.flushAfterDisconnect = false;
        this.busy = false;
        this.renderPages();
        if (!automatic) {
          this.root.querySelector("#result").inert = false;
          addIngredient.disabled = false;
        }
        save.disabled = false;
        publish.disabled = false;
        const newerEdits = this.dirty && editCount !== savedEditCount;
        if (newerEdits && (flushAfterDisconnect || !this.isConnected)) {
          this.flushDraft?.();
        } else if (this.isConnected && (retry || newerEdits)) {
          clearTimeout(this.autosaveTimer);
          this.autosaveTimer = setTimeout(() => this.flushDraft?.(), retry ? retryDelay : 900);
          if (retry) retryDelay = Math.min(retryDelay * 2, 30000);
        }
      }
    };
    const trackSave = (publishRequested, automatic) => {
      if (this.busy) return false;
      const save = saveDraft(publishRequested, automatic);
      rezeptimportSaves.set(id, save);
      const clearSave = () => {
        if (rezeptimportSaves.get(id) === save) rezeptimportSaves.delete(id);
      };
      save.then(clearSave, clearSave);
      return save;
    };
    this.flushDraft = () => this.dirty ? trackSave(false, true) : true;
    form.oninput = markDirty;
    form.onchange = markDirty;
    if (recovery) markDirty();
    form.onsubmit = event => {
      event.preventDefault();
      return trackSave(false);
    };
    publish.addEventListener("click", () => trackSave(true));
    const original = this.root.querySelector("#original");
    original.replaceChildren();
    this.urls.forEach(URL.revokeObjectURL);
    this.urls = [];
    await this.coverEditor(original, id, bilder, draft.bildvorschlag, cover, Object.hasOwn(draft, "titelbild"));
  }

  catalogMatch(value, entries, variants, labels) {
    const normalize = text => text.trim().toLowerCase().normalize("NFC").replace(/\s+/g, " ").replace(/\.+$/, "");
    const needle = normalize(value);
    const group = variants.find(group => group.includes(needle)) || [needle];
    const matches = entries.filter(entry => labels(entry).some(label => label && group.includes(normalize(label))));
    if (matches.length <= 1) return matches;
    const exact = matches.filter(entry => normalize(labels(entry)[0]) === needle);
    return exact.length === 1 ? exact : matches;
  }

  catalogSelect(container, label) {
    const wrapper = document.createElement("label");
    wrapper.textContent = label + " ";
    const select = document.createElement("select");
    wrapper.append(select);
    container.append(wrapper);
    wrapper.hidden = true;
    return select;
  }

  showChoices(select, candidates, selected) {
    const options = [new Option("Bitte auswählen", "")];
    for (const entry of candidates) {
      options.push(new Option(entry.name + " · " + entry.id, entry.id));
    }
    if (selected && !candidates.some(entry => entry.id === selected)) {
      options.push(new Option("Auswahl nicht verfügbar · " + selected, selected));
    }
    select.replaceChildren(...options);
    select.value = selected || "";
    select.parentElement.hidden = candidates.length < 2 && !selected;
  }

  showUnitMatch(row, catalog) {
    const value = row.einheit.value.trim();
    const matches = value && catalog ? this.catalogMatch(value, catalog.units, catalog.unit_variants, unit =>
      [unit.name, unit.pluralName, unit.abbreviation, unit.pluralAbbreviation, ...(unit.aliases || []).map(alias => alias.name)]) : [];
    const selection = row.unitChoice.value;
    this.showChoices(row.unitChoice, matches, selection);
    row.unitStatus.textContent = !value ? "" : !catalog ? "Mealie-Einheiten noch nicht verfügbar." :
      matches.length === 1 ? "Mealie-Einheit · " + matches[0].name :
      matches.length ? "Einheit mehrdeutig. Bitte prüfen." : "Einheit fehlt in Mealie. Bitte prüfen.";
  }

  showToolMatches(container, names, catalog, approvedTools) {
    container.replaceChildren();
    for (const name of new Set(names)) {
      const row = document.createElement("label");
      row.className = "match";
      const matches = catalog ? this.catalogMatch(name, catalog.tools, catalog.tool_variants, tool => [tool]) : [];
      if (catalog && !matches.length) {
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = approvedTools.has(name);
        input.onchange = () => input.checked ? approvedTools.add(name) : approvedTools.delete(name);
        row.append(input, "In Mealie anlegen: " + name);
      } else {
        row.textContent = !catalog ? "Utensilienkatalog noch nicht verfügbar." :
          matches.length === 1 ? "Mealie-Utensil · " + matches[0] : "Mehrdeutige Zuordnung · " + name;
      }
      container.append(row);
    }
  }

  nutritionFields(form, draft, portions, ingredients, fields) {
    const fieldset = document.createElement("fieldset");
    const legend = document.createElement("legend");
    legend.textContent = "Nährwerte pro Portion";
    const grid = document.createElement("div");
    grid.className = "fields";
    fieldset.append(legend, grid);
    form.append(fieldset);
    const rows = Object.fromEntries(Object.entries(fields).map(([field, [label, unit]]) => {
      const existing = draft.naehrwerte?.[field];
      const input = this.field(grid, label + " (" + unit + ")", existing?.wert, false, "number");
      input.min = "0";
      input.max = "1000000";
      const source = document.createElement("small");
      source.className = "match";
      input.after(source);
      const row = {input, source: existing?.herkunft || "manuell"};
      const showSource = () => {
        source.textContent = !input.value ? "" :
          {quelle: "Aus der Vorlage", "geschätzt": "Schätzwert", manuell: "Manuell"}[row.source] || "";
      };
      showSource();
      input.addEventListener("input", () => {
        row.source = "manuell";
        showSource();
      });
      return [field, row];
    }));
    const hint = document.createElement("p");
    hint.className = "match";
    hint.setAttribute("role", "status");
    fieldset.append(hint);
    if (!Object.keys(draft.naehrwerte || {}).length) {
      hint.textContent = "Für diesen Entwurf liegen keine Nährwerte vor. Prüfe Zutatenmengen und Portionszahl.";
    }
    const checkValues = () => {
      hint.textContent = "Bitte die Nährwerte pro Portion nach der Änderung kontrollieren.";
    };
    portions.addEventListener("change", checkValues);
    form.addEventListener("rezeptimport-ingredients-changed", checkValues);
    form.addEventListener("change", event => {
      if (ingredients.some(row => [row.name, row.menge, row.einheit, row.notiz].includes(event.target))) {
        checkValues();
      }
    });
    if (draft.quellnaehrwerte?.length) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Angaben auf der Vorlage";
      const text = document.createElement("p");
      text.textContent = draft.quellnaehrwerte.map(row => [row.feld, row.wert, row.bezug].join(" ")).join(" · ");
      details.append(summary, text);
      fieldset.append(details);
    }
    return rows;
  }

  async coverEditor(container, id, pages, suggestion, cover, hasSavedChoice) {
    const title = document.createElement("h2");
    title.textContent = "Rezeptbild";
    const label = document.createElement("label");
    label.textContent = "Originalseite ";
    const select = document.createElement("select");
    label.append(select);
    pages.forEach((name, index) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = "Seite " + (index + 1);
      select.append(option);
    });
    if (pages[suggestion?.seite - 1]) select.value = pages[suggestion.seite - 1];
    const separate = this.field(container, "Separates Gerichtsfoto", "", false, "file");
    separate.accept = "image/jpeg,image/png,image/webp";
    container.prepend(title);
    const feedback = document.createElement("p");
    feedback.setAttribute("role", "status");
    const preview = document.createElement("img");
    preview.alt = "Bisheriger aufbereiteter Ausschnitt";
    preview.hidden = true;
    const sourceTitle = document.createElement("h3");
    sourceTitle.textContent = "Original";
    const editor = document.createElement("div");
    editor.className = "image-editor";
    const photo = document.createElement("img");
    photo.alt = "Rezeptseite für die Auswahl des Bildausschnitts";
    const overlay = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    overlay.setAttribute("viewBox", "0 0 100 100");
    overlay.setAttribute("preserveAspectRatio", "none");
    overlay.setAttribute("aria-hidden", "true");
    editor.append(photo, overlay);
    const actions = document.createElement("div");
    actions.className = "actions";
    const adjust = document.createElement("button");
    adjust.textContent = "Vier Ecken markieren";
    const rotate = document.createElement("button");
    rotate.textContent = "90° drehen";
    const apply = document.createElement("button");
    apply.textContent = "Bild aufbereiten";
    const remove = document.createElement("button");
    remove.textContent = "Ohne Titelbild";
    actions.append(adjust, rotate, apply, remove);
    const retouch = document.createElement("button");
    retouch.textContent = "Studio-Titelbild erstellen";
    const comparison = document.createElement("fieldset");
    comparison.hidden = true;
    const comparisonTitle = document.createElement("legend");
    comparisonTitle.textContent = "KI-Studiofassung";
    comparison.append(comparisonTitle);
    const edited = document.createElement("img");
    edited.alt = "KI-Studiofassung des Gerichts";
    const choose = document.createElement("button");
    choose.textContent = "Studiofassung als Titelbild wählen";
    comparison.append(edited, choose);
    const originalChoice = document.createElement("button");
    originalChoice.textContent = "Bisherigen Ausschnitt wählen";
    const base = document.createElement("fieldset");
    const baseTitle = document.createElement("legend");
    baseTitle.textContent = "Bisheriger Ausschnitt";
    base.append(baseTitle, preview, originalChoice);
    base.hidden = true;
    const versions = document.createElement("div");
    versions.className = "cover-comparison";
    versions.append(base, comparison);
    container.append(feedback, versions, retouch, sourceTitle, label, editor, actions);

    const fullFrame = [[0, 0], [1, 0], [1, 1], [0, 1]];
    let corners = [];
    let rotation = 0;
    let selecting = false;
    let originalURL;
    let previewURL;
    let editedURL;
    let baseToken;
    let editedToken;
    const cornerNames = ["oben links", "oben rechts", "unten rechts", "unten links"];
    const showCorners = () => {
      overlay.replaceChildren();
      if (corners.length > 1) {
        const polygon = document.createElementNS(overlay.namespaceURI, corners.length === 4 ? "polygon" : "polyline");
        polygon.setAttribute("points", corners.map(([x, y]) => [x * 100, y * 100].join(",")).join(" "));
        polygon.setAttribute("fill", "none");
        polygon.setAttribute("stroke", "#35e7f7");
        polygon.setAttribute("stroke-width", ".65");
        overlay.append(polygon);
      }
      for (const [x, y] of corners) {
        const point = document.createElementNS(overlay.namespaceURI, "ellipse");
        point.setAttribute("cx", x * 100);
        point.setAttribute("cy", y * 100);
        point.setAttribute("rx", "1.1");
        point.setAttribute("ry", "1.1");
        point.setAttribute("fill", "#35e7f7");
        overlay.append(point);
      }
    };
    const showButtons = () => {
      retouch.disabled = cover.busy || !baseToken || cover.pending;
      choose.disabled = cover.busy || cover.token === editedToken;
      originalChoice.hidden = comparison.hidden;
      originalChoice.disabled = cover.busy || cover.token === baseToken;
      adjust.disabled = cover.busy || !photo.getAttribute("src");
      rotate.disabled = cover.busy || corners.length !== 4;
      apply.disabled = cover.busy || corners.length !== 4;
      separate.disabled = cover.busy;
      select.disabled = cover.busy;
      remove.disabled = cover.busy || (!cover.pending && !cover.token);
    };
    const loadImage = async (target, path, previous) => {
      const blob = await this.timedRequest("/" + id + "/" + path, {}, 30000,
        "Das Bild konnte nicht rechtzeitig geladen werden.", response => response.blob());
      if (!target.isConnected) return;
      const url = URL.createObjectURL(blob);
      if (previous) {
        URL.revokeObjectURL(previous);
        this.urls = this.urls.filter(item => item !== previous);
      }
      this.urls.push(url);
      target.src = url;
      return url;
    };
    const prepare = async (options) => {
      cover.busy = true;
      showButtons();
      feedback.textContent = "Bild wird aufbereitet …";
      try {
        const result = await this.timedRequest("/" + id + "/titelbild", options, 60000,
          "Das Bild wurde nicht rechtzeitig aufbereitet.");
        previewURL = await loadImage(preview, result.titelbild, previewURL);
        // The draft was closed meanwhile, so nobody chose this cover.
        if (!preview.isConnected) return;
        preview.hidden = false;
        base.hidden = false;
        cover.token = result.titelbild;
        cover.selected = true;
        baseToken = cover.token;
        comparison.hidden = true;
        cover.pending = false;
        cover.markDirty();
        feedback.textContent = result.hinweis || "Aufbereitetes Bild ausgewählt.";
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        cover.busy = false;
        showButtons();
      }
    };
    const preparePage = () => prepare({
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({seite: select.value, ecken: corners, drehung: rotation}),
    });
    const setPage = async (initial) => {
      cover.busy = true;
      showButtons();
      selecting = false;
      editor.style.cursor = "";
      const goodPoint = point => Array.isArray(point) && point.length === 2 &&
        point.every(value => Number.isFinite(value) && value >= 0 && value <= 1);
      const proposed = [suggestion?.oben_links, suggestion?.oben_rechts, suggestion?.unten_rechts, suggestion?.unten_links];
      const hasSuggestion = pages[suggestion?.seite - 1] === select.value && proposed.every(goodPoint);
      corners = hasSuggestion ? proposed : fullFrame;
      rotation = hasSuggestion && [0, 90, 180, 270].includes(suggestion.drehung) ? suggestion.drehung : 0;
      const prepareSuggestion = initial && !hasSavedChoice && hasSuggestion;
      // Mark the cover before loading the page so an import cannot overtake it.
      if (prepareSuggestion) cover.pending = true;
      try {
        photo.removeAttribute("src");
        originalURL = await loadImage(photo, select.value + "-vorschau", originalURL);
        showCorners();
        if (prepareSuggestion) {
          await preparePage();
          if (!cover.token) cover.pending = false;
        } else if (initial && !cover.token) {
          feedback.textContent = "Wenn ein Gerichtsfoto vorhanden ist, markiere seine vier Ecken.";
        } else if (!initial) {
          feedback.textContent = "Markiere die vier Ecken auf dieser Seite und bereite das Bild auf.";
        }
      } catch (error) {
        if (prepareSuggestion) cover.pending = false;
        feedback.textContent = error.message;
      } finally {
        cover.busy = false;
        showButtons();
      }
    };
    choose.onclick = () => {
      cover.token = editedToken;
      cover.selected = true;
      cover.markDirty();
      feedback.textContent = "Studiofassung als Titelbild ausgewählt.";
      showButtons();
    };
    originalChoice.onclick = () => {
      cover.token = baseToken;
      cover.selected = true;
      cover.markDirty();
      feedback.textContent = "Bisheriger Ausschnitt ausgewählt.";
      showButtons();
    };
    retouch.onclick = async () => {
      cover.busy = true;
      showButtons();
      feedback.textContent = "Codex erstellt eine Studiofassung des Gerichts …";
      const path = "/" + id + "/studio-" + baseToken;
      try {
        let result = await (await this.request(path, {method: "POST"})).json();
        const deadline = Date.now() + 610000;
        while (result.status === "wartet" || result.status === "liest") {
          feedback.textContent = result.status === "wartet" ? "Studioauftrag wartet auf CodexInHA …" :
            "Codex erstellt die Studiofassung …";
          if (Date.now() >= deadline) throw new Error("Die Studiofassung hat das Zeitlimit erreicht.");
          await new Promise(resolve => setTimeout(resolve, 2500));
          if (!retouch.isConnected) return;
          result = await (await this.request(path)).json();
        }
        if (result.status !== "fertig") throw new Error(result.meldung || "Studiofassung fehlgeschlagen.");
        editedURL = await loadImage(edited, result.titelbild, editedURL);
        editedToken = result.titelbild;
        comparison.hidden = false;
        feedback.textContent = "Vergleiche beide Fassungen und wähle das Titelbild.";
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        cover.busy = false;
        showButtons();
      }
    };
    select.onchange = () => setPage(false);
    adjust.onclick = () => {
      corners = [];
      selecting = true;
      cover.pending = true;
      editor.style.cursor = "crosshair";
      feedback.textContent = "Erste Ecke markieren · oben links";
      showCorners();
      showButtons();
    };
    editor.onclick = (event) => {
      if (!selecting || cover.busy) return;
      const rect = photo.getBoundingClientRect();
      corners.push([(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height]
        .map(value => Math.max(0, Math.min(1, value))));
      selecting = corners.length < 4;
      feedback.textContent = selecting ? "Nächste Ecke markieren · " + cornerNames[corners.length] :
        "Ausschnitt gewählt. Bereite das Bild für die Vorschau auf.";
      if (!selecting) editor.style.cursor = "";
      showCorners();
      showButtons();
    };
    rotate.onclick = () => {
      rotation = (rotation + 90) % 360;
      cover.pending = true;
      preparePage();
    };
    apply.onclick = () => {
      cover.pending = true;
      preparePage();
    };
    remove.onclick = () => {
      selecting = false;
      editor.style.cursor = "";
      preview.hidden = true;
      base.hidden = true;
      cover.token = null;
      cover.selected = true;
      baseToken = null;
      comparison.hidden = true;
      cover.pending = false;
      cover.markDirty();
      feedback.textContent = "Kein Titelbild ausgewählt.";
      showButtons();
    };
    separate.onchange = async () => {
      const [file] = separate.files;
      if (!file) return;
      const previouslyPending = cover.pending;
      cover.busy = true;
      cover.pending = true;
      showButtons();
      try {
        const body = new FormData();
        try {
          body.append("foto", await this.preparePhoto(file), "gerichtsfoto.jpg");
        } catch (error) {
          cover.pending = previouslyPending;
          throw error;
        }
        await prepare({method: "POST", body});
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        separate.value = "";
        cover.busy = false;
        showButtons();
      }
    };
    cover.busy = true;
    showButtons();
    if (cover.token) {
      try {
        previewURL = await loadImage(preview, cover.token, previewURL);
        baseToken = cover.token;
        preview.hidden = false;
        base.hidden = false;
      } catch (error) {
        feedback.textContent = error.message;
      }
    }
    await setPage(true);
  }

  showMatch(node, item) {
    const alias = item.mealie_originalname;
    if (item.mealie_status === "katalog_fehlt") {
      node.textContent = "Mealie-Zutatenliste fehlt oder ist derzeit nicht lesbar.";
      return;
    }
    node.textContent = item.mealie_food_id
      ? "Mealie verknüpft" + (alias && alias !== item.name ? " · erkannt als „" + alias + "“" : "")
      : item.mealie_status === "mehrdeutig" ? "Mealie-Zuordnung mehrdeutig"
      : item.mealie_status === "auswahl_fehlt" ? "Gewählte Mealie-Zutat fehlt. Bitte Auswahl aktualisieren."
      : "Keine eindeutige Mealie-Zuordnung";
  }
}

if (!customElements.get("rezeptimport-panel")) {
  customElements.define("rezeptimport-panel", RezeptimportPanel);
}
