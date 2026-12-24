#!/usr/bin/env python3
"""savtool: lector completo del .sav de Pokémon TRE ES 3.1 (equipo, cajas y extras) -> specs del simulador.

Uso:
    python3 savtool.py PkmnTeamRocket.sav --catalogos kit/simulador-tre/out/catalogos [--json salida.json] [--tabla]

Todo lo que hace este lector está medido contra la ROM o contra los stats que guardó el propio juego
(ver INFORME.md). Lo que no se pudo verificar se marca; nada se rellena por suposición.

Formato (verificado):
  * 28 sectores con id 0..27 en el pie (+0xFF4 id u16, +0xFF6 checksum u16, +0xFF8 firma 0x08012025, +0xFFC contador).
    El orden físico está rotado. Cada sector aporta 0xFF4 (4084) bytes de datos y el checksum cubre esos 0xFF4 bytes.
    (La skill `tre-sav` decía 0xF80: es incorrecto; con 0xF80 los Pokémon de caja se parten en el límite de sector.)
  * Equipo: contador u32 en sector id 1 + 564; Pokémon de 100 bytes desde +568.
  * PC: desde el inicio del sector id 5: currentBox u32 y 17 cajas x 30 x 80 bytes (510 slots), contiguos entre sectores.
  * Box mon (80 B): cabecera 32 B + 48 B cifrados (clave = personalidad ^ id de entrenador). El orden de las 4
    subestructuras es el de `sSubstructOffsets` de la ROM; la tabla de `sav_reader.py` tiene 4 entradas cambiadas.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

SECTOR = 0x1000
DATA = 0xFF4                     # bytes de datos por sector (el checksum los cubre todos)
N_IDS = 28
FIRMA = 0x08012025
OFF_EQUIPO = 1 * DATA + 564      # contador del equipo (flujo)
OFF_PC = 5 * DATA                # currentBox u32; las cajas empiezan en +4
CAJAS, SLOTS, BOX = 17, 30, 80
PARTY = 100
STATS = ("hp", "atk", "def", "spe", "spa", "spd")
NATURES_ES = ["Fuerte", "Huraña", "Audaz", "Firme", "Pícara", "Osada", "Dócil", "Plácida", "Agitada", "Floja", "Miedosa",
              "Activa", "Seria", "Alegre", "Ingenua", "Modesta", "Afable", "Mansa", "Tímida", "Alocada", "Serena",
              "Amable", "Grosera", "Cauta", "Rara"]
# Orden de las subestructuras (G=0 datos, A=1 movimientos, E=2 EVs, M=3 misc.) por personalidad % 24.
# Igual a sSubstructOffsets de la ROM (comprobado en tests/test_savtool.py contra la ROM).
ORDEN = ["GAEM", "GAME", "GEAM", "GEMA", "GMAE", "GMEA", "AGEM", "AGME", "AEGM", "AEMG", "AMGE", "AMEG",
         "EGAM", "EGMA", "EAGM", "EAMG", "EMGA", "EMAG", "MGAE", "MGEA", "MAGE", "MAEG", "MEGA", "MEAG"]
TIPO = {"G": 0, "A": 1, "E": 2, "M": 3}
MAX_NIVEL = 150


# ------------------------------------------------------------------ catálogos y texto
class Catalogos:
    def __init__(self, directorio):
        c = lambda n: json.load(open(os.path.join(directorio, n + ".json"), encoding="utf-8"))
        self.species = {s["id"]: s for s in c("species") if s["name"].strip()}
        self.moves = {m["id"]: m for m in c("moves")}
        self.items = {i["id"]: i for i in c("items")}
        self.abilities = {a["id"]: a for a in c("abilities")}
        self.experience = c("experience")
        self.directorio = directorio
        self.formas_por_id = {}
        raiz = os.path.abspath(os.path.join(directorio, "..", "..", "..", ".."))
        forms_path = os.path.join(raiz, "data", "tre", "oleada2", "forms_index_tre.json")
        if os.path.isfile(forms_path):
            try:
                with open(forms_path, encoding="utf-8") as f:
                    for species_row in json.load(f):
                        for form in species_row.get("forms") or []:
                            form_id = form.get("form_id")
                            if form_id is not None:
                                self.formas_por_id[int(form_id)] = {
                                    "name": form.get("name") or species_row["name"],
                                    "species_id": species_row["species_id"],
                                    "form_key": form.get("form_key") or "base",
                                }
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                self.formas_por_id = {}

    def nombre(self, tabla, id_):
        x = getattr(self, tabla).get(id_)
        return x["name"] if x else None

    def nombre_forma(self, id_):
        form = self.formas_por_id.get(int(id_))
        if form:
            return form["name"]
        species = self.species.get(int(id_))
        return species["name"] if species else None

    def forma(self, id_):
        return self.formas_por_id.get(int(id_))


def cargar_charmap(ruta):
    dec = {}
    for linea in open(ruta, encoding="utf-8"):
        m = re.match(r"^'(.*)'\s*=\s*([0-9A-Fa-f]{2})\s*$", linea.rstrip("\n"))
        if m and int(m.group(2), 16) not in dec:    # el archivo trae primero la tabla española: gana la primera
            dec[int(m.group(2), 16)] = m.group(1)
    return dec


def texto(buf, charmap):
    s = ""
    for x in buf:
        if x == 0xFF:
            break
        s += charmap.get(x, "{%02x}" % x)
    return s


def norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or ""))
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


# ------------------------------------------------------------------ sectores
def checksum_sector(datos):
    s = 0
    for i in range(0, len(datos), 4):
        s = (s + struct.unpack_from("<I", datos, i)[0]) & 0xFFFFFFFF
    return ((s >> 16) + (s & 0xFFFF)) & 0xFFFF


def leer_sectores(d):
    """Reconstruye el flujo (ids 0..27 por orden de id). Devuelve (flujo, info_sectores, advertencias)."""
    adv, cand = [], {}
    if len(d) < 32 * SECTOR:
        raise ValueError(f"archivo de {len(d)} bytes: se esperan al menos {32 * SECTOR}")
    if len(d) not in (0x20000, 0x20010):
        adv.append(f"tamaño inesperado: {len(d)} bytes (se esperan 131072, o 131088 con reloj)")
    for fis in range(32):
        s = d[fis * SECTOR:(fis + 1) * SECTOR]
        sid, ck, firma, cont = struct.unpack_from("<HHII", s, 0xFF4)
        if firma != FIRMA or sid >= N_IDS:
            continue
        datos = s[:DATA]
        vacio = not any(datos)
        ok = (ck == 0 and vacio) or (ck == checksum_sector(datos))
        cand.setdefault(sid, []).append(dict(id=sid, fisico=fis, contador=cont, checksum=ck, checksum_ok=ok, vacio=vacio, datos=datos))
    info, partes = [], []
    for sid in range(N_IDS):
        if sid not in cand:
            adv.append(f"falta el sector id {sid}")
            partes.append(b"\0" * DATA)
            info.append(dict(id=sid, presente=False))
            continue
        # Sectores en blanco de fábrica (todo ceros, contador 0) no cuentan como copias del guardado.
        reales = [c for c in cand[sid] if not (c["vacio"] and c["contador"] == 0)] or cand[sid]
        validos = [c for c in reales if c["checksum_ok"]]
        if len(reales) > 1:
            adv.append(f"sector id {sid} repetido ({len(reales)} copias): se usa la de mayor contador válida")
        elegido = max(validos or reales, key=lambda c: c["contador"])
        if not elegido["checksum_ok"]:
            adv.append(f"sector id {sid}: checksum inválido (guardado {elegido['checksum']:#06x})")
        partes.append(elegido["datos"])
        info.append({k: v for k, v in elegido.items() if k != "datos"} | {"presente": True})
    conts = {i["contador"] for i in info if i.get("presente")}
    if len(conts) > 1:
        adv.append(f"los sectores no comparten contador de guardado: {sorted(conts)}")
    return b"".join(partes), info, adv


# ------------------------------------------------------------------ Pokémon
def descifrar(b):
    pid, oid = struct.unpack_from("<II", b, 0)
    clave = pid ^ oid
    dec = b"".join(struct.pack("<I", struct.unpack_from("<I", b, 0x20 + i)[0] ^ clave) for i in range(0, 48, 4))
    sub = {TIPO[c]: dec[p * 12:(p + 1) * 12] for p, c in enumerate(ORDEN[pid % 24])}
    return sub, sum(struct.unpack("<24H", dec)) & 0xFFFF, struct.unpack_from("<H", b, 0x1C)[0]


def stats_calculados(base, nivel, ivs, evs, naturaleza):
    """Fórmula del juego (la misma del codificador de la ROM). Orden de naturaleza: atk, def, spe, spa, spd."""
    sube, baja = naturaleza // 5, naturaleza % 5
    out = {"hp": ((2 * base["hp"] + ivs["hp"] + evs["hp"] // 4) * nivel) // 100 + nivel + 10}
    for i, k in enumerate(("atk", "def", "spe", "spa", "spd")):
        n = ((2 * base[k] + ivs[k] + evs[k] // 4) * nivel) // 100 + 5
        if sube != baja:
            n = n * 110 // 100 if i == sube else n * 90 // 100 if i == baja else n
        out[k] = n
    return out


def nivel_por_experiencia(cat, especie, exp):
    """Igual que GetLevelFromBoxMonExp: sube mientras tabla[nivel] <= exp."""
    tabla = cat.experience[especie["growthRate"]]
    nivel = 1
    while nivel <= MAX_NIVEL and tabla[nivel] <= exp:
        nivel += 1
    return nivel - 1


def decodificar(b, cat, charmap):
    """Decodifica 80 bytes (o 100 si es formato equipo). Devuelve (estado, registro)."""
    if not any(b[:BOX]):
        return "vacio", None
    sub, ck, ck_guardado = descifrar(b)
    pid, oid = struct.unpack_from("<II", b, 0)
    r = dict(pid=pid, oid=oid, checksum=ck_guardado, checksum_calculado=ck)
    if ck != ck_guardado:
        r["motivo"] = "el checksum de los 48 bytes descifrados no coincide con el de la cabecera"
        return "checksum_invalido", r
    g, a, e, m = sub[0], sub[1], sub[2], sub[3]
    sp_raw, item_raw, exp_word, pp_bonus, amistad, bola_word = struct.unpack("<HHIBBH", g)
    especie_id = sp_raw & 0x7FF
    banderas, idioma_byte = b[0x13], b[0x12]
    r.update(especie_id=especie_id, tera=sp_raw >> 11, item=item_raw & 0x7FF, item_bits_altos=item_raw >> 11,
             exp=exp_word & 0xFFFFFF, pp_bonus=pp_bonus, amistad=amistad,
             idioma=idioma_byte & 7, modificador_naturaleza=idioma_byte >> 3,
             huevo=bool(banderas & 4), huevo_malo=bool(banderas & 1), tiene_especie=bool(banderas & 2))
    if especie_id not in cat.species:
        r["motivo"] = f"id de especie {especie_id} no existe en el catálogo de la ROM"
        return "especie_invalida", r
    nick = bytearray(b[8:18]) + bytes([(exp_word >> 24) & 0xFF, (bola_word >> 6) & 0xFF])   # 12 caracteres
    r["apodo"] = texto(nick, charmap)
    r["ot"] = texto(b[0x14:0x1B], charmap)
    r["movimientos"] = [x & 0x7FF for x in struct.unpack("<4H", a[:8]) if x & 0x7FF]
    r["evs"] = dict(zip(STATS, e[:6]))
    w_iv = struct.unpack_from("<I", m, 4)[0]
    r["ivs"] = dict(zip(STATS, ((w_iv >> (5 * i)) & 31 for i in range(6))))
    w_cinta = struct.unpack_from("<I", m, 8)[0]
    r["slot_habilidad_guardado"] = (w_cinta >> 29) & 3
    word_1e = struct.unpack_from("<H", b, 0x1E)[0]
    r["shiny_modificador"] = bool((word_1e >> 14) & 1)
    r["valor_shiny"] = (oid >> 16) ^ (oid & 0xFFFF) ^ (pid >> 16) ^ (pid & 0xFFFF)
    if len(b) >= PARTY:
        r["nivel_equipo"] = b[0x54]
        r["stats_guardados"] = dict(zip(("hp", "atk", "def", "spe", "spa", "spd"),
                                        (lambda t: (t[1], t[2], t[3], t[4], t[5], t[6]))(struct.unpack_from("<7H", b, 0x56))))
    return ("huevo" if r["huevo"] else "valido"), r


def resolver(r, cat, ubicacion):
    """Completa un registro válido: nivel, naturaleza, habilidad, género, spec. Devuelve el Pokémon exportable."""
    sp = cat.species[r["especie_id"]]
    base = sp["baseStats"]
    nombre_forma = cat.nombre_forma(r["especie_id"])
    forma = cat.forma(r["especie_id"]) or {}
    adv = []
    # --- nivel
    nivel_exp = nivel_por_experiencia(cat, sp, r["exp"])
    if "nivel_equipo" in r:
        nivel, nivel_origen = r["nivel_equipo"], "equipo"
        if nivel != nivel_exp:
            adv.append(f"nivel guardado {nivel} distinto del que da la experiencia ({nivel_exp})")
    else:
        nivel, nivel_origen = nivel_exp, "experiencia"
    # --- naturaleza: (personalidad % 25) XOR modificador (byte 0x12 >> 3); medido en 12/12 del equipo, ver INFORME
    por_pers = r["pid"] % 25
    nat = por_pers ^ r["modificador_naturaleza"]
    nat_detalle = dict(personalidad=por_pers, modificador=r["modificador_naturaleza"], formula="(pid%25) XOR (byte0x12>>3)")
    nat_origen = "verificado"
    if nat >= 25:
        adv.append(f"naturaleza fuera de rango ({nat}): se usa la de la personalidad")
        nat, nat_origen = por_pers, "personalidad"
        nat_detalle["contraste_stats"] = "formula_invalida"
    elif "stats_guardados" in r:
        por_stats = [n for n in range(25) if stats_calculados(base, nivel, r["ivs"], r["evs"], n) == r["stats_guardados"]]
        nat_detalle["por_stats"] = por_stats
        if nat in por_stats:
            nat_detalle["contraste_stats"] = "coincide" + (" (ambigua: varias naturalezas dan los mismos stats)" if len(por_stats) > 1 else "")
        elif len(por_stats) == 1:
            adv.append(f"la fórmula da {NATURES_ES[nat]} pero los stats guardados solo cuadran con {NATURES_ES[por_stats[0]]}: se usa la de los stats")
            nat, nat_origen = por_stats[0], "stats"
            nat_detalle["contraste_stats"] = "discrepa"
        else:
            nat_detalle["contraste_stats"] = "ninguna naturaleza reproduce los stats guardados"
            adv.append("los stats guardados no coinciden con ninguna naturaleza")
    else:
        nat_detalle["contraste_stats"] = "no_disponible (el box mon no guarda stats)"
    # --- habilidad: bits 29-30 de la última palabra de M. Slot vacío -> la ROM usa el slot 0 (medido).
    slot = r["slot_habilidad_guardado"]
    lista = sp["abilities"]
    hab_origen = "verificado"
    if slot > 2:
        adv.append(f"slot de habilidad inválido ({slot}): se usa el 0")
        efectivo, hab_origen = 0, "personalidad"
    else:
        efectivo = slot if lista[slot] else 0
    hab = dict(slot_guardado=slot, slot_efectivo=efectivo, id=lista[efectivo], nombre=cat.nombre("abilities", lista[efectivo]),
               vacio_cae_al_0=bool(slot <= 2 and not lista[slot]))
    # --- género (misma regla que el juego) y shiny
    ratio = sp["genderRatio"]
    genero = "" if ratio == 255 else "M" if ratio == 0 else "F" if ratio == 254 else ("F" if (r["pid"] & 0xFF) < ratio else "M")
    shiny = r["shiny_modificador"] or r["valor_shiny"] < 8
    apodo = "" if norm(r["apodo"]) in (norm(sp["name"]), "") else r["apodo"]
    spec = dict(species=r["especie_id"], level=nivel, item=r["item"], moves=(r["movimientos"] + [0, 0, 0, 0])[:4],
                abilitySlot=efectivo, nature=nat, shiny=bool(shiny), gender=genero, nickname=apodo,
                friendship=r["amistad"], ppBonuses=r["pp_bonus"], seed=0, ivs=r["ivs"], evs=r["evs"])
    problemas = []
    if not 1 <= nivel <= MAX_NIVEL:
        problemas.append(f"nivel fuera de rango ({nivel})")
    if r["tiene_especie"] is False:
        problemas.append("la bandera hasSpecies está apagada")
    if sum(r["evs"].values()) > 510:
        problemas.append(f"EVs suman {sum(r['evs'].values())} (>510)")
    if r["item_bits_altos"]:
        adv.append(f"el objeto tiene bits altos distintos de 0 ({r['item_bits_altos']}); se usan los 11 bajos")
    if any(m not in cat.moves for m in r["movimientos"]):
        problemas.append("movimiento fuera del catálogo")
    if r["item"] and r["item"] not in cat.items:
        problemas.append("objeto fuera del catálogo")
    return dict(
        ubicacion=ubicacion, estado="datos_invalidos" if problemas else "valido",
        nombre=nombre_forma or sp["name"], especie_id=r["especie_id"], apodo=r["apodo"],
        forma=dict(id=r["especie_id"], nombre=nombre_forma or sp["name"],
                   especie_base=forma.get("species_id") or r["especie_id"],
                   clave=forma.get("form_key") or "base"),
        spec=spec,
        origen=dict(naturaleza=nat_origen, habilidad=hab_origen, nivel=nivel_origen),
        naturaleza=dict(indice=nat, nombre=NATURES_ES[nat] if nat < 25 else None, **nat_detalle),
        habilidad=hab,
        meta=dict(personalidad=r["pid"], id_entrenador=r["oid"], ot=r["ot"], idioma=r["idioma"], tera=r["tera"], exp=r["exp"],
                  objeto=cat.nombre("items", r["item"]) if r["item"] else None,
                  movimientos=[cat.nombre("moves", m) for m in r["movimientos"]],
                  shiny_modificador=r["shiny_modificador"], valor_shiny=r["valor_shiny"],
                  stats_guardados=r.get("stats_guardados"), checksum_ok=True),
        problemas=problemas, advertencias=adv)


# ------------------------------------------------------------------ lectura completa
def leer_save(ruta, cat, charmap):
    d = open(ruta, "rb").read()
    flujo, sectores, adv = leer_sectores(d)
    pokes, no_validos, vacios = [], [], 0

    def procesar(bloque, ubic):
        nonlocal vacios
        estado, r = decodificar(bloque, cat, charmap)
        if estado == "vacio":
            vacios += 1
            return
        if estado in ("valido", "huevo"):
            p = resolver(r, cat, ubic)
            if estado == "huevo":
                p["estado"] = "huevo"
                p["motivo"] = "es un huevo: no puede combatir, no se exporta como spec"
                p.pop("spec")
            (pokes if p["estado"] in ("valido",) else no_validos).append(p)
            return
        no_validos.append(dict(ubicacion=ubic, estado=estado, motivo=r.get("motivo"),
                               meta=dict(personalidad=r["pid"], id_entrenador=r["oid"], especie_id=r.get("especie_id"))))

    # equipo
    n = struct.unpack_from("<I", flujo, OFF_EQUIPO)[0]
    if n > 6:
        adv.append(f"contador de equipo inválido ({n})")
        n = 0
    for i in range(n):
        procesar(flujo[OFF_EQUIPO + 4 + PARTY * i: OFF_EQUIPO + 4 + PARTY * (i + 1)], dict(tipo="equipo", posicion=i))
    # cajas
    caja_actual = struct.unpack_from("<I", flujo, OFF_PC)[0]
    for k in range(CAJAS * SLOTS):
        o = OFF_PC + 4 + BOX * k
        procesar(flujo[o:o + BOX], dict(tipo="caja", caja=k // SLOTS + 1, slot=k % SLOTS + 1, offset_flujo=o))
    # extras: Pokémon con checksum válido fuera del equipo y de la rejilla de cajas
    ocupado = [(OFF_EQUIPO, OFF_EQUIPO + 4 + 6 * PARTY), (OFF_PC, OFF_PC + 4 + CAJAS * SLOTS * BOX)]
    o = 0
    while o + BOX <= len(flujo):
        if any(a <= o < b or a < o + BOX <= b for a, b in ocupado):
            o += 4
            continue
        bloque = flujo[o:o + BOX]
        if any(bloque) and bloque[0x13] & 2 and not bloque[0x13] & 0xF8 and (bloque[0x12] & 7) in range(1, 8):
            estado, r = decodificar(flujo[o:o + PARTY] if o + PARTY <= len(flujo) else bloque, cat, charmap)
            formato_equipo = False
            if estado in ("valido", "huevo"):
                lv = flujo[o + 0x54]
                formato_equipo = 1 <= lv <= MAX_NIVEL and struct.unpack_from("<H", flujo, o + 0x58)[0] > 0
                if not formato_equipo:
                    estado, r = decodificar(bloque, cat, charmap)
                sid, off = o // DATA, o % DATA
                ubic = dict(tipo="extra", sector_id=sid, offset_sector=off, offset_flujo=o,
                            formato="equipo_100B" if formato_equipo else "box_80B",
                            nota="ubicación no identificada (¿guardería u otra estructura?): NO VERIFICADO")
                p = resolver(r, cat, ubic)
                p["estado"] = "huevo" if estado == "huevo" else p["estado"]
                (pokes if p["estado"] == "valido" else no_validos).append(p)
                ocupado.append((o, o + (PARTY if formato_equipo else BOX)))
                o += PARTY if formato_equipo else BOX
                continue
        o += 4
    resumen = dict(
        equipo=sum(1 for p in pokes if p["ubicacion"]["tipo"] == "equipo"),
        cajas_validos=sum(1 for p in pokes if p["ubicacion"]["tipo"] == "caja"),
        extras_validos=sum(1 for p in pokes if p["ubicacion"]["tipo"] == "extra"),
        slots_vacios=vacios, no_validos=len(no_validos), exportables=len(pokes),
        caja_actual=caja_actual + 1, cajas=CAJAS, slots_por_caja=SLOTS)
    return dict(
        savtool="1.0", archivo=os.path.basename(ruta), sha1=hashlib.sha1(d).hexdigest(),
        sectores=[{k: v for k, v in s.items()} for s in sectores], advertencias=adv, resumen=resumen,
        pokemon=pokes, no_validos=no_validos)


# ------------------------------------------------------------------ salida
def tabla(res):
    filas = []
    for p in res["pokemon"] + res["no_validos"]:
        u = p["ubicacion"]
        lugar = {"equipo": lambda: f"equipo {u['posicion'] + 1}", "caja": lambda: f"caja {u['caja']} slot {u['slot']}",
                 "extra": lambda: f"extra (sector {u['sector_id']}+{u['offset_sector']})"}[u["tipo"]]()
        if "spec" in p:
            s = p["spec"]
            filas.append(f"{lugar:28s} {p['nombre']:16s} nv{s['level']:>3d}  {p['naturaleza']['nombre']:9s} hab: {p['habilidad']['nombre']}"
                         f" (slot {p['habilidad']['slot_efectivo']})  [{p['estado']}]")
        else:
            filas.append(f"{lugar:28s} {p.get('nombre', '?'):16s} [{p['estado']}] {p.get('motivo', '')}")
    return "\n".join(filas)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("sav")
    ap.add_argument("--catalogos", default=os.path.join(os.environ.get("TRE_SIM", ""), "out", "catalogos"),
                    help="carpeta con species.json, moves.json, items.json, abilities.json, experience.json (por defecto $TRE_SIM/out/catalogos)")
    ap.add_argument("--charmap", help="charmap_es.txt (por defecto: ../simulador-tre/tools/ junto a los catálogos)")
    ap.add_argument("--json", help="escribe el resultado completo en este archivo ('-' = salida estándar)")
    ap.add_argument("--specs", help="escribe solo la lista de specs exportables (array JSON; '-' = salida estándar)")
    ap.add_argument("--tabla", action="store_true", help="imprime una tabla legible")
    a = ap.parse_args(argv)
    charmap_ruta = a.charmap or os.path.join(a.catalogos, "..", "..", "tools", "charmap_es.txt")
    res = leer_save(a.sav, Catalogos(a.catalogos), cargar_charmap(charmap_ruta))
    def salida(obj, destino):
        if destino == "-":
            json.dump(obj, sys.stdout, ensure_ascii=False, indent=1)
        else:
            json.dump(obj, open(destino, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.json:
        salida(res, a.json)
    if a.specs:
        salida([p["spec"] for p in res["pokemon"]], a.specs)
    if a.tabla or not (a.json or a.specs):
        print(tabla(res))
    print(json.dumps(res["resumen"], ensure_ascii=False), file=sys.stderr)
    for w in res["advertencias"]:
        print("ADVERTENCIA:", w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
