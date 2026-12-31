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

test("a thumbnail's board is cleared, also when it is not square, and grey art stays", () => {
  const window = {};
  vm.runInNewContext(read("thumbnail.js"), { window });
  const { clearBoard } = window.UassetThumbnail;
  for (const [w, h] of [[256, 256], [256, 233], [204, 228], [256, 62], [97, 116]]) {
    const px = new Uint8ClampedArray(w * h * 4).fill(255), art = [];
    // how much of a pixel lies in light fields, one side at a time: 1 = light, 0 = dark, between = both
    const light = (i, size) => {
      const from = (i * 16) / size, to = ((i + 1) * 16) / size, cut = Math.min(to, Math.floor(from) + 1);
      return (((Math.floor(from) & 1) ^ 1) * (cut - from) + (Math.floor(from) & 1) * (to - cut)) / (to - from);
    };
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const o = (y * w + x) * 4, a = light(x, w), b = light(y, h);
      const noise = ((x * 31 + y * 17) % 9) - 4; // most thumbnails are JPEGs
      px.fill(Math.round(64 + 64 * (a * b + (1 - a) * (1 - b))) + noise, o, o + 3);
      if (x > w / 3 && x < w / 2) { px.fill(98, o, o + 3); art.push(o); } // mid grey, between the board's two greys
      if (x >= w / 2 && x < (w * 2) / 3) { px.set([230, 40, 40], o); art.push(o); }
      // art shaded through all greys, which comes close to the board's in places, in a black outline
      const inArt = Math.min(x - (w * 2) / 3, (w * 5) / 6 - x);
      if (inArt >= 0) { px.fill(inArt < 3 ? 5 : 20 + ((x * 5 + y * 3) % 180), o, o + 3); art.push(o); }
    }
    assert.equal(clearBoard(px, w, h), true, `${w}x${h}`);
    const kept = new Set(art);
    let left = 0, lost = 0;
    for (let o = 0; o < px.length; o += 4) {
      if (kept.has(o)) lost += px[o + 3] < 255; else left += px[o + 3] > 0;
    }
    assert.equal(left, 0, `${w}x${h}: board left`);
    assert.ok(lost <= art.length / 100, `${w}x${h}: ${lost} of ${art.length} pixels of the art lost`); // where it touches the board
  }
  // pictures without a board stay as they are: one flat grey, and art that has both greys all over
  for (const grey of [() => 128, (o) => (((o >> 2) * 7919) % 13 < 6 ? 128 : 64)]) {
    const px = new Uint8ClampedArray(64 * 64 * 4).map((_, o) => grey(o)), before = px.slice();
    assert.equal(clearBoard(px, 64, 64), false);
    assert.deepEqual(px, before);
  }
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
