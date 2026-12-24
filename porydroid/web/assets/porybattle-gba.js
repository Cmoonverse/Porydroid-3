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
    rivalBattleIndex:0,
    favorites:new Set(JSON.parse(localStorage.getItem("pb_favorites")||"[]")),
    settings:null,
    battleId:null,
    battleBusy:false,
    legalActions:[]
  };

  function esc(value){
    return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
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

  function defaultTeam(){
    const specs=state.catalog?.species||[];
    return [24,6,130,149,150,151].map((id,i)=>{
      const row=speciesById(id)||specs[i];
      if(!row)return null;
      return {
        species:row.id,name:row.name,level:150,shiny:false,nature:"Seria",
        ability:row.abilities?.[0]??0,item:0,
        ivs:{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
        evs:{hp:0,atk:252,def:0,spa:252,spd:0,spe:252},
        moves:(row.levelUpMoves||[]).slice(-4).map(entry=>Array.isArray(entry)?entry[1]:entry).filter(Boolean)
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
      state.savePokemon=save.pokemon||[];
      if(!state.playerTeam.length)state.playerTeam=defaultTeam();
      if(!state.rivalTeam.length)state.rivalTeam=blankTeam();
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
        <button class="pb-gamebtn pb-r" data-pbkey="r" aria-label="R">R</button>
        <button class="pb-gamebtn pb-a" data-pbkey="a" aria-label="A">A</button>
        <button class="pb-gamebtn pb-b" data-pbkey="b" aria-label="B">B</button>
      </div>
      <div class="pb-small"><button class="pb-gamebtn" data-pbkey="select">SELECT</button><button class="pb-gamebtn" data-pbkey="start">START</button></div>`;
  }

  function bootHtml(){
    return `<div class="pb-boot" id="pb-boot">
      <div class="pb-boot-logo">PORYBATTLE</div>
      <div class="pb-boot-sub">INICIANDO MÓDULO TRE</div>
      <div class="pb-boot-bar"><i></i></div>
    </div>`;
  }

  function startBoot(){
    state.screen="boot";
    const stage=document.getElementById("pb-stage");
    if(!stage)return;
    stage.innerHTML=bootHtml();
    setTimeout(()=>{
      const boot=document.getElementById("pb-boot");
      if(boot)boot.classList.add("fade");
      setTimeout(()=>{
        if(!document.body.classList.contains("pb-mode"))return;
        state.screen="menu";
        render();
      },450);
    },2100);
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
      pc:"PC / POKÉMON",bag:"MOCHILA",settings:"AJUSTES",battle:"BATALLA"
    }[state.screen]||"PORYBATTLE";

    if(state.screen==="menu")stage.innerHTML=menuHtml();
    if(state.screen==="player"||state.screen==="rival")stage.innerHTML=teamHtml(state.screen);
    if(state.screen==="pc")stage.innerHTML=pcHtml();
    if(state.screen==="bag")stage.innerHTML=bagHtml();
    if(state.screen==="settings")stage.innerHTML=settingsHtml();
    if(state.screen==="battle")stage.innerHTML=battleHtml();
  }

  function menuHtml(){
    const cards=[
      ["rival","⚔","EQUIPO RIVAL","Combates TRE o rival personalizado"],
      ["pc","▦","POKÉMON DEL PC","Pokémon reales del SAVE"],
      ["player","★","MI EQUIPO","Equipo azul configurable"],
      ["bag","▣","MOCHILA","Objetos disponibles"],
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
      return `<button class="pb-team-slot ${isRival?"rival":""} ${selected===index?"selected":""}" data-slot="${index}">
        ${urls.icon?`<img src="${urls.icon}" alt="">`:"<span>—</span>"}
        <div><strong>${item?esc(item.name||species?.name||"Pokémon"):"Vacío"}</strong><small>${item?"Nv. "+item.level:"Selecciona"}</small></div>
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

    return `<div class="pb-window"><div class="pb-window-head"><h2>${isRival?"EQUIPO RIVAL":"MI EQUIPO"}</h2><button class="pb-back" data-back>B / ATRÁS</button></div>
      <div class="pb-team-layout"><div class="pb-team-slots">${slots}</div>
      <div class="pb-editor">
        ${isRival?`<div class="pb-actions"><button class="pb-primary rival" data-pb-rival-dex>DEX DE COMBATES TRE</button><button class="pb-primary rival" data-pb-rival-clear>VACÍO</button></div>`:""}
        ${mon?`<div class="pb-editor-grid">
          <label>Pokémon<select data-field="species">${speciesOptions}</select></label>
          <label>Nivel<input data-field="level" type="number" min="1" max="150" value="${mon.level||50}"></label>
          <label>Naturaleza<select data-field="nature">${natureOptions||`<option>${esc(mon.nature||"Seria")}</option>`}</select></label>
          <label>Objeto<select data-field="item"><option value="0">Ninguno</option>${itemOptions}</select></label>
          <label>Habilidad<input data-field="ability" value="${esc(mon.ability||"")}"></label>
          <label><span>Shiny</span><select data-field="shiny"><option value="false" ${mon.shiny?"":"selected"}>No</option><option value="true" ${mon.shiny?"selected":""}>Sí</option></select></label>
        </div>        <div class="pb-moves">${[0,1,2,3].map(i=>`<label>Movimiento ${i+1}<select data-move="${i}"><option value="0" ${moves[i]?"" :"selected"}>Ninguno</option>${(state.catalog?.moves||[]).map(row=>`<option value="${row.id}" ${moves[i]===row.id?"selected":""}>${esc(row.name)}</option>`).join("")}</select></label>`).join("")}</div>
        <div class="pb-iv-grid">${["hp","atk","def","spa","spd","spe"].map(k=>`<label>${k.toUpperCase()}<input data-iv="${k}" type="number" min="0" max="31" value="${ivs[k]??31}"></label>`).join("")}</div>
        <div class="pb-iv-grid">${["hp","atk","def","spa","spd","spe"].map(k=>`<label>EV ${k.toUpperCase()}<input data-ev="${k}" type="number" min="0" max="252" step="4" value="${evs[k]??0}"></label>`).join("")}</div>
        ${!isRival?`<div class="pb-actions"><button class="pb-primary" data-pb-favorite>★ FAVORITO PC</button></div>`:""}
        <div class="pb-actions"><button class="pb-primary ${isRival?"rival":""}" data-pb-save-team>GUARDAR SLOT</button></div>`:"<div class='muted'>Selecciona un Pokémon o carga un favorito del PC.</div>"}
      </div></div></div>`;
  }

  function pcHtml(){
    const pokemon=state.savePokemon||[];
    const boxCount=Math.max(1,Math.ceil(pokemon.length/30));
    state.pcBox=Math.max(0,Math.min(state.pcBox,boxCount-1));
    const start=state.pcBox*30;
    const visible=pokemon.slice(start,start+30);
    const mon=pokemon[state.pcIndex]||visible[0]||null;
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
      <h2>PC / CAJA ${state.pcBox+1}</h2>
      <div style="display:flex;gap:6px"><button class="pb-back" data-pc-box-prev>◀ CAJA</button><button class="pb-back" data-pc-box-next>CAJA ▶</button><button class="pb-back" data-back>B / ATRÁS</button></div>
    </div>
      <div class="pb-pc-layout">
        <div class="pb-pc-grid">${visible.map((row,i)=>{
          const actual=start+i;
          const monSpecies=speciesById(row.spec.species)||{name:row.name};
          const monUrls=spriteUrls(monSpecies);
          return `<button class="pb-pc-mon ${row===mon?"selected":""} ${state.favorites.has(row.spec.species)?"favorite":""}" data-pc="${actual}">
            ${monUrls.icon?`<img src="${monUrls.icon}" alt=""><span>${esc(row.name)}</span>`:`<span>${esc(row.name)}</span>`}
          </button>`;
        }).join("")||"<div>El SAVE no contiene Pokémon.</div>"}</div>
        <div class="pb-pc-detail">${mon?`
          ${urls.render?`<img src="${urls.render}" alt="">`:""}
          ${urls.icon?`<img class="pb-pc-icon" src="${urls.icon}" alt="">`:""}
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

  function bagHtml(){
    const items=state.catalog?.items||[];
    return `<div class="pb-window"><div class="pb-window-head"><h2>MOCHILA</h2><button class="pb-back" data-back>B / ATRÁS</button></div>
      <div class="pb-dex-list">${items.slice(0,120).map(item=>`<div class="pb-dex-item"><b>${esc(item.name)}</b><span>Objeto TRE</span></div>`).join("")}</div></div>`;
  }

  function battleDexHtml(){
    return `<div class="pb-window"><div class="pb-window-head"><h2>DEX DE COMBATES TRE</h2><button class="pb-back" data-back>ATRÁS</button></div>
      <div class="pb-dex-list">${state.battles.map((battle,i)=>`<button class="pb-dex-item ${i===state.rivalBattleIndex?"selected":""}" data-battle="${i}">
        <b>${esc(battle.trainer)}</b><span>${esc(battle.region)} · ${esc(battle.place)} · ${battle.team.length} Pokémon</span></button>`).join("")||"<div>Sin combates disponibles.</div>"}</div></div>`;
  }

  function settingsHtml(){
    const s=state.settings||{};
    return `<div class="pb-window"><div class="pb-window-head"><h2>AJUSTES</h2><button class="pb-back" data-back>B / ATRÁS</button></div>
      <div class="pb-settings">
        <div class="pb-setting"><h3>ARCHIVOS</h3>
          <label>ROM .gba<input id="pb-rom-file" type="file" accept=".gba,application/octet-stream"></label>
          <button class="pb-primary" data-upload-rom style="width:100%">CARGAR ROM</button>
          <label>Save .sav<input id="pb-save-file" type="file" accept=".sav,application/octet-stream"></label>
          <button class="pb-primary" data-upload-save style="width:100%;margin-top:6px">CARGAR SAVE</button>
        </div>
        <div class="pb-setting"><h3>EMULADOR</h3>
          <label>Velocidad<select id="pb-speed"><option ${s.speed==="normal"?"selected":""}>normal</option><option ${s.speed==="fast"?"selected":""}>fast</option></select></label>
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
      <div class="pb-battle-status" id="pb-rom-status">Preparando batalla real…</div>
      <div class="pb-battle-actions" id="pb-rom-actions"></div></div></div>`;
  }

  function bindGamepad(){
    app.addEventListener("click",async event=>{
      const key=event.target.closest("[data-pbkey]");
      if(key){gameAction(key.dataset.pbkey);return;}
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
      const map={ArrowUp:"up",ArrowDown:"down",ArrowLeft:"left",ArrowRight:"right",z:"a",Z:"a",Enter:"a",x:"b",X:"b",Escape:"b",q:"l",Q:"l",w:"r",W:"r",Shift:"select",Enter:"a"," ":"start"};
      const key=map[event.key];
      if(key){event.preventDefault();gameAction(key);}
    });
  }

  function openScreen(screen){
    state.screen=screen==="player"||screen==="rival"||screen==="pc"||screen==="bag"||screen==="settings"?screen:"menu";
    if(screen==="settings")loadSettings();
    render();
  }

  function goBack(){
    if(state.screen==="rivaldex"){state.screen="rival";render();return;}
    if(state.screen==="battle"){resetBattle();return;}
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
      if(key==="left"||key==="up")state.menuIndex=(state.menuIndex+3)%4;
      if(key==="right"||key==="down")state.menuIndex=(state.menuIndex+1)%4;
      if(key==="a"){
        const screens=["rival","pc","player","bag"];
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
      if(key==="a"&&state.legalActions.length)applyRomAction(state.legalActions[0]);
      if(key==="b")goBack();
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
      if(field==="species"){value=Number(value);mon.species=value;mon.name=speciesById(value)?.name||mon.name;}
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
    state.playerTeam[index]={species:spec.species,name:mon.name,level:mon.level,shiny:mon.shiny,nature:mon.nature||"Seria",
      ability:mon.ability?.id||spec.abilitySlot||0,item:spec.item||0,
      ivs:mon.ivs||spec.ivs||{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
      evs:mon.evs||spec.evs||{hp:0,atk:252,def:0,spa:252,spd:0,spe:252},
      moves:(mon.moves||[]).map(move=>move.id).filter(Boolean)};
    state.selectedSlot.player=(index+1)%6;
    state.screen="player";render();
  }

  async function uploadFile(kind){
    const input=document.getElementById(kind==="rom"?"pb-rom-file":"pb-save-file");
    if(!input?.files?.[0])return;
    const form=new FormData();form.append("kind",kind);form.append("file",input.files[0]);
    try{await api("/api/porybattle/upload",{method:"POST",body:form});await loadData();render();}
    catch(error){alert(error.message);}
  }

  async function loadSettings(){
    try{state.settings=await api("/api/porybattle/settings");}catch(_){}
  }

  async function saveSettings(){
    const settings={
      speed:document.getElementById("pb-speed").value,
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
      return {
        species:Number(mon.species),level:Number(mon.level||50),item:Number(mon.item||0),
        moves:(mon.moves||[]).map(Number).filter(Boolean).slice(0,4),
        abilitySlot:Number(mon.ability||1)||1,nature:15,shiny:Boolean(mon.shiny),
        gender:"",nickname:mon.name||species?.name||"",friendship:null,ppBonuses:0,seed:index,
        ivs:mon.ivs||{hp:31,atk:31,def:31,spa:31,spd:31,spe:31},
        evs:mon.evs||{hp:0,atk:0,def:0,spa:0,spd:0,spe:252}
      };
    });
  }

  async function startBattleSequence(){
    state.screen="battle";
    render();
    const stage=document.getElementById("pb-stage");
    stage.innerHTML=`<div class="pb-boot" id="pb-start-boot"><div class="pb-boot-logo">PORYBATTLE</div>
      <div class="pb-boot-sub">CARGANDO EQUIPOS</div><div class="pb-boot-bar"><i></i></div></div>`;
    await new Promise(resolve=>setTimeout(resolve,2000));
    const boot=document.getElementById("pb-start-boot");
    if(boot)boot.classList.add("fade");
    await new Promise(resolve=>setTimeout(resolve,450));
    state.screen="battle";render();
    await startRomBattle();
  }

  async function startRomBattle(){
    const status=document.getElementById("pb-rom-status");
    try{
      const player=toRomTeam(state.playerTeam);
      const enemy=state.rivalTeam.some(Boolean)?toRomTeam(state.rivalTeam):null;
      const body={player};
      if(enemy)body.enemy=enemy;
      const data=await api("/api/porybattle/rom/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      state.battleId=data.battle_id;
      renderRomBattle(data);
    }catch(error){
      if(status)status.textContent="Motor ROM: "+error.message;
    }
  }

  function renderRomBattle(data){
    const canvas=document.getElementById("pb-rom-screen");
    if(canvas&&data.frame&&data.frame.rgba){
      const bytes=Uint8Array.from(atob(data.frame.rgba),c=>c.charCodeAt(0));
      const source=document.createElement("canvas");
      source.width=data.frame.width||240;source.height=data.frame.height||160;
      const sourceContext=source.getContext("2d");
      const image=sourceContext.createImageData(source.width,source.height);
      image.data.set(bytes);sourceContext.putImageData(image,0,0);
      const context=canvas.getContext("2d");
      context.imageSmoothingEnabled=false;
      context.clearRect(0,0,canvas.width,canvas.height);
      context.drawImage(source,0,0,canvas.width,canvas.height);
    }
    const status=document.getElementById("pb-rom-status");
    if(status){
      const phase=data.state?.phase||"—";
      status.textContent=phase==="ended"?"Batalla finalizada":"Motor real · "+phase;
    }
    const actions=document.getElementById("pb-rom-actions");
    if(actions){
      state.legalActions=(data.legal_actions||[]).slice(0,8);
      actions.innerHTML=state.legalActions.map((action,i)=>{
        const label=action.name||action.kind||("Acción "+(i+1));
        return `<button data-rom-action="${i}">${esc(label)}</button>`;
      }).join("");
      actions.querySelectorAll("[data-rom-action]").forEach((button,i)=>{
        button.onclick=()=>applyRomAction((data.legal_actions||[])[i]);
      });
    }
  }

  async function applyRomAction(action){
    if(!state.battleId||state.battleBusy)return;
    state.battleBusy=true;
    try{
      const data=await api("/api/porybattle/rom/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({battle_id:state.battleId,action})});
      renderRomBattle(data);
    }catch(error){
      const status=document.getElementById("pb-rom-status");
      if(status)status.textContent="Acción: "+error.message;
    }finally{state.battleBusy=false;}
  }

  async function resetBattle(){
    if(state.battleId){
      try{await api("/api/porybattle/rom/reset",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});}catch(_){}
    }
    state.battleId=null;state.screen="menu";render();
  }

  loadData().then(mount);
})();
