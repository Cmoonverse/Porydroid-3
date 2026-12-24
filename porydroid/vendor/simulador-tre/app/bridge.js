/* Capa JS sobre el módulo WASM (núcleo mGBA + Battle Bridge en C).
 * Compartida por la app de escritorio, la versión móvil y los tests de Node. */
(function (root) {
  "use strict";
  const SPEC_SIZE = 80;
  const KEYS = { B: 0, SELECT: 2, START: 3, UP: 4, DOWN: 5, LEFT: 6, RIGHT: 7, A: 8, L: 10, R: 11 };
  const DIFFICULTIES = ["facil", "normal", "dificil", "competitivo", "imposible"];
  const NATURES = ["Fuerte", "Huraña", "Audaz", "Firme", "Pícara", "Osada", "Dócil", "Plácida",
    "Agitada", "Floja", "Miedosa", "Activa", "Seria", "Alegre", "Ingenua", "Modesta", "Afable",
    "Mansa", "Tímida", "Alocada", "Serena", "Amable", "Grosera", "Cauta", "Rara"];
  const NATURES_EN = ["hardy", "lonely", "brave", "adamant", "naughty", "bold", "docile", "relaxed",
    "impish", "lax", "timid", "hasty", "serious", "jolly", "naive", "modest", "mild", "quiet",
    "bashful", "rash", "calm", "gentle", "sassy", "careful", "quirky"];
  const STATS = ["hp", "atk", "def", "spe", "spa", "spd"];

  function norm(s) {
    return String(s).normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]/g, "");
  }

  class Engine {
    static async create(factory, romBytes) {
      const M = await factory();
      const e = new Engine(M);
      e.romPtr = M._malloc(romBytes.length);
      M.HEAPU8.set(romBytes, e.romPtr);
      const r = M._host_init(e.romPtr, romBytes.length);
      if (r === 0) throw new Error("La ROM no es Pokémon TRE ES 3.1 (SHA-1 distinto)");
      if (r < 0) throw new Error("El núcleo mGBA no pudo cargar la ROM");
      if (M._host_spec_size() !== SPEC_SIZE) throw new Error("tb_spec no mide 80 bytes");
      if (!M._host_make_base()) throw new Error("No se pudo crear el estado base");
      e.catalog = e._json(M._host_catalog());
      e._index();
      return e;
    }
    constructor(M) { this.M = M; this.keys = 0; }

    _json(ptr) {
      const s = this.M.UTF8ToString(ptr);
      this.M._host_free(ptr);
      return JSON.parse(s);
    }
    _index() {
      const c = this.catalog;
      c.species = c.species.filter(s => s.name.trim() !== "");
      this.byId = { species: new Map(), moves: new Map(), items: new Map(), abilities: new Map() };
      this.byName = { species: new Map(), moves: new Map(), items: new Map(), abilities: new Map() };
      for (const k of Object.keys(this.byId)) {
        for (const x of c[k]) {
          this.byId[k].set(x.id, x);
          if (!this.byName[k].has(norm(x.name))) this.byName[k].set(norm(x.name), x);
        }
      }
    }
    find(kind, name) {
      const x = this.byName[kind].get(norm(name));
      if (!x) throw new Error(`${{ species: "Especie", moves: "Movimiento", items: "Objeto", abilities: "Habilidad" }[kind]} desconocido en la ROM: ${name}`);
      return x;
    }
    learnable(speciesId) {
      const s = this.byId.species.get(speciesId);
      return s ? [...new Set([...s.lvl, ...s.tm, ...s.egg])] : [];
    }

    _writeSpecs(team) {
      const M = this.M, ptr = M._malloc(SPEC_SIZE * Math.max(1, team.length));
      M.HEAPU8.fill(0, ptr, ptr + SPEC_SIZE * Math.max(1, team.length));
      const dv = new DataView(M.HEAPU8.buffer);
      team.forEach((m, i) => {
        const o = ptr + i * SPEC_SIZE;
        dv.setUint16(o, m.species, true);
        dv.setUint16(o + 2, m.level, true);
        dv.setUint16(o + 4, m.item || 0, true);
        for (let k = 0; k < 4; k++) dv.setUint16(o + 6 + 2 * k, (m.moves[k] || 0), true);
        dv.setUint8(o + 14, m.abilitySlot || 0);
        dv.setUint8(o + 15, m.nature || 0);
        dv.setUint8(o + 16, m.shiny ? 1 : 0);
        dv.setUint8(o + 17, { M: 1, F: 2 }[m.gender] || 0);
        STATS.forEach((s, k) => { dv.setUint8(o + 18 + k, m.ivs[s]); dv.setUint8(o + 24 + k, m.evs[s]); });
        dv.setUint16(o + 30, m.friendship == null ? 0xFFFF : m.friendship, true);
        dv.setUint8(o + 32, m.ppBonuses || 0);
        dv.setUint32(o + 36, (m.seed || 0) >>> 0, true);
        const nick = new TextEncoder().encode(m.nickname || "");
        if (nick.length > 39) throw new Error("Mote demasiado largo");
        M.HEAPU8.set(nick, o + 40);
      });
      return ptr;
    }
    validate(team, difficulty) {
      const p = this._writeSpecs(team);
      const r = this.M._host_validate(p, team.length, DIFFICULTIES.indexOf(difficulty));
      this.M._free(p);
      return r === 0 ? null : this.M.UTF8ToString(this.M._host_error());
    }
    start(player, enemy, difficulty, isDouble) {
      const p = this._writeSpecs(player), e = this._writeSpecs(enemy);
      const r = this.M._host_start(p, player.length, e, enemy.length, DIFFICULTIES.indexOf(difficulty), isDouble ? 1 : 0);
      this.M._free(p); this.M._free(e);
      if (r !== 0) throw new Error(this.M.UTF8ToString(this.M._host_error()));
      this.unlockGimmicks();
    }
    unlockGimmicks() {
      if (typeof this.M._host_unlock_gimmicks === "function") {
        this.M._host_unlock_gimmicks();
        return true;
      }
      return false;
    }
    setKeys(mask) { this.keys = mask; this.M._host_set_keys(mask); }
    run(frames, render) { this.M._host_run(frames, render ? 1 : 0); }
    framebuffer() { return new Uint8ClampedArray(this.M.HEAPU8.buffer, this.M._host_framebuffer(), 240 * 160 * 4); }
    outcome() { return this.M._host_outcome(); }
    summary() { return this._json(this.M._host_summary()); }
  }

  /* Plantilla de Pokémon para el editor */
  function newMon(speciesId) {
    return { species: speciesId, level: 50, item: 0, moves: [0, 0, 0, 0], abilitySlot: 0, nature: 12,
      shiny: false, gender: "", nickname: "", friendship: null, ppBonuses: 0, seed: 0,
      ivs: Object.fromEntries(STATS.map(s => [s, 31])), evs: Object.fromEntries(STATS.map(s => [s, 0])) };
  }

  /* Importador estilo Showdown (nombres en español tal como están en la ROM). */
  const STAT_ALIAS = { hp: "hp", ps: "hp", atk: "atk", at: "atk", def: "def", spa: "spa", spatk: "spa",
    ate: "spa", spd: "spd", spdef: "spd", dee: "spd", spe: "spe", vel: "spe" };
  function parseSpread(text, base) {
    const out = { ...base };
    for (const chunk of text.split("/")) {
      const parts = chunk.trim().split(/\s+/);
      if (parts.length >= 2 && STAT_ALIAS[norm(parts[1])]) out[STAT_ALIAS[norm(parts[1])]] = parseInt(parts[0], 10);
    }
    return out;
  }
  function natureIndex(name) {
    const n = norm(name);
    const i = NATURES.findIndex((x, k) => norm(x) === n || NATURES_EN[k] === n);
    if (i < 0) throw new Error("Naturaleza desconocida: " + name);
    return i;
  }
  function parseShowdown(text, engine) {
    const team = [];
    for (const block of text.trim().split(/\n\s*\n/)) {
      const lines = block.split("\n").map(l => l.trim()).filter(Boolean);
      if (!lines.length) continue;
      let head = lines[0], item = 0, gender = "", nickname = "", speciesName;
      if (head.includes(" @ ")) { const i = head.lastIndexOf(" @ "); item = engine.find("items", head.slice(i + 3)).id; head = head.slice(0, i); }
      for (const g of ["(M)", "(F)"]) if (head.endsWith(g)) { gender = g[1]; head = head.slice(0, -3).trim(); }
      const m = head.match(/^(.*)\((.*)\)$/);
      if (m) { nickname = m[1].trim(); speciesName = m[2].trim(); } else speciesName = head.trim();
      const mon = newMon(engine.find("species", speciesName).id);
      Object.assign(mon, { item, gender, nickname, seed: team.length, moves: [] });
      let ability = null;
      for (const ln of lines.slice(1)) {
        const low = ln.toLowerCase();
        if (ln.startsWith("-")) mon.moves.push(engine.find("moves", ln.slice(1).trim()).id);
        else if (/^(ability|habilidad):/.test(low)) ability = ln.split(":")[1].trim();
        else if (/^(level|nivel):/.test(low)) mon.level = parseInt(ln.split(":")[1], 10);
        else if (/^shiny:/.test(low)) mon.shiny = /yes|s[ií]/.test(low.split(":")[1]);
        else if (/^evs?:/.test(low)) mon.evs = parseSpread(ln.split(":")[1], mon.evs);
        else if (/^ivs?:/.test(low)) mon.ivs = parseSpread(ln.split(":")[1], mon.ivs);
        else if (/ nature$/.test(low)) mon.nature = natureIndex(ln.split(/\s+/)[0]);
        else if (/^naturaleza:/.test(low)) mon.nature = natureIndex(ln.split(":")[1].trim());
        else if (/^(happiness|amistad):/.test(low)) mon.friendship = parseInt(ln.split(":")[1], 10);
      }
      if (mon.moves.length > 4) throw new Error(`${speciesName}: más de 4 movimientos`);
      while (mon.moves.length < 4) mon.moves.push(0);
      if (ability) {
        const id = engine.find("abilities", ability).id;
        const slot = engine.byId.species.get(mon.species).abilities.indexOf(id);
        if (slot < 0) throw new Error(`${speciesName} no puede tener ${ability}`);
        mon.abilitySlot = slot;
      }
      team.push(mon);
    }
    if (team.length > 6) throw new Error("Máximo 6 Pokémon por equipo");
    return team;
  }
  function toShowdown(team, engine) {
    return team.map(m => {
      const sp = engine.byId.species.get(m.species);
      const head = (m.nickname ? `${m.nickname} (${sp.name})` : sp.name) + (m.gender ? ` (${m.gender})` : "")
        + (m.item ? ` @ ${engine.byId.items.get(m.item).name}` : "");
      const lines = [head, `Habilidad: ${engine.byId.abilities.get(sp.abilities[m.abilitySlot]).name}`, `Nivel: ${m.level}`];
      if (m.shiny) lines.push("Shiny: Sí");
      const evs = STATS.filter(s => m.evs[s]).map(s => `${m.evs[s]} ${{ hp: "HP", atk: "Atk", def: "Def", spa: "SpA", spd: "SpD", spe: "Spe" }[s]}`);
      if (evs.length) lines.push("EVs: " + evs.join(" / "));
      const ivs = STATS.filter(s => m.ivs[s] !== 31).map(s => `${m.ivs[s]} ${{ hp: "HP", atk: "Atk", def: "Def", spa: "SpA", spd: "SpD", spe: "Spe" }[s]}`);
      if (ivs.length) lines.push("IVs: " + ivs.join(" / "));
      lines.push(`Naturaleza: ${NATURES[m.nature]}`);
      for (const mv of m.moves) if (mv) lines.push("- " + engine.byId.moves.get(mv).name);
      return lines.join("\n");
    }).join("\n\n");
  }

  const api = { Engine, KEYS, DIFFICULTIES, NATURES, STATS, newMon, parseShowdown, toShowdown, norm };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.TRE = api;
})(typeof self !== "undefined" ? self : this);
