/* Interfaz del simulador (PC y móvil). Toda la lógica de inyección vive en el
 * Battle Bridge en C (tre_core.wasm); aquí solo hay UI, entrada y bucle de frames. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const TYPES = ["???", "Normal", "Lucha", "Volador", "Veneno", "Tierra", "Roca", "Bicho", "Fantasma", "Acero",
    "Misterio", "Fuego", "Agua", "Planta", "Eléctrico", "Psíquico", "Hielo", "Dragón", "Siniestro", "Hada", "Astral"];
  const CATS = ["Fís.", "Esp.", "Est."];
  const DIFF_INFO = {
    facil: "IA básica (evita movimientos ineficaces). Mochila con los mismos permisos que el juego, sin limitaciones.",
    normal: "IA estándar (evita fallos, prioriza KO, valora movimientos). Mochila deshabilitada.",
    dificil: "IA notablemente más fuerte (PS, 2HKO, cambios inteligentes). Mochila bloqueada.",
    competitivo: "IA competitiva y reglas Smogon [Gen 9] OU: Species, Nickname, OHKO, Evasion (movimientos, objetos, habilidades), Sleep Moves; prohibidos Moody, Arena Trap, Shadow Tag, King's Rock, Razor Fang, Baton Pass, Last Respects, Shed Tail, Tera Blast. Mochila bloqueada.",
    imposible: "IA al máximo (omnisciente + predicción de cambios y movimientos) con las mismas cláusulas Smogon. Mochila bloqueada.",
  };
  const KEYMAP = { ArrowUp: "UP", ArrowDown: "DOWN", ArrowLeft: "LEFT", ArrowRight: "RIGHT", x: "A", X: "A", z: "B", Z: "B", a: "L", A: "L", s: "R", S: "R" };
  const FRAME_MS = 1000 / 59.7275;

  let engine = null;
  const teams = { player: [], enemy: [] };
  let config = null, running = false, held = new Set(), raf = 0;

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* sin almacenamiento */ } },
  };
  function show(id) { for (const v of document.querySelectorAll(".view")) v.hidden = v.id !== id; }
  function status(t) { $("#status").textContent = t; }
  function msg(el, text, error) { el.textContent = text || ""; el.classList.toggle("error", !!error); }

  /* ---------- 1. carga de la ROM ---------- */
  $("#rom-input").addEventListener("change", async ev => {
    const f = ev.target.files[0];
    if (!f) return;
    msg($("#rom-msg"), "Comprobando SHA-1 y preparando el motor…");
    try {
      const bytes = new Uint8Array(await f.arrayBuffer());
      engine = await TRE.Engine.create(TRECore, bytes);
      initSetup();
      status("ROM verificada · " + engine.catalog.species.length + " especies");
      show("view-setup");
    } catch (e) {
      msg($("#rom-msg"), e.message, true);
    }
  });

  /* ---------- 2. teambuilder ---------- */
  function opt(value, text) { const o = document.createElement("option"); o.value = value; o.textContent = text; return o; }

  function initSetup() {
    const dlS = $("#dl-species"), dlI = $("#dl-items");
    dlS.replaceChildren(...engine.catalog.species.map(s => opt(s.name, `${s.name} · ${s.types.map(t => TYPES[t]).join("/")} · ${s.bs.reduce((a, b) => a + b, 0)}`)));
    dlI.replaceChildren(...engine.catalog.items.map(i => opt(i.name, "")));
    for (const side of ["player", "enemy"]) {
      const saved = store.get("tre-team-" + side);
      if (saved) { try { teams[side] = TRE.parseShowdown(saved, engine); } catch { teams[side] = []; } }
      if (!teams[side].length) teams[side] = [TRE.newMon(engine.catalog.species[0].id)];
      buildTeam(side);
    }
    $("#difficulty").value = store.get("tre-difficulty") || "normal";
    $("#format").value = store.get("tre-format") || "1";
    updateDiffInfo();
  }
  function updateDiffInfo() { $("#difficulty-info").textContent = DIFF_INFO[$("#difficulty").value]; }
  $("#difficulty").addEventListener("change", () => { updateDiffInfo(); store.set("tre-difficulty", $("#difficulty").value); });
  $("#format").addEventListener("change", () => store.set("tre-format", $("#format").value));

  function persist(side) { store.set("tre-team-" + side, TRE.toShowdown(teams[side], engine)); }

  function buildTeam(side) {
    const root = $(`.team[data-side=${side}]`);
    root.replaceChildren($("#tpl-team").content.cloneNode(true));
    $("h2", root).textContent = side === "player" ? "Tu equipo" : "Equipo rival (IA)";
    const io = $(".io", root), ta = $("textarea", root);
    $(".add", root).onclick = () => {
      if (teams[side].length >= 6) return msg($("#setup-msg"), "Máximo 6 Pokémon por equipo", true);
      const m = TRE.newMon(engine.catalog.species[0].id);
      m.seed = teams[side].length + (side === "enemy" ? 100 : 0);
      teams[side].push(m); renderMons(side);
    };
    $(".import", root).onclick = () => { io.hidden = false; ta.value = ""; ta.focus(); };
    $(".export", root).onclick = () => { io.hidden = false; ta.value = TRE.toShowdown(teams[side], engine); ta.select(); };
    $(".close", root).onclick = () => { io.hidden = true; };
    $(".apply", root).onclick = () => {
      try {
        const t = TRE.parseShowdown(ta.value, engine);
        if (!t.length) throw new Error("No hay ningún Pokémon en el texto");
        if (side === "enemy") t.forEach((m, i) => (m.seed = 100 + i));
        teams[side] = t; io.hidden = true; renderMons(side); msg($("#setup-msg"), "");
      } catch (e) { msg($("#setup-msg"), e.message, true); }
    };
    renderMons(side);
  }

  function renderMons(side) {
    const box = $(`.team[data-side=${side}] .mons`);
    box.replaceChildren(...teams[side].map((m, i) => monCard(side, m, i)));
    persist(side);
  }

  function monCard(side, m, idx) {
    const el = $("#tpl-mon").content.firstElementChild.cloneNode(true);
    const sp = () => engine.byId.species.get(m.species);
    const changed = () => persist(side);

    const inSpecies = $(".species", el);
    inSpecies.value = sp().name;
    inSpecies.onchange = () => {
      try { m.species = engine.find("species", inSpecies.value).id; m.abilitySlot = 0; m.moves = [0, 0, 0, 0]; renderMons(side); }
      catch (e) { msg($("#setup-msg"), e.message, true); inSpecies.value = sp().name; }
    };
    $(".remove", el).onclick = () => {
      if (teams[side].length === 1) return msg($("#setup-msg"), "Cada equipo necesita al menos 1 Pokémon", true);
      teams[side].splice(idx, 1); renderMons(side);
    };
    const bind = (sel, key, parse) => { const x = $(sel, el); x.value = m[key] ?? ""; x.onchange = () => { m[key] = parse(x); changed(); }; };
    bind(".nickname", "nickname", x => x.value.trim());
    bind(".level", "level", x => (x.value = Math.min(150, Math.max(1, parseInt(x.value, 10) || 1))) && +x.value);
    bind(".gender", "gender", x => x.value);
    const shiny = $(".shiny", el); shiny.checked = m.shiny; shiny.onchange = () => { m.shiny = shiny.checked; changed(); };

    const item = $(".item", el);
    item.value = m.item ? engine.byId.items.get(m.item).name : "";
    item.onchange = () => {
      if (!item.value.trim()) { m.item = 0; return changed(); }
      try { m.item = engine.find("items", item.value).id; changed(); }
      catch (e) { msg($("#setup-msg"), e.message, true); item.value = m.item ? engine.byId.items.get(m.item).name : ""; }
    };
    const ab = $(".ability", el);
    ab.replaceChildren(...sp().abilities.map((a, k) => opt(k, (k === 2 ? "(oculta) " : "") + (engine.byId.abilities.get(a)?.name || "—"))));
    ab.value = m.abilitySlot; ab.onchange = () => { m.abilitySlot = +ab.value; changed(); };
    const nat = $(".nature", el);
    nat.replaceChildren(...TRE.NATURES.map((n, k) => opt(k, n)));
    nat.value = m.nature; nat.onchange = () => { m.nature = +nat.value; changed(); };

    const legal = engine.learnable(m.species).map(id => engine.byId.moves.get(id)).filter(Boolean)
      .sort((a, b) => a.name.localeCompare(b.name, "es"));
    const legalSet = new Set(legal.map(x => x.id));
    const moves = $(".moves", el);
    for (let k = 0; k < 4; k++) {
      const s = document.createElement("select");
      s.append(opt(0, "— movimiento " + (k + 1) + " —"));
      const list = legal.slice();
      if (m.moves[k] && !legalSet.has(m.moves[k])) list.unshift(engine.byId.moves.get(m.moves[k]));
      for (const mv of list) s.append(opt(mv.id, `${mv.name} · ${TYPES[mv.type]} · ${CATS[mv.cat]}${mv.pow ? " " + mv.pow : ""}`));
      s.value = m.moves[k]; s.onchange = () => { m.moves[k] = +s.value; changed(); };
      moves.append(s);
    }

    const stats = $(".stats", el);
    stats.append(document.createElement("span"));
    for (const h of ["PS", "Atq", "Def", "Vel", "AtE", "DfE"]) { const t = document.createElement("span"); t.textContent = h; stats.append(t); }
    for (const kind of ["evs", "ivs"]) {
      const t = document.createElement("span"); t.textContent = kind.toUpperCase(); stats.append(t);
      for (const s of TRE.STATS) {
        const x = document.createElement("input");
        x.type = "number"; x.min = 0; x.max = kind === "evs" ? 252 : 31; x.value = m[kind][s];
        x.onchange = () => { m[kind][s] = Math.min(+x.max, Math.max(0, parseInt(x.value, 10) || 0)); x.value = m[kind][s]; changed(); };
        stats.append(x);
      }
    }
    return el;
  }

  /* ---------- 3. combate ---------- */
  const canvas = $("#screen"), ctx = canvas.getContext("2d");
  const image = ctx.createImageData(240, 160);

  function readConfig() {
    return { difficulty: $("#difficulty").value, isDouble: $("#format").value === "2",
      player: structuredClone(teams.player), enemy: structuredClone(teams.enemy) };
  }
  function startBattle(cfg) {
    const clean = t => t.map(m => ({ ...m, moves: m.moves.filter(Boolean) }));
    for (const [name, t] of [["Tu equipo", cfg.player], ["Equipo rival", cfg.enemy]]) {
      if (clean(t).some(m => !m.moves.length)) throw new Error(`${name}: cada Pokémon necesita al menos un movimiento`);
    }
    engine.start(clean(cfg.player), clean(cfg.enemy), cfg.difficulty, cfg.isDouble);
    config = cfg;
    $("#summary").hidden = true;
    show("view-battle");
    loop();
  }
  $("#btn-start").onclick = () => {
    try { msg($("#setup-msg"), ""); startBattle(readConfig()); }
    catch (e) { msg($("#setup-msg"), e.message, true); }
  };
  $("#btn-restart").onclick = () => { if (config) startBattle(config); };
  $("#btn-edit").onclick = () => { stop(); show("view-setup"); };

  function stop() { running = false; cancelAnimationFrame(raf); held.clear(); pushKeys(); }
  function loop() {
    stop();
    running = true;
    let last = performance.now(), acc = 0;
    const tick = now => {
      if (!running) return;
      acc += Math.min(now - last, 100);
      last = now;
      let n = 0;
      while (acc >= FRAME_MS) { acc -= FRAME_MS; n++; }
      n = Math.min(n, 4);
      if (n) {
        engine.run(n, true);
        image.data.set(engine.framebuffer());
        ctx.putImageData(image, 0, 0);
        if (engine.outcome()) return finish();
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
  }
  function finish() {
    running = false;
    const s = engine.summary();
    const name = id => engine.byId.species.get(id)?.name || "?";
    const list = arr => "<ul>" + arr.map(m => `<li class="${m.hp ? "" : "ko"}"><span>${name(m.species)}</span><span>${m.hp}/${m.maxHP} PS</span></li>`).join("") + "</ul>";
    const label = { victoria: "Victoria", derrota: "Derrota", empate: "Empate" }[s.outcome] || s.outcome;
    const box = $("#summary");
    box.innerHTML = `<h2 class="result-${s.outcome}">${label}</h2>
      <div class="sides"><div><h3>Tu equipo</h3>${list(s.jugador)}</div><div><h3>Rival</h3>${list(s.rival)}</div></div>
      <p class="hint">Dificultad: ${config.difficulty} · formato ${config.isDouble ? "2 vs 2" : "1 vs 1"}</p>`;
    box.hidden = false;
  }

  /* ---------- entrada: teclado y botonera táctil ---------- */
  function pushKeys() {
    if (!engine) return;
    let mask = 0;
    for (const k of held) mask |= 1 << TRE.KEYS[k];
    engine.setKeys(mask);
  }
  addEventListener("keydown", e => {
    const k = KEYMAP[e.key];
    if (!k || !running || e.target.matches("input, textarea, select")) return;
    e.preventDefault(); held.add(k); pushKeys();
  });
  addEventListener("keyup", e => { const k = KEYMAP[e.key]; if (k) { held.delete(k); pushKeys(); } });
  for (const b of document.querySelectorAll("#pad button")) {
    const k = b.dataset.key;
    const down = e => { e.preventDefault(); held.add(k); b.classList.add("on"); pushKeys(); };
    const up = e => { e.preventDefault(); held.delete(k); b.classList.remove("on"); pushKeys(); };
    b.addEventListener("pointerdown", down);
    for (const ev of ["pointerup", "pointercancel", "pointerleave"]) b.addEventListener(ev, up);
  }
  addEventListener("blur", () => { held.clear(); pushKeys(); });

  if ("serviceWorker" in navigator && location.protocol !== "file:") {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }
})();
