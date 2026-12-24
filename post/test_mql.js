// node post/test_mql.js [post.cps]
// Runs post/mql.cps with a minimal stand-in for Fusion's post engine. With a .cps file as argument the
// block is appended to that post, as in real use, and must still load and replace its coolant functions.
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const block = fs.readFileSync(path.join(__dirname, "mql.cps"), "utf8");
const base = process.argv[2] ? fs.readFileSync(process.argv[2], "utf8")
  : "properties = {}; var forceCoolant = false; var currentCoolantMode = 0;";

const out = [], op = {id: 0, volume: 0};
const anything = new Proxy(function () {}, {get: (t, k) => (k === Symbol.toPrimitive ? () => 0 : anything), apply: () => anything, construct: () => anything});
const engine = {
  properties: {}, console, forceCoolant: false,
  COOLANT_OFF: 0, COOLANT_FLOOD: 1, COOLANT_MIST: 2, COOLANT_AIR: 6, COOLANT_FLOOD_MIST: 8, COOLANT_THROUGH_TOOL: 3,
  localize: s => s, error: s => { throw new Error(s); },
  onUnsupportedCoolant: c => out.push("unsupported " + c),
  createFormat: f => ({format: v => (f.prefix || "") + Number(v.toFixed(f.decimals || 0)), getResultingValue: v => v}),
  getProperty: (name, id) => (name === "mqlVolume" ? op.volume : ctx.properties[name].value),
};
const ctx = vm.createContext(new Proxy(engine, {
  has: () => true,
  get: (t, k) => (k in t ? t[k] : k in globalThis ? globalThis[k] : anything),
}));
vm.runInContext(base + "\n" + block, ctx);
vm.runInContext("isProbeOperation = function () { return false; }; writeBlock = function (s) { out(s); };", Object.assign(ctx, {out: s => out.push(s)}));
engine.currentSection = {getId: () => op.id};

const run = (coolant, volume = 0) => { op.volume = volume; out.length = 0; ctx.setCoolant(coolant); return out.join("|"); };
assert.equal(run(ctx.COOLANT_OFF), "", "off at the start needs no code");
assert.equal(run(ctx.COOLANT_MIST), "M88 P50", "default volume");
assert.equal(run(ctx.COOLANT_FLOOD), "", "same volume again");
assert.equal(run(ctx.COOLANT_FLOOD, 80), "M88 P80", "volume of the operation");
assert.equal(run(ctx.COOLANT_FLOOD, 12.5), "M88 P12.5", "changed without switching off");
assert.equal(run(ctx.COOLANT_AIR, 80), "M88 P0", "air only");
assert.equal(run(ctx.COOLANT_THROUGH_TOOL), "unsupported 3|M89", "unsupported coolant is reported and off");
assert.equal(run(ctx.COOLANT_OFF), "", "still off");
engine.forceCoolant = true;
assert.equal(run(ctx.COOLANT_OFF), "M89", "forced after a tool change");
assert.throws(() => run(ctx.COOLANT_FLOOD, 500), /at most 175/);
console.log("post/mql.cps ok" + (process.argv[2] ? " appended to " + path.basename(process.argv[2]) : ""));
