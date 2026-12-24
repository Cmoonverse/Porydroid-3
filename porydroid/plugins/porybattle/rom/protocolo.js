"use strict";
// Protocolo JSON de PoryBattle-ROM, independiente del transporte.
// handler(requestObject) -> Promise<responseObject>. El transporte (stdin/stdout, WebSocket...) solo mueve objetos.
//   petición:  { id, method, params }
//   respuesta: { id, ok: true, result }  |  { id, ok: false, error: { type, message, ctx? } }
// Tipos de error: "UnsupportedAction" y "Error" (los del conductor), más "ProtocolError" (petición mal formada,
// método desconocido, llamada antes de init) que nunca vienen del emulador.
const path = require("path");

const METHODS = ["init", "start", "state", "framebuffer", "set_keys", "run_frames", "legal_actions", "unsupported_actions", "apply", "apply_turn", "log", "replay", "close", "ping"];

function errorOf(e) {
  const type = e && e.name === "UnsupportedAction" ? "UnsupportedAction" : (e && e.name === "ProtocolError" ? "ProtocolError" : "Error");
  const out = { type, message: String((e && e.message) || e) };
  if (e && e.ctx) out.ctx = e.ctx;
  return out;
}
class ProtocolError extends Error { constructor(m) { super(m); this.name = "ProtocolError"; } }

