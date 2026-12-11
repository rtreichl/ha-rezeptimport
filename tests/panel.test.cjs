const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

test("duplicate unit labels remain separately selectable by ID", () => {
  let panel;
  vm.runInNewContext(fs.readFileSync("custom_components/rezeptimport/panel.js", "utf8"), {
    HTMLElement: class {},
    Option: class { constructor(text, value) { Object.assign(this, {text, value}); } },
    customElements: {get: () => undefined, define: (_name, component) => { panel = component.prototype; }},
  });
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
