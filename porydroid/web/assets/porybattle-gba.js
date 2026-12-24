(function(){
  "strict";

  const app=document.getElementById("porybattle-gba-app");
  if(!app)return;

  const state={
    screen:"boot",
    menuIndex:0,
    catalog:null,
    battles:[],
    savePokemon:[],
    playerTeam:[],
    rivalTeam:[],
    selectedSlot:{player:0,rival:0},
    pcIndex:0,
    pcBox:0,
    pcFavoritesOnly:false,
    rivalBattleIndex:0,
    favorites:new Set(JSON.parse(localStorage.getItem("pb_favorites")||"[]")),
    settings:null,
    battleId:null,
    battleBusy:false,
    legalActions:[],
    battleActionIndex:0,
    heldBattleKeys:new Set(),
    battleFrameTimer:null,
    battleFrameRequest:null,
    battleFrameInFlight:false,
    battleEndTimer:null,
    battleEnding:false,
    battleKeyRequest:null,
    directEngine:null,
    directFrameRequest:null,
    directFrameInFlight:false,
    directRomBytes:null,
    directWasmBinary:null,
    battleSpeed:Math.max(1,Math.min(3,Number(localStorage.getItem("pb_battle_speed")||1))),
    romSourceCanvas:null,
    romSourceContext:null,
    romSourceImage:null,
    romDisplayImage:null
  };

  function esc(value){
    return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  }

  function pokemonShortName(value){
    const name=String(value||"").trim();
    if(!name||name.length<=12)return name;
    const compactName=name.replace(/[()[\],.!:]/g," ");
    const words=compactName
      .split(/[\s\-_/]+/)
      .filter(word=>word && !/^(de|del|la|las|el|los|the|of)$/i.test(word));
    if(words.length>1){
      return words.map(word=>word[0]).join("").toUpperCase();
    }
    return name.slice(0,11).replace(/\s+$/,"")+"…";
  }

  function spriteUrls(species){
    const name=typeof species==="string"?species:(species&&species.name)||"";
    if(typeof window.monMiniUrl==="function"){
      return {
        icon:window.monMiniUrl(name)||"",
        render:window.monRenderUrl(name)||window.monMiniUrl(name)||""
      };
    }
    const entry=(window.SPRITE_INDEX||{})[name.toLowerCase()];
    if(entry){
      return {
        icon:`/assets/icons/${entry.icon_index}.png`,
        render:`/assets/renders_front/${entry.sprite_index}.png`
      };
    }
    return {icon:"",render:""};
  }

  function speciesById(id){
    return state.catalog?.species?.find(row=>row.id===Number(id))||null;
  }


  function blankTeam(){
    return [null,null,null,null,null,null];
  }

  function randomTeamFromSave(){
    const pool=(state.savePokemon||[]).filter(mon=>{
      const speciesId=Number(mon?.spec?.species||mon?.species||0);
      return speciesId>0;
    });
    if(!pool.length)return blankTeam();
    const shuffled=[...pool];
    for(let i=shuffled.length-1;i>0;i--){
      const j=Math.floor(Math.random()*(i+1));
      [shuffled[i],shuffled[j]]=[shuffled[j],shuffled[i]];
    }
    return shuffled.slice(0,6).map((mon,index)=>{
      const spec={...mon.spec};
      const speciesId=Number(spec.species||mon.species||0);
      const row=speciesById(speciesId)||{name:mon.name||"Pokémon"};
      const moves=(mon.moves||[]).map(move=>typeof move==="object"?move.id:Number(move)).filter(Boolean);
      const abilitySlot=Number(mon.ability?.slot??spec.abilitySlot??0)||0;
      const seed=Date.now()+index*7919+Math.floor(Math.random()*100000);
      return {
        species:speciesId,name:mon.name||mon.nickname||row.name||"Pokémon",level:150,
        shiny:Boolean(mon.shiny),nature:mon.nature||"Seria",
        ability:abilitySlot,abilitySlot,item:mon.item?.id||spec.item||0,
        ivs:mon.ivs||spec.ivs||{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
        evs:mon.evs||spec.evs||{hp:0,atk:252,def:0,spa:252,spd:0,spe:252},
        moves:moves.length?moves.slice(0,4):[],
        seed
      };
    });
  }

  async function api(path,options){
    const response=await fetch(path,options);
    const text=await response.text();
    let data={};
    try{data=text?JSON.parse(text):{};}catch(_){throw new Error("Respuesta inválida del servidor");}
    if(!response.ok)throw new Error(data.error||"Error del servidor");
    return data;
  }

  function saveState(){
    localStorage.setItem("pb_favorites",JSON.stringify([...state.favorites]));
  }

  async function loadData(){
    try{
      if(typeof window.loadSpriteIndex==="function")await window.loadSpriteIndex();
      const [catalog,battles,settings,save]=await Promise.all([
        api("/api/porybattle/catalogs").catch(()=>null),
        api("/api/porybattle/battles").catch(()=>({battles:[]})),
        api("/api/porybattle/settings").catch(()=>null),
        api("/api/porybattle/save/specs").catch(()=>({pokemon:[]}))
      ]);
      state.catalog=catalog||{species:[],moves:[],abilities:[],items:[],natures:[]};
      state.battles=battles.battles||[];
      state.settings=settings||{language:"es",speed:"normal",idleFrames:0,animations:true,effects:true,scanlines:true,scale:"fit"};
      const configuredSpeed=String(state.settings?.speed||"");
      const speedMultiplier=configuredSpeed==="ultra"?3:configuredSpeed==="fast"?2:configuredSpeed==="normal"?1:Number(configuredSpeed||0);
      if([1,2,3].includes(speedMultiplier))state.battleSpeed=speedMultiplier;
      state.savePokemon=save.pokemon||[];
      if(!state.playerTeam.length)state.playerTeam=randomTeamFromSave();
      if(!state.rivalTeam.length)state.rivalTeam=blankTeam();
      if(!state.directRomBytes||!state.directWasmBinary){
        Promise.all([
          fetch("/api/porybattle/rom/file").then(r=>r.ok?r.arrayBuffer():null),
          fetch("/vendor/simulador-tre/app/tre_core.wasm").then(r=>r.ok?r.arrayBuffer():null)
        ]).then(([rom,wasm])=>{
          state.directRomBytes=rom||null;
          state.directWasmBinary=wasm||null;
        }).catch(()=>{});
      }
    }catch(error){
      state.catalog={species:[],moves:[],abilities:[],items:[],natures:[]};
      state.playerTeam=blankTeam();
      state.rivalTeam=blankTeam();
    }
  }

  function shellHtml(){
    return `<div class="pb-shell">
      <div class="pb-topline"><span class="pb-brand">PORYBATTLE</span><span class="pb-room" id="pb-room">TRE ES 3.1</span></div>
      <div class="pb-screen">
        <div class="pb-content"><div class="pb-stage" id="pb-stage"></div></div>
        <aside class="pb-hud" id="pb-hud">
          ${gamepadHtml()}
        </aside>
      </div>
    </div>`;
  }

  function gamepadHtml(){
    return `<div class="pb-hud-title">GAME PAD</div>
      <div class="pb-dpad">
        <button class="pb-gamebtn pb-up" data-pbkey="up" aria-label="Arriba">▲</button>
        <button class="pb-gamebtn pb-left" data-pbkey="left" aria-label="Izquierda">◀</button>
        <button class="pb-gamebtn pb-right" data-pbkey="right" aria-label="Derecha">▶</button>
        <button class="pb-gamebtn pb-down" data-pbkey="down" aria-label="Abajo">▼</button>
      </div>
      <div class="pb-face">
        <button class="pb-gamebtn pb-l" data-pbkey="l" aria-label="L">L</button>
        <button class="pb-gamebtn pb-r" data-pbkey="gimmick" aria-label="Gimmick">R</button>
        <button class="pb-gamebtn pb-a" data-pbkey="a" aria-label="A">A</button>
        <button class="pb-gamebtn pb-b" data-pbkey="b" aria-label="B">B</button>
      </div>
      <div class="pb-small"><button class="pb-gamebtn" data-pbkey="select">SELECT</button><button class="pb-gamebtn" data-pbkey="start">START</button></div>`;
  }

  function bootHtml(){
    return `<div class="pb-boot" id="pb-boot">
      <div class="pb-boot-logo">PORYBATTLE</div>
      <div class="pb-boot-bar"><i></i></div>
    </div>`;
  }

  function startBoot(){
    state.screen="menu";
    const stage=document.getElementById("pb-stage");
    if(!stage)return;
    render();
  }

  function mount(){
    app.innerHTML=shellHtml();
    document.body.classList.add("pb-mode");
    bindGamepad();
    startBoot();
  }

  window.startPoryBattleBoot=startBoot;

  function render(){
    const stage=document.getElementById("pb-stage");
    if(!stage)return;
    document.getElementById("pb-room").textContent={
      menu:"TRE ES 3.1",player:"MI EQUIPO",rival:"EQUIPO RIVAL",
      pc:"PC / POKÉMON",settings:"AJUSTES",battle:"BATALLA"
    }[state.screen]||"PORYBATTLE";

    if(state.screen==="menu")stage.innerHTML=menuHtml();
    if(state.screen==="player"||state.screen==="rival")stage.innerHTML=teamHtml(state.screen);
    if(state.screen==="pc")stage.innerHTML=pcHtml();
    if(state.screen==="settings")stage.innerHTML=settingsHtml();
    if(state.screen==="battle")stage.innerHTML=battleHtml();
  }

  function menuHtml(){
    const cards=[
      ["rival","⚔","EQUIPO RIVAL","Combates TRE o rival personalizado"],
      ["pc","▦","POKÉMON DEL PC","Pokémon reales del SAVE"],
      ["player","★","MI EQUIPO","Equipo azul configurable"],
    ];
    return `<div class="pb-menu"><div class="pb-menu-title">SELECCIONA UNA OPCIÓN</div>
      <div class="pb-menu-grid">${cards.map((card,i)=>`<button class="pb-menu-card ${i===state.menuIndex?"selected":""}" data-screen="${card[0]}">
        <span class="pb-icon">${card[1]}</span><b>${card[2]}</b><span>${card[3]}</span></button>`).join("")}</div></div>`;
  }

  function teamHtml(side){
    const isRival=side==="rival";
    const team=isRival?state.rivalTeam:state.playerTeam;
    const selected=state.selectedSlot[side]||0;
    const mon=team[selected];
    const slots=team.map((item,index)=>{
      const species=item?speciesById(item.species)||item:null;
      const urls=species?spriteUrls(species):{icon:""};
      const fullName=item?(item.name||species?.name||"Pokémon"):"Vacío";
      const shortName=pokemonShortName(fullName);
      return `<button class="pb-team-slot ${isRival?"rival":""} ${selected===index?"selected":""}" data-slot="${index}">
        ${urls.icon?`<img src="${urls.icon}" alt="">`:"<span>—</span>"}
        <div><strong title="${esc(fullName)}">${esc(shortName)}</strong><small>${item?"Nv. "+item.level:"Selecciona"}</small></div>
        ${item&&state.favorites.has(item.species)?'<span class="pb-team-star">★</span>':"<span></span>"}
      </button>`;
    }).join("");

    const speciesOptions=(state.catalog?.species||[]).map(row=>`<option value="${row.id}" ${(mon&&mon.species===row.id)?"selected":""}>${esc(row.name)}</option>`).join("");
    const moveOptions=(state.catalog?.moves||[]).map(row=>`<option value="${row.id}">${esc(row.name)}</option>`).join("");
    const itemOptions=(state.catalog?.items||[]).map(row=>`<option value="${row.id}" ${mon&&mon.item===row.id?"selected":""}>${esc(row.name)}</option>`).join("");
    const natureOptions=(state.catalog?.natures||[]).map(row=>`<option value="${esc(row.name)}" ${mon&&mon.nature===row.name?"selected":""}>${esc(row.name)}</option>`).join("");
    const moves=mon?.moves||[];
    const ivs=mon?.ivs||{};
    const evs=mon?.evs||{};
    const species=mon?speciesById(mon.species):null;
    const abilityRows=(species?.abilities||[]).map((id,index)=>{
      const ability=(state.catalog?.abilities||[]).find(row=>row.id===Number(id));
      return ability?{id,index,name:ability.name}:null;
    }).filter(Boolean);
    const currentAbilitySlot=Number(mon?.ability??mon?.abilitySlot??0)||0;
    const currentAbility=abilityRows.find(row=>row.index===currentAbilitySlot)?.name
      || abilityRows[0]?.name
      || "Sin habilidad";

    return `<div class="pb-window"><div class="pb-window-head"><h2>${isRival?"EQUIPO RIVAL":"MI EQUIPO"}</h2><button class="pb-back" data-back>B / ATRÁS</button></div>
      <div class="pb-team-layout"><div class="pb-team-slots">${slots}</div>
      <div class="pb-editor">
        ${isRival?`<div class="pb-actions"><button class="pb-primary rival" data-pb-rival-dex>DEX DE COMBATES TRE</button><button class="pb-primary rival" data-pb-rival-clear>VACÍO</button></div>`:""}
        ${mon?`<div class="pb-editor-grid">
          <label><span>Pokémon</span><div class="pb-picker-row"><select class="pb-dialog-select" data-field="species" data-pb-select-title="Pokémon">${speciesOptions}</select><span class="pb-picker-current" title="${esc(mon.name||speciesById(mon.species)?.name||"Seleccionar")}">${esc(pokemonShortName(mon.name||speciesById(mon.species)?.name||"Seleccionar"))}</span><button type="button" class="pb-picker-open" data-pb-picker data-picker-title="Pokémon" aria-label="Buscar Pokémon">▾</button></div></label>
          <label>Nivel<input data-field="level" type="number" min="1" max="150" value="${mon.level||50}"></label>
          <label><span>Naturaleza</span><div class="pb-picker-row"><select class="pb-dialog-select" data-field="nature" data-pb-select-title="Naturaleza">${natureOptions||`<option>${esc(mon.nature||"Seria")}</option>`}</select><span class="pb-picker-current">${esc(mon.nature||"Seria")}</span><button type="button" class="pb-picker-open" data-pb-picker data-picker-title="Naturaleza" aria-label="Buscar naturaleza">▾</button></div></label>
          <label><span>Objeto</span><div class="pb-picker-row"><select class="pb-dialog-select" data-field="item" data-pb-select-title="Objeto"><option value="0">Ninguno</option>${itemOptions}</select><span class="pb-picker-current">${esc(state.catalog?.items?.find(row=>row.id===Number(mon.item))?.name||"Ninguno")}</span><button type="button" class="pb-picker-open" data-pb-picker data-picker-title="Objeto" aria-label="Buscar objeto">▾</button></div></label>
          <label><span>Habilidad</span><div class="pb-picker-row"><select class="pb-dialog-select" data-field="ability" data-pb-select-title="Habilidad">${abilityRows.map(row=>`<option value="${row.index}" ${row.index===currentAbilitySlot?"selected":""}>${esc(row.name)}</option>`).join("")||'<option value="0">Sin habilidad</option>'}</select><span class="pb-picker-current">${esc(currentAbility)}</span><button type="button" class="pb-picker-open" data-pb-picker data-picker-title="Habilidad" aria-label="Buscar habilidad">▾</button></div></label>
          <label><span>Shiny</span><select data-field="shiny"><option value="false" ${mon.shiny?"":"selected"}>No</option><option value="true" ${mon.shiny?"selected":""}>Sí</option></select></label>
        </div>        <div class="pb-moves">${[0,1,2,3].map(i=>{
          const moveId=moves[i]||0;
          const moveName=moveId?(state.catalog?.moves||[]).find(row=>row.id===moveId)?.name||"Ninguno":"Ninguno";
          return `<label><span>Movimiento ${i+1}</span><div class="pb-picker-row"><select class="pb-dialog-select" data-move="${i}" data-pb-select-title="Movimiento ${i+1}"><option value="0" ${moves[i]?"" :"selected"}>Ninguno</option>${(state.catalog?.moves||[]).map(row=>`<option value="${row.id}" ${moves[i]===row.id?"selected":""}>${esc(row.name)}</option>`).join("")}</select><span class="pb-picker-current">${esc(moveName)}</span><button type="button" class="pb-picker-open" data-pb-picker data-picker-title="Movimiento ${i+1}" aria-label="Buscar movimiento ${i+1}">▾</button></div></label>`;
        }).join("")}</div>
        <div class="pb-iv-grid">${["hp","atk","def","spa","spd","spe"].map(k=>`<label>${k.toUpperCase()}<input data-iv="${k}" type="number" min="0" max="31" value="${ivs[k]??31}"></label>`).join("")}</div>
        <div class="pb-iv-grid">${["hp","atk","def","spa","spd","spe"].map(k=>`<label>EV ${k.toUpperCase()}<input data-ev="${k}" type="number" min="0" max="252" step="4" value="${evs[k]??0}"></label>`).join("")}</div>
        ${!isRival?`<div class="pb-actions"><button class="pb-primary" data-pb-favorite>★ FAVORITO ACTUAL</button><button class="pb-primary" data-pb-pc-favorites>▦ FAVORITOS PC</button></div>`:""}
        <div class="pb-actions"><button class="pb-primary ${isRival?"rival":""}" data-pb-save-team>GUARDAR SLOT</button></div>`:"<div class='muted'>Selecciona un Pokémon o carga un favorito del PC.</div>"}
      </div></div></div>`;
  }

  function pcHtml(){
    const allPokemon=state.savePokemon||[];
    const pokemon=state.pcFavoritesOnly
      ? allPokemon.filter(row=>state.favorites.has(row.spec?.species))
      : allPokemon;
    const boxCount=Math.max(1,Math.ceil(pokemon.length/30));
    state.pcBox=Math.max(0,Math.min(state.pcBox,boxCount-1));
    const start=state.pcBox*30;
    const visible=pokemon.slice(start,start+30);
    const selectedOriginal=(state.savePokemon||[])[state.pcIndex]||null;
    const mon=visible.find(row=>row===selectedOriginal)||visible[0]||null;
    const species=mon?speciesById(mon.spec.species)||{name:mon.name,baseStats:mon.baseStats,types:mon.types}:null;
    const urls=species?spriteUrls(species):{icon:"",render:""};

    const moveName=(move)=>{
      if(typeof move==="object")return move.name;
      const row=(state.catalog?.moves||[]).find(m=>m.id===Number(move));
      return row?.name||String(move);
    };
    const pools={
      "Por nivel":(species?.levelUpMoves||mon?.levelUpMoves||[]).map(entry=>Array.isArray(entry)?entry[1]:entry),
      "MT/MO":(species?.teachableMoves||mon?.teachableMoves||[]),
      "Huevo":(species?.eggMoves||mon?.eggMoves||[])
    };

    return `<div class="pb-window"><div class="pb-window-head">
      <h2>${state.pcFavoritesOnly?"FAVORITOS PC":`PC / CAJA ${state.pcBox+1}`}</h2>
      <div style="display:flex;gap:6px"><button class="pb-back" data-pc-box-prev>◀ CAJA</button><button class="pb-back" data-pc-box-next>CAJA ▶</button><button class="pb-back" data-back>B / ATRÁS</button></div>
    </div>
      <div class="pb-pc-layout">
        <div class="pb-pc-grid">${visible.map((row,i)=>{
          const actual=(state.savePokemon||[]).indexOf(row);
          const monSpecies=speciesById(row.spec.species)||{name:row.name};
          const monUrls=spriteUrls(monSpecies);
          const fullName=row.name||monSpecies.name||"Pokémon";
          const shortName=pokemonShortName(fullName);
          return `<button class="pb-pc-mon ${row===mon?"selected":""} ${state.favorites.has(row.spec.species)?"favorite":""}" data-pc="${actual}" title="${esc(fullName)}">
            ${monUrls.icon?`<img src="${monUrls.icon}" alt=""><span>${esc(shortName)}</span>`:`<span>${esc(shortName)}</span>`}
          </button>`;
        }).join("")||"<div>El SAVE no contiene Pokémon.</div>"}</div>
        <div class="pb-pc-detail">${mon?`
          ${urls.render?`<img src="${urls.render}" alt="">`:""}
          ${mon.shiny?'<div class="pb-pc-shiny">★ SHINY</div>':""}
          <div class="pb-pc-name">${esc(mon.nickname||mon.name)}${mon.nickname&&mon.nickname!==mon.name?` <small>(${esc(mon.name)})</small>`:""}</div>
          <div class="muted" style="text-align:center">${esc((mon.types||[]).join(" / "))} · Nv. ${mon.level}</div>
          <div class="pb-pc-meta">
            <span><b>Naturaleza</b> ${esc(mon.nature||"—")}</span>
            <span><b>Objeto</b> ${esc(mon.item?.name||"Ninguno")}</span>
            <span><b>Habilidad</b> ${esc(mon.ability?.name||"—")}</span>
            <span><b>Género</b> ${esc(mon.gender||"—")}</span>
          </div>
          <div class="pb-pc-section"><b>ESTADÍSTICAS BASE</b><div class="pb-stats">${Object.entries(mon.baseStats||{}).map(([k,v])=>`<div class="pb-stat"><b>${k.toUpperCase()}</b> ${v}</div>`).join("")}</div></div>
          <div class="pb-pc-section"><b>ESTADÍSTICAS ACTUALES</b><div class="pb-stats">${Object.entries(mon.savedStats||{}).map(([k,v])=>`<div class="pb-stat"><b>${k.toUpperCase()}</b> ${v}</div>`).join("")}</div></div>
          <div class="pb-pc-section"><b>IVs / EVs</b><div class="pb-iv-ev">${["hp","atk","def","spa","spd","spe"].map(k=>`<span>${k.toUpperCase()} ${mon.ivs?.[k]??0} / ${mon.evs?.[k]??0}</span>`).join("")}</div></div>
          <div class="pb-pc-section"><b>MOVIMIENTOS ACTUALES</b><div class="pb-pc-moves">${(mon.moves||[]).map(m=>`<span>${esc(moveName(m))}</span>`).join("")}</div></div>
          <div class="pb-pc-section"><b>APRENDIZAJE</b>${Object.entries(pools).map(([label,rows])=>`<div class="pb-pool"><b>${label}</b> ${(rows||[]).slice(0,24).map(id=>`<span>${esc(moveName(id))}</span>`).join(" ")||"—"}</div>`).join("")}</div>
          <button class="pb-primary" style="width:100%;margin-top:9px" data-pc-favorite>${state.favorites.has(mon.spec.species)?"★ QUITAR FAVORITO":"☆ MARCAR FAVORITO"}</button>
          <button class="pb-primary" style="width:100%;margin-top:7px" data-pc-load>USAR EN MI EQUIPO</button>
        `:"<div>Selecciona un Pokémon del SAVE.</div>"}</div>
      </div></div>`;
  }

  function battleDexHtml(){
    return `<div class="pb-window"><div class="pb-window-head"><h2>DEX DE COMBATES TRE</h2><button class="pb-back" data-back>ATRÁS</button></div>
      <div class="pb-dex-list">${state.battles.map((battle,i)=>`<button class="pb-dex-item ${i===state.rivalBattleIndex?"selected":""}" data-battle="${i}">
        <b>${esc(battle.trainer)}</b><span>${esc(battle.region)} · ${esc(battle.place)} · ${battle.team.length} Pokémon</span></button>`).join("")||"<div>Sin combates disponibles.</div>"}</div></div>`;
  }

  function settingsHtml(){
    const s=state.settings||{};
    const speed=String(state.battleSpeed||1);
    return `<div class="pb-window"><div class="pb-window-head"><h2>AJUSTES</h2><button class="pb-back" data-back>B / ATRÁS</button></div>
      <div class="pb-settings">
        <div class="pb-setting"><h3>ARCHIVOS</h3>
          <label>Save .sav<input id="pb-save-file" type="file" accept=".sav,application/octet-stream"></label>
          <button class="pb-primary" data-upload-save style="width:100%;margin-top:6px">CARGAR SAVE</button>
        </div>
        <div class="pb-setting"><h3>EMULADOR</h3>
          <label>Velocidad<select id="pb-speed"><option value="1" ${speed==="1"?"selected":""}>Normal ×1</option><option value="2" ${speed==="2"?"selected":""}>Fast ×2</option><option value="3" ${speed==="3"?"selected":""}>Ultra ×3</option></select></label>
          <label>Idioma<select id="pb-language"><option ${s.language==="es"?"selected":""} value="es">Español</option><option ${s.language==="en"?"selected":""} value="en">English</option></select></label>
          <label>Escala<select id="pb-scale"><option ${s.scale==="fit"?"selected":""} value="fit">Ajustada</option><option ${s.scale==="integer"?"selected":""} value="integer">Escala nítida</option></select></label>
          <label><input id="pb-animations" type="checkbox" ${s.animations?"checked":""}> Animaciones</label>
          <label><input id="pb-effects" type="checkbox" ${s.effects?"checked":""}> Efectos</label>
          <label><input id="pb-scanlines" type="checkbox" ${s.scanlines?"checked":""}> Scanlines</label>
          <button class="pb-primary" data-save-settings style="width:100%;margin-top:8px">GUARDAR AJUSTES</button>
        </div>
      </div></div>`;
  }

  function battleHtml(){
    return `<div class="pb-battle"><div class="pb-battle-canvas-wrap"><canvas id="pb-rom-screen" width="240" height="160"></canvas>
      <button type="button" class="pb-battle-log" data-save-rom-log>GUARDAR LOG</button></div></div>`;
  }

  const battleKeyMasks={up:1<<4,down:1<<5,left:1<<6,right:1<<7,a:1<<8,b:1<<0,l:1<<10,r:1<<11,gimmick:1<<3,select:1<<2,start:1<<3};

  async function sendBattleKeys(){
    if(state.directEngine){
      state.battleKeyRequest=null;
      let mask=0;
      state.heldBattleKeys.forEach(key=>{mask|=battleKeyMasks[key]||0});
      state.directEngine.setKeys(mask);
      return;
    }
    if(!state.battleId){
      state.battleKeyRequest=null;
      return;
    }
    state.battleKeyRequest=null;
    let mask=0;
    state.heldBattleKeys.forEach(key=>{mask|=battleKeyMasks[key]||0});
    try{await api("/api/porybattle/rom/input",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({battle_id:state.battleId,mask})});}
    catch(_){}
  }

  function setBattleKey(key,pressed){
    if(!state.battleId&&!state.directEngine)return;
    if(pressed)state.heldBattleKeys.add(key);else state.heldBattleKeys.delete(key);
    if(!state.battleKeyRequest){
      state.battleKeyRequest=requestAnimationFrame(sendBattleKeys);
    }
  }

  function setBattleGamepadMode(active){
    const rButton=document.querySelector("[data-pbkey='r'], [data-pbkey='gimmick']");
    if(rButton){
      rButton.textContent="GIMMICK";
      rButton.setAttribute("aria-label","Gimmick");
      rButton.classList.toggle("pb-gimmick",active);
      rButton.dataset.pbkey="gimmick";
    }
  }

  function drawRomFrame(data){
    const canvas=document.getElementById("pb-rom-screen");
    if(canvas&&data&&(data.rgba||data.rgbaBytes)){
      const bytes=data.rgbaBytes||Uint8Array.from(atob(data.rgba),c=>c.charCodeAt(0));
      const width=data.width||240;
      const height=data.height||160;
      if(canvas.width!==width||canvas.height!==height){
        canvas.width=width;
        canvas.height=height;
        state.romDisplayImage=null;
      }
      const context=canvas.getContext("2d",{alpha:false});
      if(!state.romDisplayImage||state.romDisplayImage.width!==width||state.romDisplayImage.height!==height){
        state.romDisplayImage=context.createImageData(width,height);
      }
      state.romDisplayImage.data.set(bytes);
      context.putImageData(state.romDisplayImage,0,0);
    }
  }

  async function saveRomLog(){
    if(!state.battleId)return;
    try{
      const log=await api("/api/porybattle/rom/log",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({battle_id:state.battleId})});
      const blob=new Blob([JSON.stringify(log,null,2)],{type:"application/json"});
      const url=URL.createObjectURL(blob);
      const link=document.createElement("a");
      link.href=url;link.download=`porybattle-${state.battleId}.json`;link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(_){}
  }

  function openSelectDialog(select,title){
    if(!select)return;
    if(typeof HTMLDialogElement==="undefined" || !HTMLDialogElement.prototype.showModal){
      select.focus();
      return;
    }

    const dialog=document.createElement("dialog");
    dialog.className="pb-select-dialog";
    dialog.innerHTML=`<div class="pb-select-head"><strong>${esc(title)}</strong><input class="pb-select-search" type="search" placeholder="Buscar..." autocomplete="off"><button type="button" class="pb-select-close" aria-label="Cerrar">×</button></div><div class="pb-select-options"></div>`;
    document.body.append(dialog);

    const search=dialog.querySelector(".pb-select-search");
    const optionsBox=dialog.querySelector(".pb-select-options");
    const close=()=>dialog.close();

    const render=(query="")=>{
      const needle=String(query).normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
      optionsBox.innerHTML="";
      [...select.options].forEach((option,index)=>{
        const name=String(option.textContent).normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
        if(needle && !name.includes(needle))return;
        const button=document.createElement("button");
        button.type="button";
        button.className="pb-select-option"+(index===select.selectedIndex?" selected":"");
        button.textContent=option.textContent;
        button.addEventListener("click",()=>{
          select.selectedIndex=index;
          const row=select.closest(".pb-picker-row");
          const current=row?.querySelector(".pb-picker-current");
          if(current){
            current.textContent=select.dataset.pbSelectTitle==="Pokémon"
              ? pokemonShortName(option.textContent)
              : option.textContent;
            current.title=option.textContent;
          }
          select.dispatchEvent(new Event("input",{bubbles:true}));
          select.dispatchEvent(new Event("change",{bubbles:true}));
          close();
        });
        optionsBox.append(button);
      });
    };

    dialog.querySelector(".pb-select-close").addEventListener("click",close);
    dialog.addEventListener("click",event=>{
      if(event.target===dialog)close();
    });
    dialog.addEventListener("close",()=>dialog.remove(),{once:true});
    search.addEventListener("input",()=>render(search.value));
    render();
    dialog.showModal();
    requestAnimationFrame(()=>search.focus());
  }

  function bindGamepad(){
    app.addEventListener("pointerdown",event=>{
      const key=event.target.closest("[data-pbkey]");
      if(key&&state.screen==="battle"){event.preventDefault();setBattleKey(key.dataset.pbkey,true);}
    });
    app.addEventListener("pointerup",event=>{
      const key=event.target.closest("[data-pbkey]");
      if(key&&state.screen==="battle")setBattleKey(key.dataset.pbkey,false);
    });
    app.addEventListener("pointercancel",()=>{state.heldBattleKeys.clear();sendBattleKeys();});

    app.addEventListener("click",async event=>{
      const key=event.target.closest("[data-pbkey]");
      if(key){
        if(state.screen==="battle"){setBattleKey(key.dataset.pbkey,true);setTimeout(()=>setBattleKey(key.dataset.pbkey,false),120);}
        else gameAction(key.dataset.pbkey);
        return;
      }
      if(event.target.closest("[data-save-rom-log]")){await saveRomLog();return;}
      const picker=event.target.closest("[data-pb-picker]");
      if(picker){
        const row=picker.closest(".pb-picker-row");
        const select=row?.querySelector("select");
        openSelectDialog(select,picker.dataset.pickerTitle||"Seleccionar");
        return;
      }
      const back=event.target.closest("[data-back]");
      if(back){goBack();return;}
      const card=event.target.closest("[data-screen]");
      if(card){openScreen(card.dataset.screen);return;}
      const slot=event.target.closest("[data-slot]");
      if(slot){selectSlot(slot.dataset.slot);return;}
      const pc=event.target.closest("[data-pc]");
      if(pc){state.pcIndex=Number(pc.dataset.pc);render();return;}
      if(event.target.closest("[data-pc-box-prev]")){state.pcBox=Math.max(0,state.pcBox-1);state.pcIndex=state.pcBox*30;render();return;}
      if(event.target.closest("[data-pc-box-next]")){
        const boxCount=Math.max(1,Math.ceil((state.savePokemon||[]).length/30));
        state.pcBox=Math.min(boxCount-1,state.pcBox+1);state.pcIndex=state.pcBox*30;render();return;
      }
      const battle=event.target.closest("[data-battle]");
      if(battle){selectRivalBattle(Number(battle.dataset.battle));return;}
      if(event.target.closest("[data-pb-rival-dex]")){state.screen="rivaldex";renderBattleDex();return;}
      if(event.target.closest("[data-pb-rival-clear]")){
        const side="rival";const index=state.selectedSlot[side]||0;
        state.rivalTeam[index]=null;render();return;
      }
      if(event.target.closest("[data-pc-favorite]")){toggleFavoritePc();return;}
      if(event.target.closest("[data-pc-load]")){loadPcToTeam();return;}
      if(event.target.closest("[data-pb-pc-favorites]")){
        state.pcFavoritesOnly=true;
        state.pcIndex=(state.savePokemon||[]).findIndex(row=>state.favorites.has(row.spec?.species));
        if(state.pcIndex<0)state.pcIndex=0;
        state.screen="pc";render();return;
      }
      if(event.target.closest("[data-pb-favorite]")){toggleTeamFavorite();return;}
      if(event.target.closest("[data-pb-save-team]")){saveTeamEditor();return;}
      if(event.target.closest("[data-upload-rom]")){await uploadFile("rom");return;}
      if(event.target.closest("[data-upload-save]")){await uploadFile("save");return;}
      if(event.target.closest("[data-save-settings]")){await saveSettings();return;}
    });

    app.addEventListener("change",event=>{
      if(event.target.matches("[data-field], [data-move], [data-iv], [data-ev]"))updateTeamEditor();
    });

    window.addEventListener("keydown",event=>{
      if(!document.body.classList.contains("pb-mode"))return;
      if(document.querySelector("dialog.pb-select-dialog[open]"))return;
      const map={ArrowUp:"up",ArrowDown:"down",ArrowLeft:"left",ArrowRight:"right",z:"a",Z:"a",Enter:"a",x:"b",X:"b",Escape:"b",q:"l",Q:"l",w:"gimmick",W:"gimmick"," ":"start"};
      const key=map[event.key];
      if(key){
        event.preventDefault();
        if(state.screen==="battle")setBattleKey(key,true);
        else gameAction(key);
      }
    });
    window.addEventListener("keyup",event=>{
      if(!document.body.classList.contains("pb-mode"))return;
      const map={ArrowUp:"up",ArrowDown:"down",ArrowLeft:"left",ArrowRight:"right",z:"a",Z:"a",Enter:"a",x:"b",X:"b",Escape:"b",q:"l",Q:"l",w:"gimmick",W:"gimmick"," ":"start"};
      const key=map[event.key];
      if(key&&state.screen==="battle"){event.preventDefault();setBattleKey(key,false);}
    });

    if(navigator.getGamepads){
      let previous={};
      setInterval(()=>{
        if(!document.body.classList.contains("pb-mode"))return;
        if(document.querySelector("dialog.pb-select-dialog[open]"))return;
        const pad=navigator.getGamepads?.().find(item=>item);
        if(!pad)return;
        const current={
          up:(pad.axes[1]||0)<-0.5||pad.buttons[12]?.pressed,
          down:(pad.axes[1]||0)>0.5||pad.buttons[13]?.pressed,
          left:(pad.axes[0]||0)<-0.5||pad.buttons[14]?.pressed,
          right:(pad.axes[0]||0)>0.5||pad.buttons[15]?.pressed,
          a:pad.buttons[0]?.pressed,
          b:pad.buttons[1]?.pressed,
          l:pad.buttons[4]?.pressed,
          r:pad.buttons[5]?.pressed,
          gimmick:pad.buttons[5]?.pressed,
          start:pad.buttons[9]?.pressed
        };
        ["up","down","left","right","a","b","l","gimmick"].forEach(key=>{
          if((state.battleId||state.directEngine)&&current[key]&&!previous[key])setBattleKey(key,true);
          else if((state.battleId||state.directEngine)&&previous[key]&&!current[key])setBattleKey(key,false);
          else if(!state.battleId&&current[key]&&!previous[key])gameAction(key);
        });
        if(!state.battleId&&current.start&&!previous.start)gameAction("start");
        previous=current;
      },80);
    }
  }

  function openScreen(screen){
    if(state.screen==="battle"){
      document.body.classList.remove("pb-battle-landscape");
    }
    state.screen=screen==="player"||screen==="rival"||screen==="pc"||screen==="settings"?screen:"menu";
    if(screen==="pc")state.pcFavoritesOnly=false;
    if(screen==="settings")loadSettings();
    render();
  }

  function goBack(){
    if(state.screen==="rivaldex"){state.screen="rival";render();return;}
    if(state.screen==="battle"){resetBattle();return;}
    document.body.classList.remove("pb-battle-landscape");
    state.screen="menu";render();
  }

  function gameAction(key){
    if(key==="b"){goBack();return;}
    if(key==="start"){
      if(state.screen==="menu"){startBattleSequence();return;}
      if(state.screen==="battle"&&state.battleId)return;
    }
    if(key==="select"){
      if(state.screen==="menu"){openScreen("settings");return;}
    }
    if(!["up","down","left","right","a","l","r"].includes(key))return;
    if(state.screen==="menu"){
      if(key==="left"||key==="up")state.menuIndex=(state.menuIndex+2)%3;
      if(key==="right"||key==="down")state.menuIndex=(state.menuIndex+1)%3;
      if(key==="a"){
        const screens=["rival","pc","player"];
        openScreen(screens[state.menuIndex]);
      }
      render();return;
    }
    if(state.screen==="pc"){
      const count=(state.savePokemon||[]).length;
      if(key==="left")state.pcIndex=Math.max(0,state.pcIndex-1);
      if(key==="right")state.pcIndex=Math.min(count-1,state.pcIndex+1);
      if(key==="up")state.pcIndex=Math.max(0,state.pcIndex-6);
      if(key==="down")state.pcIndex=Math.min(count-1,state.pcIndex+6);
      if(key==="a")toggleFavoritePc();
      render();return;
    }
    if(state.screen==="battle"){
      setBattleKey(key,true);
      setTimeout(()=>setBattleKey(key,false),120);
      return;
    }
  }

  function selectSlot(index){
    const side=state.screen==="rival"?"rival":"player";
    state.selectedSlot[side]=Number(index);
    render();
  }

  function renderBattleDex(){
    const stage=document.getElementById("pb-stage");
    stage.innerHTML=battleDexHtml();
  }

  function selectRivalBattle(index){
    const battle=state.battles[index];
    if(!battle)return;
    state.rivalBattleIndex=index;
    state.rivalTeam=battle.team.map((mon,i)=>({...mon,name:mon.nickname||speciesById(mon.species)?.name||"Pokémon"}));
    state.screen="rival";render();
  }

  function currentTeam(){
    return state.screen==="rival"?state.rivalTeam:state.playerTeam;
  }

  function updateTeamEditor(){
    const side=state.screen==="rival"?"rival":"player";
    const team=side==="rival"?state.rivalTeam:state.playerTeam;
    const index=state.selectedSlot[side]||0;
    let mon=team[index];
    if(!mon){
      const first=state.catalog?.species?.[0];
      if(!first)return;
      mon={species:first.id,name:first.name,level:50,shiny:false,nature:"Seria",ability:"",item:0,
        ivs:{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},evs:{hp:0,atk:0,def:0,spa:0,spd:0,spe:0},moves:[0,0,0,0]};
      team[index]=mon;
    }
    const root=document.querySelector(".pb-editor");
    if(!root)return;
    root.querySelectorAll("[data-field]").forEach(input=>{
      const field=input.dataset.field;
      let value=input.value;
      if(field==="species"){
        value=Number(value);
        mon.species=value;
        mon.name=speciesById(value)?.name||mon.name;
        const species=speciesById(value);
        const slots=species?.abilities||[];
        mon.ability=0;
        mon.abilitySlot=0;
        if(!slots.length){mon.ability=0;mon.abilitySlot=0;}
      }
      else if(field==="ability"){value=Number(value)||0;mon.ability=value;mon.abilitySlot=value;}
      else if(field==="level")mon.level=Math.max(1,Math.min(150,Number(value)||1));
      else if(field==="shiny")mon.shiny=value==="true";
      else if(field==="item")mon.item=Number(value)||0;
      else mon[field]=value;
    });
    root.querySelectorAll("[data-move]").forEach(input=>{
      mon.moves=mon.moves||[0,0,0,0];
      mon.moves[Number(input.dataset.move)]=Number(input.value)||0;
    });
    root.querySelectorAll("[data-iv]").forEach(input=>mon.ivs[input.dataset.iv]=Math.max(0,Math.min(31,Number(input.value)||0)));
    root.querySelectorAll("[data-ev]").forEach(input=>mon.evs[input.dataset.ev]=Math.max(0,Math.min(252,Number(input.value)||0)));
  }

  function saveTeamEditor(){
    updateTeamEditor();
    render();
  }

  function toggleTeamFavorite(){
    const side=state.screen==="rival"?"rival":"player";
    const mon=currentTeam()[state.selectedSlot[side]||0];
    if(!mon)return;
    if(state.favorites.has(mon.species))state.favorites.delete(mon.species);else state.favorites.add(mon.species);
    saveState();render();
  }

  function toggleFavoritePc(){
    const mon=(state.savePokemon||[])[state.pcIndex];
    if(!mon)return;
    const speciesId=mon.spec?.species;
    if(state.favorites.has(speciesId))state.favorites.delete(speciesId);else state.favorites.add(speciesId);
    saveState();render();
  }

  function loadPcToTeam(){
    const mon=(state.savePokemon||[])[state.pcIndex];
    if(!mon)return;
    const index=state.selectedSlot.player||0;
    const spec={...mon.spec};
    const moves=(mon.moves||[]).map(move=>typeof move==="object"?move.id:Number(move)).filter(Boolean);
    const abilitySlot=Number(mon.ability?.slot??spec.abilitySlot??0)||0;
    state.playerTeam[index]={species:spec.species,name:mon.name||mon.nickname||speciesById(spec.species)?.name||"Pokémon",level:mon.level||50,shiny:mon.shiny||false,nature:mon.nature||"Seria",
      ability:abilitySlot,abilitySlot,item:mon.item?.id||spec.item||0,
      ivs:mon.ivs||spec.ivs||{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
      evs:mon.evs||spec.evs||{hp:0,atk:252,def:0,spa:252,spd:0,spe:252},
      moves:moves.length?moves:[0,0,0,0]};
    state.selectedSlot.player=index;
    state.screen="player";render();
  }

  async function uploadFile(kind){
    const input=document.getElementById(kind==="rom"?"pb-rom-file":"pb-save-file");
    if(!input?.files?.[0])return;
    const form=new FormData();form.append("kind",kind);form.append("file",input.files[0]);
    try{
      await api("/api/porybattle/upload",{method:"POST",body:form});
      if(kind==="save"){
        await loadData();
        state.playerTeam=randomTeamFromSave();
      }else{
        await loadData();
      }
      render();
    }
    catch(error){alert(error.message);}
  }

  async function loadSettings(){
    try{
      state.settings=await api("/api/porybattle/settings");
      const savedSpeed=String(state.settings?.speed||"");
      const fromSpeed=savedSpeed==="ultra"?3:savedSpeed==="fast"?2:savedSpeed==="normal"?1:Number(savedSpeed||0);
      if([1,2,3].includes(fromSpeed))state.battleSpeed=fromSpeed;
    }catch(_){}
  }

  async function saveSettings(){
    const speedValue=Number(document.getElementById("pb-speed")?.value||state.battleSpeed||1);
    state.battleSpeed=Math.max(1,Math.min(3,speedValue));
    localStorage.setItem("pb_battle_speed",String(state.battleSpeed));
    const speedName=state.battleSpeed===3?"ultra":state.battleSpeed===2?"fast":"normal";
    const settings={
      speed:speedName,
      language:document.getElementById("pb-language").value,
      scale:document.getElementById("pb-scale").value,
      animations:document.getElementById("pb-animations").checked,
      effects:document.getElementById("pb-effects").checked,
      scanlines:document.getElementById("pb-scanlines").checked
    };
    try{
      state.settings=await api("/api/porybattle/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(settings)});
      render();
    }
    catch(error){alert(error.message);}
  }

  function toRomTeam(team){
    return team.filter(Boolean).map((mon,index)=>{
      const species=speciesById(mon.species);
      const foundNature=(state.catalog?.natures||[]).findIndex(row=>row.name===mon.nature);
      const nature=foundNature>=0&&foundNature<25?foundNature:12;
      const evKeys=["hp","atk","def","spa","spd","spe"];
      const source=mon.evs||{};
      const evs={};
      let remaining=510;
      for(const key of evKeys){
        const value=Math.min(252,Math.max(0,Number(source[key]||0)||0));
        evs[key]=Math.min(value,remaining);
        remaining-=evs[key];
      }
      return {
        species:Number(mon.species),level:Number(mon.level||50),item:Number(mon.item||0),
        moves:(mon.moves||[]).map(Number).filter(Boolean).slice(0,4),
        abilitySlot:Number(mon.abilitySlot??mon.ability??0)||0,nature,natureName:mon.nature||"Seria",shiny:Boolean(mon.shiny),
        gender:"",nickname:mon.name||species?.name||"",friendship:null,ppBonuses:0,seed:index,
        ivs:mon.ivs||{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
        evs
      };
    });
  }

  async function startBattleSequence(){
    document.body.classList.add("pb-battle-landscape");
    try{
      const orientation=screen.orientation;
      if(orientation?.lock){
        await orientation.lock("landscape-primary").catch(()=>orientation.lock("landscape").catch(()=>{}));
      }
    }catch(_){}
    state.screen="battle";
    render();
    await startRomBattle();
  }

  async function startRomBattle(){
    const showStartError=(message)=>{
      const stage=document.getElementById("pb-stage");
      if(!stage)return;
      stage.innerHTML=`<div class="pb-boot"><div class="pb-boot-logo">PORYBATTLE</div>
        <div class="pb-boot-sub">No se pudo iniciar la ROM</div>
        <div class="pb-boot-sub">${esc(message)}</div>
        <button type="button" class="pb-primary" id="pb-rom-retry">REINTENTAR</button></div>`;
      document.getElementById("pb-rom-retry")?.addEventListener("click",resetBattle);
    };
    try{
      const player=toRomTeam(state.playerTeam);
      const enemy=state.rivalTeam.some(Boolean)?toRomTeam(state.rivalTeam):[
        {species:248,level:150,item:0,moves:[242,0,0,0],abilitySlot:0,nature:0,shiny:false,gender:"",nickname:"",friendship:null,ppBonuses:0,seed:100,
         ivs:{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},evs:{hp:0,atk:0,def:0,spa:0,spd:0,spe:0}},
        {species:376,level:150,item:0,moves:[418,0,0,0],abilitySlot:0,nature:0,shiny:false,gender:"",nickname:"",friendship:null,ppBonuses:0,seed:101,
         ivs:{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},evs:{hp:0,atk:0,def:0,spa:0,spd:0,spe:0}}
      ];
      await startDirectRomBattle(player,enemy);
    }catch(error){
      showStartError(error.message||"Error desconocido");
    }
  }

  function loadScriptOnce(src){
    if(document.querySelector(`script[data-porydroid-src="${src}"]`))return Promise.resolve();
    return new Promise((resolve,reject)=>{
      const script=document.createElement("script");
      script.dataset.porydroidSrc=src;
      script.src=src;
      script.onload=resolve;
      script.onerror=()=>reject(new Error("No se pudo cargar "+src));
      document.head.appendChild(script);
    });
  }

  async function startDirectRomBattle(player,enemy){
    await loadScriptOnce("/vendor/simulador-tre/app/tre_core.js");
    await loadScriptOnce("/vendor/simulador-tre/app/bridge.js");
    if(typeof TRE==="undefined"||typeof TRECore==="undefined")throw new Error("mGBA WASM no disponible");
    if(!state.directRomBytes||!state.directWasmBinary){
      const [romResponse,wasmResponse]=await Promise.all([
        fetch("/api/porybattle/rom/file"),
        fetch("/vendor/simulador-tre/app/tre_core.wasm")
      ]);
      if(!romResponse.ok||!wasmResponse.ok)throw new Error("No se pudieron cargar ROM o WASM");
      [state.directRomBytes,state.directWasmBinary]=await Promise.all([
        romResponse.arrayBuffer(),
        wasmResponse.arrayBuffer()
      ]);
    }
    const engine=await TRE.Engine.create(()=>TRECore({wasmBinary:state.directWasmBinary}),new Uint8Array(state.directRomBytes));
    engine.start(player,enemy,"normal",false);
    state.battleId=null;
    state.directEngine=engine;
    state.battleEnding=false;
    setBattleGamepadMode(true);
    const canvas=document.getElementById("pb-rom-screen");
    if(canvas)canvas.dataset.speed=String(state.battleSpeed);
    startDirectFrameLoop();
  }

  function startDirectFrameLoop(){
    if(state.directFrameRequest)cancelAnimationFrame(state.directFrameRequest);
    state.directFrameInFlight=false;
    let accumulator=0;
    let lastTime=performance.now();
    const tick=(now)=>{
      state.directFrameRequest=requestAnimationFrame(tick);
      if(!state.directEngine||state.screen!=="battle"||document.hidden||state.directFrameInFlight)return;
      const elapsed=Math.max(0,Math.min(250,now-lastTime));
      lastTime=now;
      const gbaFrameMs=1000/59.7275;
      accumulator+=elapsed*state.battleSpeed;
      const dueFrames=Math.floor(accumulator/gbaFrameMs);
      if(dueFrames<1)return;
      accumulator-=dueFrames*gbaFrameMs;
      state.directFrameInFlight=true;
      try{
        const frames=Math.min(dueFrames,6);
        state.directEngine.run(frames,true);
        drawRomFrame({width:240,height:160,rgbaBytes:state.directEngine.framebuffer()});
        if(state.directEngine.outcome()){
          cancelAnimationFrame(state.directFrameRequest);
          state.directFrameRequest=null;
          state.battleEnding=true;
          setTimeout(()=>resetBattle(),900);
        }
      }catch(_){}
      finally{state.directFrameInFlight=false;}
    };
    state.directFrameRequest=requestAnimationFrame(tick);
  }

  function startRomFrameLoop(){
    if(state.battleFrameRequest)cancelAnimationFrame(state.battleFrameRequest);
    state.battleFrameInFlight=false;
    let nextFrameTime=0;
    let frameInterval=33.333;
    let slowSamples=0;
    let fastSamples=0;
    const tick=async(now)=>{
      state.battleFrameRequest=requestAnimationFrame(tick);
      if(!state.battleId||state.screen!=="battle"||document.hidden)return;
      if(state.battleFrameInFlight)return;
      if(now<nextFrameTime)return;
      nextFrameTime=now+frameInterval;
      state.battleFrameInFlight=true;
      const requestTime=performance.now();
      try{
        const frames=2;
        const data=await api("/api/porybattle/rom/frame",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({battle_id:state.battleId,frames})});
        if(state.battleId&&state.screen==="battle"){
          drawRomFrame(data);
          detectRomBattleEnd(data);
        }
        const latency=performance.now()-requestTime;
        if(latency>55){
          slowSamples++;
          fastSamples=0;
          if(slowSamples>=3&&frameInterval<66.667){
            frameInterval+=8.333;
            slowSamples=0;
          }
        }else if(latency<35){
          fastSamples++;
          slowSamples=0;
          if(fastSamples>=20&&frameInterval>33.333){
            frameInterval-=8.333;
            fastSamples=0;
          }
        }
      }catch(_){}
      finally{state.battleFrameInFlight=false;}
    };
    state.battleFrameRequest=requestAnimationFrame(tick);
  }

  function highlightBattleAction(){
    const action=state.legalActions[state.battleActionIndex];
    void action;
  }

  function renderRomBattle(data){
    if(data.frame)drawRomFrame(data.frame);
    detectRomBattleEnd(data);
  }

  function detectRomBattleEnd(data){
    if(state.battleEnding)return;
    const battleState=data?.state||data;
    const ended=battleState?.phase==="ended"||battleState?.outcome!==undefined&&battleState.outcome!==0;
    if(!ended)return;
    state.battleEnding=true;
    if(state.battleFrameRequest){
      cancelAnimationFrame(state.battleFrameRequest);
      state.battleFrameRequest=null;
    }
    state.battleEndTimer=setTimeout(()=>resetBattle(),900);
  }

  async function applyRomAction(action){
    if(!state.battleId||state.battleBusy)return;
    state.battleBusy=true;
    try{
      const data=await api("/api/porybattle/rom/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({battle_id:state.battleId,action})});
      renderRomBattle(data);
    }catch(_){}
    finally{state.battleBusy=false;}
  }

  async function resetBattle(){
    if(state.battleFrameRequest){cancelAnimationFrame(state.battleFrameRequest);state.battleFrameRequest=null;}
    if(state.directFrameRequest){cancelAnimationFrame(state.directFrameRequest);state.directFrameRequest=null;}
    if(state.battleKeyRequest){cancelAnimationFrame(state.battleKeyRequest);state.battleKeyRequest=null;}
    if(state.battleEndTimer){clearTimeout(state.battleEndTimer);state.battleEndTimer=null;}
    state.battleFrameInFlight=false;
    state.directFrameInFlight=false;
    state.directEngine=null;
    state.battleEnding=false;
    state.heldBattleKeys.clear();
    setBattleGamepadMode(false);
    if(state.battleFrameTimer){clearInterval(state.battleFrameTimer);state.battleFrameTimer=null;}
    if(state.battleId){
      try{await api("/api/porybattle/rom/reset",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});}catch(_){}
    }
    document.body.classList.remove("pb-battle-landscape");
    if(screen.orientation?.unlock){
      try{screen.orientation.unlock();}catch(_){}
    }
    if(document.fullscreenElement && document.exitFullscreen){
      try{await document.exitFullscreen();}catch(_){}
    }
    setBattleGamepadMode(false);
    state.battleId=null;state.screen="menu";render();
  }

  loadData().then(mount);
})();