// opts: { fake: bool, driverPath: ruta a driver.js (modo real) }
function createHandler(opts = {}) {
  let lib = null, loadedSim = null, battle = null, closed = false;
  let inputLog = [];
  const fakeOnly = {
    _sleep: async p => { await new Promise(r => setTimeout(r, (p && p.ms) || 0)); return { slept: (p && p.ms) || 0 }; },
    _crash: () => process.exit(3),
    _garbage: p => { opts.rawWrite && opts.rawWrite("esto no es json\n"); return { garbage: true }; },
    _big: p => ({ text: "x".repeat((p && p.bytes) || 1000000) }),
    _now: () => ({ now: Date.now(), iso: new Date().toISOString() }),
    _pid: () => ({ pid: process.pid }),
    _hang: () => new Promise(() => {}),
  };
  // El conductor (≥1.1) congela el reloj por su cuenta. El parámetro `clock` de init se acepta e ignora
  // por compatibilidad con clientes antiguos; ya no se congela Date aquí.
  async function dispatch(method, p) {
    if (method === "ping") return { pong: true, pid: process.pid, fake: !!opts.fake };
    if (method === "close") { closed = true; return { closed: true }; }
    if (method === "init") {
      if (battle) throw new ProtocolError("init ya se hizo en este proceso");
      const rom = p.rom, sim = p.sim || process.env.TRE_SIM;
      // p.clock se ignora (compatibilidad): el determinismo lo garantiza el conductor
      if (!opts.fake) {
        if (!rom) throw new Error("init: falta rom");
        if (!sim) throw new Error("init: falta sim (carpeta simulador-tre/)");
        process.env.TRE_SIM = sim;                      // driver.js lee TRE_SIM al cargarse: debe fijarse antes del require
        lib = require(opts.driverPath);
      } else lib = require("./fake_driver.js");
      loadedSim = sim || null;
      battle = await lib.RomBattle.create(rom || "fake.gba");
      return { driver_api: lib.DRIVER_API || (opts.fake ? "fake" : null), fake: !!opts.fake, pid: process.pid, clock: null };
    }
    if (opts.fake && fakeOnly[method]) return fakeOnly[method](p);
    if (!battle) throw new ProtocolError("llamada antes de init: " + method);
    switch (method) {
      case "start": {
        if (!p || !Array.isArray(p.player) || !Array.isArray(p.enemy)) throw new Error("start: player y enemy deben ser listas de specs");
        const keys = ["hp", "atk", "def", "spa", "spd", "spe"];
        const clampPlayer = (team) => (team || []).map((mon) => {
          const source = mon && mon.evs ? mon.evs : {};
          const evs = {};
          for (const key of keys) evs[key] = Math.min(252, Math.max(0, Number(source[key] || 0) | 0));
          let remaining = 510;
          for (const key of keys) {
            const value = Math.min(evs[key], remaining);
            evs[key] = value;
            remaining -= value;
          }
          return { ...mon, evs };
        });
        const player = clampPlayer(p.player);
        let enemy = p.enemy;
        if (!opts.fake) {
          const evmod = require(path.resolve(__dirname, "../node_extensions/evs_over_510.js"));
          const species = battle.e && battle.e.catalog ? battle.e.catalog.species : [];
          const baseStatsBySpeciesId = new Map((species || []).map((row) => [row.id, row.baseStats || {}]));
          enemy = evmod.prepareTeam(enemy, baseStatsBySpeciesId);
          if (!battle._porydroidEvsInstalled) {
            evmod.installEvsOver510(battle);
            battle._porydroidEvsInstalled = true;
          }
        }
        const phase = battle.start(player, enemy, p.difficulty || "normal", p.idleFrames || 0, !!p.double);
        return { phase };
      }
      case "state": return battle.state();
      case "framebuffer": {
        if (!battle.e || typeof battle.e.run !== "function" || typeof battle.e.framebuffer !== "function") {
          throw new Error("framebuffer: el conductor no expone pantalla");
        }
        battle.e.run(1, true);
        return { width: 240, height: 160, rgba: Buffer.from(battle.e.framebuffer()).toString("base64") };
      }
      case "set_keys": {
        if (!battle.e || typeof battle.e.setKeys !== "function") throw new Error("set_keys: el emulador no expone entrada");
        const mask = Math.max(0, Math.min(0xffff, Number(p.mask || 0) | 0));
        battle.e.setKeys(mask);
        inputLog.push({ frame: battle.frames || 0, mask });
        if (inputLog.length > 100000) inputLog.shift();
        return { ok: true, mask };
      }
      case "run_frames": {
        if (!battle.e || typeof battle.e.run !== "function" || typeof battle.e.framebuffer !== "function") {
          throw new Error("run_frames: el emulador no expone ejecución");
        }
        const frames = Math.max(1, Math.min(120, Number(p.frames || 1) | 0));
        battle.e.run(frames, true);
        battle.frames = (Number.isFinite(Number(battle.frames)) ? Number(battle.frames) : 0) + frames;
        return {
          width: 240,
          height: 160,
          rgba: Buffer.from(battle.e.framebuffer()).toString("base64"),
          state: battle.state ? battle.state() : null,
        };
      }
      case "legal_actions": return battle.legalActions();
      case "unsupported_actions": return battle.unsupportedActions();
      case "apply": if (!p || !p.action) throw new Error("apply: falta action"); return battle.apply(p.action);
      case "apply_turn": if (!p || !Array.isArray(p.actions)) throw new Error("apply_turn: falta actions (lista)"); return battle.applyTurn(p.actions);
      case "log": {
        const log = battle.log();
        return { ...log, input: inputLog };
      }
      case "replay": if (!p || !p.log) throw new Error("replay: falta log"); return battle.replay(p.log);
    }
  }
  async function handle(req) {
    if (!req || typeof req !== "object" || Array.isArray(req)) return { id: null, ok: false, error: { type: "ProtocolError", message: "la petición debe ser un objeto JSON" } };
    const id = req.id === undefined ? null : req.id;
    if (typeof req.method !== "string") return { id, ok: false, error: { type: "ProtocolError", message: "falta method" } };
    if (!METHODS.includes(req.method) && !(opts.fake && req.method.startsWith("_"))) return { id, ok: false, error: { type: "ProtocolError", message: "método desconocido: " + req.method } };
    if (closed) return { id, ok: false, error: { type: "ProtocolError", message: "el proceso está cerrándose" } };
    try {
      const result = await dispatch(req.method, req.params || {});
      return { id, ok: true, result };
    } catch (e) {
      return { id, ok: false, error: errorOf(e) };
    }
  }
  return { handle, isClosed: () => closed };
}

module.exports = { createHandler, ProtocolError, METHODS };
