// node post/test_mql.js linuxcnc.cps
// Checks the coolant output of the groot post with post/linuxcnc-groot-mql.patch applied, with a minimal
// stand-in for Fusion's post engine. The post itself is Autodesk's and not in this repository.
const fs = require("fs"), vm = require("vm"), assert = require("assert");
if (!process.argv[2]) { console.error("usage: node post/test_mql.js linuxcnc.cps"); process.exit(2); }

const op = {id: 0, volume: 0};
let out = [];
const anything = new Proxy(function () {}, {get: (t, k) => (k === Symbol.toPrimitive ? () => 0 : anything), apply: () => anything, construct: () => anything});
const engine = {
  COOLANT_OFF: 0, COOLANT_FLOOD: 1, COOLANT_MIST: 2, COOLANT_THROUGH_TOOL: 3, COOLANT_AIR: 4, COOLANT_AIR_THROUGH_TOOL: 5,
  COOLANT_SUCTION: 6, COOLANT_FLOOD_MIST: 7, COOLANT_FLOOD_THROUGH_TOOL: 8,
  TOOL_PROBE: 99, tool: {type: 1}, localize: s => s, error: s => { throw new Error(s); }, validate: () => {},
  createFormat: f => ({format: v => (f.prefix || "") + Number(Number(v).toFixed(f.decimals || 0))}),
  getProperty: (p, id) => (p === "mqlVolume" ? op.volume : typeof p === "object" ? p.value : id), // else: the default
};
const ctx = vm.createContext(new Proxy(engine, {
  has: () => true,
  get: (t, k) => (k in t ? t[k] : k in globalThis ? globalThis[k] : anything),
}));
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
engine.writeStartBlocks = (required, code) => code();
engine.writeBlock = s => out.push(s);
engine.currentSection = {getId: () => op.id};

const run = (coolant, volume = 0) => { op.volume = volume; out = []; ctx.setCoolant(coolant); return out.join("|"); };
assert.equal(run(ctx.COOLANT_FLOOD), "M88 P340", "flood level");
assert.equal(run(ctx.COOLANT_FLOOD), "", "nothing new");
assert.equal(run(ctx.COOLANT_FLOOD, 60), "M88 P60", "volume of the operation, no M89 in between");
assert.equal(run(ctx.COOLANT_FLOOD), "M88 P340", "back to the level");
assert.equal(run(ctx.COOLANT_MIST), "M89|M88 P115", "mist level");
assert.equal(run(ctx.COOLANT_MIST, 12.5), "M88 P12.5");
assert.equal(run(ctx.COOLANT_AIR), "M89|M7", "air");
assert.equal(run(ctx.COOLANT_OFF), "M89");
assert.equal(run(ctx.COOLANT_SUCTION), "M171", "suction is untouched");
assert.equal(run(ctx.COOLANT_OFF), "M172");
assert.equal(run(ctx.COOLANT_FLOOD, 60), "M88 P60");
engine.forceCoolant = true; // after M0/M1
assert.equal(run(ctx.COOLANT_FLOOD, 60), "M88 P60", "repeated after a stop");
assert.throws(() => run(ctx.COOLANT_FLOOD, 900), /at most 800/);
console.log("coolant output ok");
