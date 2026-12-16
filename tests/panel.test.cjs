const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

function loadPanel(globals = {}) {
  let panel;
  vm.runInNewContext(fs.readFileSync("custom_components/rezeptimport/panel.js", "utf8"), {
    HTMLElement: class {},
    Option: class { constructor(text, value) { Object.assign(this, {text, value}); } },
    customElements: {get: () => undefined, define: (_name, component) => { panel = component.prototype; }},
    ...globals,
  });
  return panel;
}

test("duplicate unit labels remain separately selectable by ID", () => {
  const panel = loadPanel();
  const units = [{name: "Milliliter", id: "first"}, {name: "milliliter", id: "second"}];
  const matches = panel.catalogMatch("Milliliter", units, [], entry => [entry.name]);
  assert.equal(matches.length, 2);
  const select = {parentElement: {}, replaceChildren(...options) { this.options = options; }};
  panel.showChoices(select, matches, "second");
  assert.equal(select.value, "second");
  assert.equal(select.options[1].value, "first");
  assert.equal(select.options[2].value, "second");
  assert.equal(select.parentElement.hidden, false);
});

test("saving preserves an undecided cover and allows explicit removal", () => {
  const panel = loadPanel();
  assert.equal(Object.keys(panel.coverSelection({selected: false, token: null})).length, 0);
  assert.equal(Object.keys(panel.coverSelection({selected: true, pending: true, token: "old"})).length, 0);
  assert.equal(panel.coverSelection({selected: true, token: "old"}).titelbild, "old");
  assert.equal(panel.coverSelection({selected: true, token: null}).titelbild, null);
});

test("only dirty drafts ask for confirmation before switching", () => {
  let confirmations = 0;
  const panel = loadPanel({window: {confirm: () => { confirmations++; return false; }}});
  assert.equal(panel.confirmDraftSwitch.call({dirty: false}), true);
  assert.equal(panel.confirmDraftSwitch.call({dirty: true}), false);
  assert.equal(confirmations, 1);
});

test("switching flushes pending edits and only asks on failure", async () => {
  const panel = loadPanel();
  let writes = 0;
  const state = {
    dirty: true,
    flushDraft: async () => ++writes === 1,
    confirmDraftSwitch: () => false,
  };
  assert.equal(await panel.saveBeforeSwitch.call(state), true);
  assert.equal(await panel.saveBeforeSwitch.call(state), false);
  assert.equal(writes, 2);
});

test("photo preparation caps the long edge and encodes a new JPEG", async () => {
  const image = {width: 2000, height: 4000, close() { this.closed = true; }};
  const canvas = {
    getContext: () => ({fillRect() {}, drawImage() {}}),
    toBlob(callback, mime) { callback({mime}); },
  };
  const panel = loadPanel({
    createImageBitmap: async (_photo, options) => {
      assert.equal(options.imageOrientation, "from-image");
      return image;
    },
    document: {createElement: tag => {
      assert.equal(tag, "canvas");
      return canvas;
    }},
  });
  assert.equal((await panel.preparePhoto({})).mime, "image/jpeg");
  assert.deepEqual([canvas.width, canvas.height], [1250, 2500]);
  assert.equal(image.closed, true);
});
