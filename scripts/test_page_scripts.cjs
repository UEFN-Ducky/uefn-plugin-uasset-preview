/* Small contracts of the page scripts: names, text from a file, damaged cues, heavy effects. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const read = (name) => fs.readFileSync(path.join(__dirname, "../ui", name), "utf8");
/* One function of a page script, by its first words, on its own. */
function pick(source, start, scope = {}) {
  const from = source.indexOf(start);
  assert.ok(from >= 0, start);
  let depth = 0, at = source.indexOf("{", from);
  do { if (source[at] === "{") depth++; if (source[at] === "}") depth--; at++; } while (depth);
  return vm.runInNewContext("(" + source.slice(from, at) + ")", scope);
}

test("a long name gets invisible places to wrap, not visible characters", () => {
  const soft = pick(read("umg/bindings.js"), "function soft(");
  assert.equal(soft("Card_1.OnButtonClicked"), "Card_1.\u200BOn\u200BButton\u200BClicked");
});

test("mesh details from a file are shown as text", () => {
  const html = read("asset.html"), box = {};
  const scope = { document: { getElementById: () => box }, escapeHtml: null, srgbHex: () => "#fff" };
  scope.escapeHtml = pick(html, "function escapeHtml(");
  const evil = "<img src=x onerror=alert(1)>";
  pick(html, "function renderMeshInfo(", scope)({
    info: { lods: evil, nanite: true, lod_for_collision: evil, uv_channels: evil, size_cm: [1, 2, 3] },
    slots: [{ slot: evil, material: evil, texture: evil, textured: true, why: evil }],
  });
  assert.ok(box.innerHTML.includes("&lt;img"));
  assert.ok(!box.innerHTML.includes("<img"));
});

function element() {
  const kids = [];
  return {
    style: {}, dataset: {}, clientWidth: 300, children: kids, textContent: "", classList: { toggle() {} },
    appendChild(k) { kids.push(k); this.textContent += k.textContent || ""; return k; },
    getContext: () => new Proxy({}, { get: () => () => ({ addColorStop() {} }), set: () => true }),
    set innerHTML(_v) { kids.length = 0; this.textContent = ""; },
  };
}

test("a sound cue that leads back into itself ends", () => {
  const window = { addEventListener() {}, AudioContext: function () { return { currentTime: 0, state: "running" }; } };
  const document = { createElement: element };
  vm.runInNewContext(read("sound.js"), { window, document, requestAnimationFrame: () => 1, cancelAnimationFrame() {} });
  const host = element();
  window.UassetSound.mount(host, { kind: "cue", first: "1", waves: {}, nodes: { 1: { op: "Mixer", children: ["1", "1"], p: {} } } });
  const started = Date.now();
  host.children[1].children[0].onclick();
  assert.ok(Date.now() - started < 1000);
});

test("an effect the PC can't keep up with stops itself", () => {
  let now = 0, next = null, told = 0;
  const window = { devicePixelRatio: 1 };
  vm.runInNewContext(read("niagara_sim.js"), {
    window, document: { createElement: element }, atob,
    performance: { now: () => (now += 200) }, // every look at the clock is 200 ms later
    requestAnimationFrame: (fn) => { next = fn; return 1; }, cancelAnimationFrame: () => { next = null; },
  });
  const sim = window.UassetNiagaraSim.create(element(), [], null, () => told++);
  sim.start();
  for (let i = 1; i <= 50 && next; i++) next(i * 1000);
  assert.equal(told, 1);
  assert.equal(next, null);
});
