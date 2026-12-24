#!/usr/bin/env python3
"""
Porydroid 3 – GUI web local (v0.9)
Uso:  python webapp.py
Luego abre en el navegador la URL que imprime (en Pydroid: el mismo dispositivo).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import traceback
import tempfile
from email import policy
from email.parser import BytesParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
sys.path.insert(0, str(ROOT))

os.environ.setdefault("PORYDROID_HOME", str(ROOT))
os.environ.setdefault("TRE_SIM", str(ROOT / "vendor" / "simulador-tre"))
os.environ.setdefault("PORYBATTLE_DRIVER", str(ROOT / "vendor" / "porybattle_rom" / "driver.js"))
DEFAULT_ROM = ROOT / "PkmnTeamRocket.gba"
if DEFAULT_ROM.is_file():
    os.environ.setdefault("TRE_ROM", str(DEFAULT_ROM))

UPLOAD_DIR = ROOT / "uploads" / "porybattle"
UPLOAD_CONFIG = UPLOAD_DIR / "config.json"
MAX_UPLOAD_BODY = 33 * 1024 * 1024

from core import dex_detalle as tre_api  # noqa: E402  (ficha de la Dex, base)
from core.hidden_mons import is_hidden  # noqa: E402
from core.data_loader import DataLoader  # noqa: E402
from core import boss_names  # noqa: E402

# --- PBS data (ES) ---
_ABILITIES_ES = None
_MOVES_ES = None
_POKEDEX_ES = None
_MOVE_LEARNERS = None

def _load_json_data(name):
    p = ROOT / "data" / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}

def get_abilities_es():
    global _ABILITIES_ES
    if _ABILITIES_ES is None:
        _ABILITIES_ES = _load_json_data("abilities_es.json")
    return _ABILITIES_ES

def get_moves_es():
    global _MOVES_ES
    if _MOVES_ES is None:
        _MOVES_ES = _load_json_data("moves_es.json")
    return _MOVES_ES

def get_pokedex_es():
    global _POKEDEX_ES
    if _POKEDEX_ES is None:
        _POKEDEX_ES = _load_json_data("pokedex_es.json")
    return _POKEDEX_ES

_TRE_DEX = None
_PBS_NORM = None

_SHOWDOWN_LS = None
_TRE_HIGH = None

def get_showdown_ls():
    """Learnsets de Showdown: retirados de la base (solo cubrían especies fuera de TRE). Vacío = sin respaldo."""
    return {}

def get_tre_high_moves():
    global _TRE_HIGH
    if _TRE_HIGH is None:
        _TRE_HIGH = _load_json_data("tre_high_level_moves.json")
    return _TRE_HIGH

def get_tre_dex():
    global _TRE_DEX
    if _TRE_DEX is None:
        _TRE_DEX = _load_json_data("tre_dex_index.json")
    return _TRE_DEX

def get_pbs_norm():
    """Texto de la Dex por especie TRE (sustituye a pokedex_es_norm.json, retirado de la base)."""
    global _PBS_NORM
    if _PBS_NORM is None:
        _PBS_NORM = _load_json_data("tre/dex_texto_tre.json") or {}
    return _PBS_NORM

def _norm_mon(s):
    import re
    s = (s or "").lower().strip().replace("♀","f").replace("♂","m")
    return re.sub(r"[^a-z0-9]+", "", s)

def get_move_learners():
    global _MOVE_LEARNERS
    if _MOVE_LEARNERS is None:
        _MOVE_LEARNERS = _load_json_data("move_learners.json")
    return _MOVE_LEARNERS

from core.persist import (  # noqa: E402
    get_recents, load_last_analysis, list_builds, list_teams,
    load_build, load_team, save_build, save_team, save_last_analysis,
    delete_build, delete_team, compare_builds, compare_teams,
)


def _json(handler, code, obj):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler):
    n = int(handler.headers.get("Content-Length") or 0)
    if n <= 0:
        return {}
    raw = handler.rfile.read(n)
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


class UploadError(ValueError):
    pass


def _load_upload_config():
    if not UPLOAD_CONFIG.exists():
        return {}
    try:
        data = json.loads(UPLOAD_CONFIG.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise UploadError("configuración de archivos inválida") from exc
    return data if isinstance(data, dict) else {}


def _write_json_atomic(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_upload_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _move_upload_atomic(path: Path, source: Path):
    try:
        os.replace(source, path)
    except OSError:
        try:
            source.unlink()
        except OSError:
            pass
        raise


class _LimitedReader:
    def __init__(self, raw, remaining: int):
        self.raw = raw
        self.remaining = remaining
        self._pushback = b""

    def prepend(self, data: bytes):
        self._pushback = data + self._pushback

    def read(self, size: int = -1) -> bytes:
        chunks = []
        if self._pushback:
            if size < 0:
                chunks.append(self._pushback)
                self._pushback = b""
            else:
                take = min(size, len(self._pushback))
                chunks.append(self._pushback[:take])
                self._pushback = self._pushback[take:]
                size -= take
        if size != 0 and self.remaining:
            take = self.remaining if size < 0 else min(size, self.remaining)
            data = self.raw.read(take)
            if data:
                chunks.append(data)
                self.remaining -= len(data)
        return b"".join(chunks)

    def readline(self, limit: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < limit:
            if self._pushback:
                pos = self._pushback.find(b"\n")
                take = min(limit - len(chunks), len(self._pushback))
                if pos >= 0 and pos < take:
                    take = pos + 1
                chunks.extend(self._pushback[:take])
                self._pushback = self._pushback[take:]
            elif self.remaining:
                take = min(limit - len(chunks), self.remaining)
                data = self.raw.readline(take)
                if not data:
                    break
                chunks.extend(data)
                self.remaining -= len(data)
            else:
                break
            if chunks.endswith(b"\n"):
                break
        return bytes(chunks)


def _multipart_headers(reader: _LimitedReader):
    raw = bytearray()
    while True:
        line = reader.readline(65537)
        if not line:
            raise UploadError("multipart incompleto")
        raw.extend(line)
        if len(raw) > 65536:
            raise UploadError("cabecera multipart demasiado grande")
        if line in (b"\r\n", b"\n"):
            break
        if not line.endswith(b"\n"):
            raise UploadError("cabecera multipart inválida")
    return BytesParser(policy=policy.default).parsebytes(bytes(raw))


def _multipart_payload(reader: _LimitedReader, delimiter: bytes, sink, max_size=None):
    buffer = b""
    size = 0
    while True:
        chunk = reader.read(65536)
        if not chunk:
            raise UploadError("contenido multipart incompleto")
        buffer += chunk
        pos = buffer.find(delimiter)
        if pos >= 0:
            payload = buffer[:pos]
            size += len(payload)
            if max_size is not None and size > max_size:
                raise UploadError("campo multipart demasiado grande")
            sink(payload)
            after = buffer[pos + len(delimiter):]
            while len(after) < 2:
                more = reader.read(2 - len(after))
                if not more:
                    raise UploadError("límite multipart incompleto")
                after += more
            if after.startswith(b"\r\n"):
                reader.prepend(after[2:])
                return False
            if after.startswith(b"--"):
                reader.prepend(after[2:])
                return True
            raise UploadError("límite multipart inválido")

        keep = len(delimiter) + 4
        if len(buffer) > keep:
            payload = buffer[:-keep]
            size += len(payload)
            if max_size is not None and size > max_size:
                raise UploadError("campo multipart demasiado grande")
            sink(payload)
            buffer = buffer[-keep:]


def _rehydrate_porybattle_files():
    try:
        config = _load_upload_config()
    except (OSError, UploadError):
        return
    rom = config.get("rom") or {}
    rom_path = rom.get("path")
    if rom_path and Path(rom_path).is_file():
        os.environ["TRE_ROM"] = str(rom_path)


_rehydrate_porybattle_files()


def _read_multipart(handler):
    content_type = handler.headers.get("Content-Type") or ""
    if not content_type.lower().startswith("multipart/form-data"):
        raise UploadError("se requiere multipart/form-data")
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError as exc:
        raise UploadError("Content-Length inválido") from exc
    if length <= 0:
        raise UploadError("archivo vacío")
    if length > MAX_UPLOAD_BODY:
        raise UploadError("archivo demasiado grande")
    from email.message import Message

    mime = Message()
    mime["content-type"] = content_type
    boundary = mime.get_boundary()
    if not boundary:
        raise UploadError("multipart inválido")
    try:
        boundary_bytes = boundary.encode("ascii")
    except UnicodeEncodeError as exc:
        raise UploadError("multipart inválido") from exc
    if b"\r" in boundary_bytes or b"\n" in boundary_bytes:
        raise UploadError("multipart inválido")

    reader = _LimitedReader(handler.rfile, length)
    first = reader.readline(8192)
    if first != b"--" + boundary_bytes + b"\r\n":
        raise UploadError("multipart inválido")

    fields = {}
    uploaded = None
    filename = ""
    delimiter = b"\r\n--" + boundary_bytes
    final = False
    while not final:
        headers = _multipart_headers(reader)
        name = headers.get_param("name", header="content-disposition")
        if name == "kind":
            payload = bytearray()
            final = _multipart_payload(
                reader, delimiter, payload.extend, max_size=1024 * 1024
            )
            fields[name] = bytes(payload).decode("utf-8", errors="strict")
        elif name == "file":
            filename = headers.get_filename() or ""
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".upload-", dir=UPLOAD_DIR)
            uploaded = Path(tmp)
            try:
                with os.fdopen(fd, "wb") as out:
                    final = _multipart_payload(reader, delimiter, out.write)
                    out.flush()
                    os.fsync(out.fileno())
            except Exception:
                try:
                    uploaded.unlink()
                except OSError:
                    pass
                raise
        else:
            final = _multipart_payload(reader, delimiter, lambda _: None)

    epilogue = reader.read()
    if epilogue.strip():
        raise UploadError("multipart inválido")
    if uploaded is None:
        raise UploadError("falta el archivo")
    return fields, filename, uploaded


def _safe_upload_name(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", base).strip("._")
    return safe[:80] or "archivo"


def _parse_tre_save(path: Path):
    import importlib.util

    savtool_path = ROOT / "tools" / "savtool.py"
    catalogos = ROOT / "vendor" / "simulador-tre" / "out" / "catalogos"
    charmap = ROOT / "vendor" / "simulador-tre" / "tools" / "charmap_es.txt"
    if not savtool_path.is_file() or not catalogos.is_dir() or not charmap.is_file():
        raise UploadError("faltan los catálogos TRE para leer el save")
    spec = importlib.util.spec_from_file_location("_porybattle_savtool", savtool_path)
    if spec is None or spec.loader is None:
        raise UploadError("no se pudo cargar el lector de saves")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cat = mod.Catalogos(str(catalogos))
    result = mod.leer_save(str(path), cat, mod.cargar_charmap(str(charmap)))
    specs = [p["spec"] for p in result.get("pokemon", []) if p.get("spec")]
    names = [
        (cat.species.get(s.get("species")) or {}).get("name") or str(s.get("species"))
        for s in specs
    ]
    return result, specs, names


def _porybattle_status():
    config = _load_upload_config()
    rom = config.get("rom") or {}
    save = config.get("save") or {}
    rom_path = Path(rom.get("path") or os.environ.get("TRE_ROM") or "")
    save_path = Path(save.get("path") or "")
    return {
        "rom": {
            "configured": rom_path.is_file(),
            "name": rom.get("name") or rom_path.name,
            "size": rom.get("size"),
            "cached": rom_path.is_file(),
            "ready": bool(rom_path.is_file() and os.environ.get("TRE_ROM")),
            "sha1": rom.get("sha1"),
        },
        "save": {
            "configured": save_path.is_file(),
            "name": save.get("name") or save_path.name,
            "size": save.get("size"),
            "specs": save.get("specs", 0),
            "names": save.get("names", []),
        },
        "tre_sim": bool(os.environ.get("TRE_SIM")),
        "porybattle_driver": bool(os.environ.get("PORYBATTLE_DRIVER")),
    }


def _porybattle_save_specs():
    config = _load_upload_config()
    save = config.get("save") or {}
    if not save.get("path") or not Path(save["path"]).is_file():
        raise UploadError("no hay un save configurado")
    full_path = UPLOAD_DIR / "save_full.json"
    specs_path = UPLOAD_DIR / "save_specs.json"
    if not full_path.is_file() and not specs_path.is_file():
        raise UploadError("no hay Pokémon disponibles para este save")
    catalog_dir = ROOT / "vendor" / "simulador-tre" / "out" / "catalogos"
    species_rows = json.loads((catalog_dir / "species.json").read_text(encoding="utf-8"))
    move_rows = json.loads((catalog_dir / "moves.json").read_text(encoding="utf-8"))
    item_rows = json.loads((catalog_dir / "items.json").read_text(encoding="utf-8"))
    ability_rows = json.loads((catalog_dir / "abilities.json").read_text(encoding="utf-8"))
    species_by_id = {row["id"]: row for row in species_rows}
    form_names = {}
    form_path = ROOT / "data" / "tre" / "oleada2" / "forms_index_tre.json"
    if form_path.is_file():
        for species_row in json.loads(form_path.read_text(encoding="utf-8")):
            for form in species_row.get("forms") or []:
                form_names[int(form["form_id"])] = form["name"]
    move_by_id = {row["id"]: row for row in move_rows}
    item_by_id = {row["id"]: row for row in item_rows}
    ability_by_id = {row["id"]: row for row in ability_rows}

    full = json.loads(full_path.read_text(encoding="utf-8")) if full_path.is_file() else {}
    rich_rows = [row for row in (full.get("pokemon") or []) if row.get("estado") == "valido"]
    if specs_path.is_file():
        specs = json.loads(specs_path.read_text(encoding="utf-8")).get("specs") or []
    else:
        specs = []
    rich_by_index = {index: row for index, row in enumerate(rich_rows)}
    pokemon = []
    for index, spec in enumerate(specs):
        rich = rich_by_index.get(index) or {}
        species = species_by_id.get(spec.get("species"))
        nature = rich.get("naturaleza") or {}
        habilidad = rich.get("habilidad") or {}
        meta = rich.get("meta") or {}
        location = rich.get("ubicacion") or {}
        move_ids = spec.get("moves") or []
        pokemon_moves = []
        for move_id in move_ids:
            move_row = move_by_id.get(move_id)
            pokemon_moves.append({
                "id": move_id,
                "name": move_row["name"] if move_row else str(move_id),
            })
        item = item_by_id.get(spec.get("item"))
        ability = ability_by_id.get(habilidad.get("id"))
        item_name = (item or {}).get("name") or ""
        if spec.get("item") in (None, 0) or item_name in ("", "????", "????????"):
            item_name = "Ninguno"
        meta_item = meta.get("objeto") or ""
        if meta_item in ("", "????", "????????"):
            meta_item = "Ninguno"
        pokemon.append({
            "index": index,
            "name": form_names.get(spec.get("species"), (species or {}).get("name") or rich.get("nombre") or str(spec.get("species"))),
            "nickname": rich.get("apodo") or form_names.get(spec.get("species"), rich.get("nombre") or ""),
            "level": spec.get("level", 1),
            "location": location,
            "nature": nature.get("nombre") or "",
            "natureIndex": spec.get("nature"),
            "item": {
                "id": spec.get("item"),
                "name": item_name if item_name != "Ninguno" else meta_item,
            },
            "ability": {
                "id": habilidad.get("id"),
                "name": habilidad.get("nombre") or (ability or {}).get("name") or "",
                "slot": habilidad.get("slot_efectivo"),
            },
            "gender": spec.get("gender") or "",
            "shiny": bool(spec.get("shiny") or meta.get("shiny_modificador")),
            "ivs": spec.get("ivs") or {},
            "evs": spec.get("evs") or {},
            "moves": pokemon_moves,
            "savedStats": (meta.get("stats_guardados") or {}),
            "baseStats": (species or {}).get("baseStats") or {},
            "types": (species or {}).get("types") or [],
            "category": (species or {}).get("category") or "",
            "levelUpMoves": (species or {}).get("levelUpMoves") or [],
            "teachableMoves": (species or {}).get("teachableMoves") or [],
            "eggMoves": (species or {}).get("eggMoves") or [],
            "spec": spec,
        })
    return {"pokemon": pokemon, "total": len(pokemon)}


def _showdown_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _parse_tre_evs(value):
    evs = {"hp": 0, "atk": 0, "def": 0, "spa": 0, "spd": 0, "spe": 0}
    aliases = {
        "ps": "hp", "hp": "hp", "vida": "hp",
        "at": "atk", "atq": "atk", "ataque": "atk", "atk": "atk",
        "def": "def", "defensa": "def",
        "vel": "spe", "velocidad": "spe", "spe": "spe",
        "atesp": "spa", "atqesp": "spa", "atataqueespecial": "spa",
        "especial": "spa", "spa": "spa",
        "defesp": "spd", "defensaespecial": "spd", "spd": "spd",
    }
    for match in re.findall(r"(\d+)\s*([A-Za-zÁÉÍÓÚáéíóú.\s]+)", str(value or ""), re.I):
        amount, label = match
        key = _showdown_key(label)
        if key in aliases:
            evs[aliases[key]] = int(amount)
    return evs


def _clamp_player_evs(team):
    keys = ("hp", "atk", "def", "spa", "spd", "spe")
    for mon in team or []:
        evs = {key: min(252, max(0, int((mon.get("evs") or {}).get(key, 0) or 0))) for key in keys}
        remaining = 510
        for key in keys:
            value = min(evs[key], remaining)
            evs[key] = value
            remaining -= value
        mon["evs"] = evs
    return team


def _porybattle_catalogs():
    catalog_dir = ROOT / "vendor" / "simulador-tre" / "out" / "catalogos"
    form_names = {}
    form_path = ROOT / "data" / "tre" / "oleada2" / "forms_index_tre.json"
    if form_path.is_file():
        for species_row in json.loads(form_path.read_text(encoding="utf-8")):
            for form in species_row.get("forms") or []:
                form_names[int(form["form_id"])] = form["name"]
    names = {}
    for kind in ("species", "moves", "abilities", "items"):
        path = catalog_dir / f"{kind}.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        if kind == "species":
            names[kind] = [
                {
                    "id": row["id"],
                    "name": form_names.get(row["id"], row["name"]),
                    "baseStats": row.get("baseStats") or {},
                    "types": row.get("types") or [],
                    "category": row.get("category"),
                    "natDex": row.get("natDex"),
                    "abilities": row.get("abilities") or [],
                    "levelUpMoves": row.get("levelUpMoves") or [],
                    "teachableMoves": row.get("teachableMoves") or [],
                    "eggMoves": row.get("eggMoves") or [],
                }
                for row in rows
            ]
        else:
            names[kind] = [{"id": row["id"], "name": row["name"]} for row in rows]

    nature_path = ROOT / "data" / "tre" / "oleada1" / "natures_tre.json"
    nature_rows = json.loads(nature_path.read_text(encoding="utf-8"))
    names["natures"] = [{"id": row["id"], "name": row["name"]} for row in nature_rows]

    abilities = json.loads((ROOT / "data" / "abilities_es.json").read_text(encoding="utf-8"))
    moves = json.loads((ROOT / "data" / "moves_es.json").read_text(encoding="utf-8"))
    names["abilityAliases"] = {
        _showdown_key(code): row["name"]
        for code, row in abilities.items()
        if row.get("name")
    }
    names["moveAliases"] = {
        _showdown_key(code): row["name"]
        for code, row in moves.items()
        if row.get("name")
    }

    showdown = json.loads(
        (ROOT / "data" / "tre" / "showdown" / "showdown_tables.json").read_text(encoding="utf-8")
    )
    names["itemAliases"] = {
        _showdown_key(row["en"]): spanish
        for spanish, row in (showdown.get("items") or {}).items()
        if row.get("en")
    }
    return names


def _porybattle_battle_dex():
    catalog_dir = ROOT / "vendor" / "simulador-tre" / "out" / "catalogos"
    species_rows = json.loads((catalog_dir / "species.json").read_text(encoding="utf-8"))
    move_rows = json.loads((catalog_dir / "moves.json").read_text(encoding="utf-8"))
    item_rows = json.loads((catalog_dir / "items.json").read_text(encoding="utf-8"))
    ability_rows = json.loads((catalog_dir / "abilities.json").read_text(encoding="utf-8"))
    species_by_id = {row["id"]: row for row in species_rows}
    ability_by_name = {_showdown_key(row["name"]): row for row in ability_rows}
    forms_path = ROOT / "data" / "tre" / "oleada2" / "forms_index_tre.json"
    form_index = json.loads(forms_path.read_text(encoding="utf-8")) if forms_path.is_file() else []
    forms_by_species = {row["species_id"]: row for row in form_index}
    base_by_name = {
        _showdown_key(row["name"]): species_by_id[row["species_id"]]
        for row in form_index
        if species_by_id.get(row["species_id"])
    }
    move_by_name = {
        _showdown_key(row["name"]): row
        for row in move_rows
    }
    item_by_name = {
        _showdown_key(row["name"]): row
        for row in item_rows
    }

    source = ROOT / "data" / "tre" / "jefes" / "jefes_hard_limpios.json"
    raw = json.loads(source.read_text(encoding="utf-8"))
    battles = []
    for battle in raw.get("battles", []):
        team = []
        for mon in battle.get("equipo", []):
            base_name = mon.get("especie") or mon.get("nombre") or ""
            species = base_by_name.get(_showdown_key(base_name))
            if not species:
                species = species_by_id.get(next((r["id"] for r in species_rows
                                                  if r["name"] == base_name), 0))
            if not species:
                continue

            species_id = species["id"]
            form_row = forms_by_species.get(species_id)
            if form_row:
                explicit_index = mon.get("forma_index")
                selected_form = None
                try:
                    explicit_index = int(explicit_index)
                except (TypeError, ValueError):
                    explicit_index = 0
                if explicit_index > 0 and explicit_index < len(form_row["forms"]):
                    selected_form = form_row["forms"][explicit_index]
                else:
                    candidate = str(mon.get("nombre") or "").strip().casefold()
                    selected_form = next(
                        (form for form in form_row["forms"][1:]
                         if str(form["name"]).strip().casefold() == candidate),
                        None,
                    )
                if selected_form:
                    selected_species = species_by_id.get(selected_form["form_id"])
                    if selected_species:
                        species = selected_species
                        species_id = selected_species["id"]

            moves = []
            for move_name in mon.get("movimientos", []):
                move = move_by_name.get(_showdown_key(move_name))
                if move:
                    moves.append(move["id"])
            item = item_by_name.get(_showdown_key(mon.get("objeto")))
            ability = ability_by_name.get(_showdown_key(mon.get("habilidad")))
            ability_slot = 0
            if ability:
                try:
                    ability_slot = (species.get("abilities") or []).index(ability["id"])
                except (ValueError, AttributeError):
                    ability_slot = 0
            name = mon.get("nombre") or species["name"]
            if mon.get("forma_index") in (0, None) and form_row:
                name = species["name"]
            team.append({
                "species": species_id,
                "level": int(mon.get("nivel") or 50),
                "item": item["id"] if item else 0,
                "moves": moves[:4],
                "abilitySlot": ability_slot,
                "ability": ability["name"] if ability else "",
                "nature": mon.get("naturaleza") or "Seria",
                "shiny": False,
                "gender": "",
                "nickname": name,
                "friendship": None,
                "ppBonuses": 0,
                "seed": battles.__len__(),
                "ivs": {"hp": 31, "atk": 31, "def": 31, "spe": 31, "spa": 31, "spd": 31},
                "evs": _parse_tre_evs(mon.get("evs")),
            })
        if team:
            battles.append({
                "id": battle.get("id"),
                "trainer": battle.get("entrenador") or "Entrenador",
                "place": battle.get("lugar") or "",
                "region": battle.get("region") or "",
                "season": battle.get("temporada"),
                "category": battle.get("categoria") or "",
                "difficulty": battle.get("dificultad") or "hard",
                "team": team,
            })
    return {"battles": battles, "total": len(battles)}


def _porybattle_settings_path():
    return UPLOAD_DIR / "settings.json"


def _porybattle_settings_load():
    path = _porybattle_settings_path()
    defaults = {
        "language": "es",
        "speed": "normal",
        "idleFrames": 0,
        "animations": True,
        "effects": True,
        "scanlines": True,
        "scale": "fit",
    }
    if not path.is_file():
        return defaults
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return defaults
    return {**defaults, **saved}


def _validate_porybattle_rom(path: Path):
    sim = os.environ.get("TRE_SIM")
    driver = os.environ.get("PORYBATTLE_DRIVER")
    if not sim or not Path(sim).is_dir():
        raise UploadError("faltan los archivos del simulador TRE")
    if not driver or not Path(driver).is_file():
        raise UploadError("falta el conductor PoryBattle-ROM")
    try:
        from plugins.porybattle.rom.porybattle_rom_client import RomBattleClient, RomError

        client = RomBattleClient(rom=str(path), sim=sim, driver=driver, timeout=30.0, init_timeout=120.0)
        client.init()
        client.close()
        return True
    except RomError as exc:
        raise UploadError(f"la ROM no pudo inicializarse: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise UploadError(f"la ROM no pudo cargarse: {exc}") from exc


def _handle_porybattle_upload(handler):
    uploaded = None
    try:
        fields, filename, data = _read_multipart(handler)
        uploaded = data
        kind = fields.get("kind", "")
        safe_name = _safe_upload_name(filename)
        if kind == "rom":
            if Path(safe_name).suffix.lower() != ".gba":
                raise UploadError("la ROM debe tener extensión .gba")
            size = uploaded.stat().st_size
            if not 8 * 1024 * 1024 <= size <= 32 * 1024 * 1024:
                raise UploadError("la ROM debe medir entre 8 MiB y 32 MiB")
            target = UPLOAD_DIR / "rom.gba"
            _move_upload_atomic(target, uploaded)
            uploaded = None
            os.environ["TRE_ROM"] = str(target)
            try:
                _validate_porybattle_rom(target)
            except UploadError:
                os.environ.pop("TRE_ROM", None)
                try:
                    target.unlink()
                except OSError:
                    pass
                raise
            config = _load_upload_config()
            config["rom"] = {
                "path": str(target),
                "name": safe_name,
                "size": size,
                "sha1": hashlib.sha1(target.read_bytes()).hexdigest(),
            }
            _write_json_atomic(UPLOAD_CONFIG, config)
            return _json(handler, 200, {
                "ok": True, "kind": "rom", "name": safe_name,
                "size": size, "configured": True,
            })
        if kind == "save":
            if Path(safe_name).suffix.lower() != ".sav":
                raise UploadError("el save debe tener extensión .sav")
            size = uploaded.stat().st_size
            if size not in (0x20000, 0x20010):
                raise UploadError("el save debe medir 131072 o 131088 bytes")
            target = UPLOAD_DIR / "save.sav"
            data = uploaded.read_bytes()
            _write_upload_atomic(target, data)
            result, specs, names = _parse_tre_save(target)
            _write_json_atomic(UPLOAD_DIR / "save_full.json", result)
            _write_json_atomic(UPLOAD_DIR / "save_specs.json", {"specs": specs})
            config = _load_upload_config()
            config["save"] = {
                "path": str(target), "name": safe_name, "size": len(data),
                "specs": len(specs), "names": names,
            }
            _write_json_atomic(UPLOAD_CONFIG, config)
            return _json(handler, 200, {
                "ok": True, "kind": "save", "name": safe_name,
                "size": len(data), "specs": len(specs), "names": names,
                "summary": result.get("resumen") or {},
            })
        raise UploadError("tipo de carga inválido")
    except UploadError as exc:
        return _json(handler, 400, {"error": str(exc)})
    except (OSError, UnicodeDecodeError, KeyError, ValueError) as exc:
        return _json(handler, 422, {"error": "no se pudo procesar el archivo", "detalle": str(exc)})
    finally:
        if uploaded is not None:
            try:
                uploaded.unlink()
            except OSError:
                pass


def _analisis_mod():
    """Módulo del plugin de Analista-Y (análisis individual y de equipo). Lanza error si no está instalado."""
    from core.plugins.host import get_host
    return get_host().module("analisis")


def _dispatch_plugin_route(handler, method, path, body):
    """Monta las rutas (ROUTES) de los plugins cargados. Devuelve True si atendió la petición."""
    from core.plugins.host import get_host
    for pid, mod in list(get_host()._mods.items()):
        rutas = getattr(mod, "ROUTES", None) or {}
        if path in rutas and rutas[path][0] == method:
            try:
                res = rutas[path][1](body or {})
                _json(handler, 200, res)
            except Exception as e:  # un plugin que falla no tumba el servidor
                _json(handler, 500, {"error": "plugin_fallo", "plugin": pid, "detalle": str(e)})
            return True
    return False


def _salud_dex():
    """Estado de la Dex para Gerente-Z: datos presentes, alias verificados y formas sin stats."""
    import json as _j
    from core import tre_store as S
    data = ROOT / "data"
    faltan = [f for f in ["tre/oleada1/species_tre.json", "tre/oleada1/natures_tre.json",
                          "tre/dex_texto_tre.json", "tre/reconciliacion/alias_formas_tre.json",
                          "tre/objetos/objetos_tre.json"] if not (data / f).exists()]
    ruta_esp = data / "tre/oleada1/species_tre.json"
    esp = _j.loads(ruta_esp.read_text(encoding="utf-8")) if ruta_esp.exists() else []
    formas_cero = [f["name"] for x in esp for f in x.get("forms", [])
                   if f.get("base_stats") and all(v == 0 for v in f["base_stats"].values())]
    alias = S._aliases_by_key()
    alias_n = sum(len(v) for v in alias.values())
    problemas = []
    if faltan: problemas.append("faltan datos: " + ", ".join(faltan))
    notas = []
    if formas_cero:
        # el índice bruto tiene ceros; el resolutor de la Dex completa estas formas al mostrarlas
        notas.append(f"{len(formas_cero)} formas del índice bruto con stats en cero (la Dex las resuelve desde su forma base)")
    return {"estado": "ok" if not problemas else "atencion", "problemas": problemas, "notas": notas,
            "especies": len(esp), "formas": sum(len(x.get("forms", [])) for x in esp),
            "alias_verificados": alias_n, "formas_stats_cero": formas_cero[:10]}


_BATTLES = {}
_ROM_BATTLES = {}


def _porybattle_demo_teams():
    path = ROOT / "data" / "porybattle_demo.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("player"), list) or not isinstance(data.get("enemy"), list):
        raise UploadError("equipos de demostración inválidos")
    return data


def _rom_battle_payload(client):
    state = client.state()
    legal_actions = client.legal_actions() if state.get("phase") in ("action", "party") else []
    frame = client.framebuffer()
    return {"state": state, "legal_actions": legal_actions, "frame": frame}


def _close_rom_battles():
    for client in list(_ROM_BATTLES.values()):
        try:
            client.close()
        except Exception:
            pass
    _ROM_BATTLES.clear()


class Handler(SimpleHTTPRequestHandler):
    # Puto el que lo lea

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, fmt, *args):
        # menos ruido
        if "/api/" in str(args[0] if args else ""):
            super().log_message(fmt, *args)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path.startswith("/vendor/simulador-tre/app/"):
            rel = path[len("/vendor/simulador-tre/app/"):]
            target = (ROOT / "vendor" / "simulador-tre" / "app" / rel).resolve()
            app_root = (ROOT / "vendor" / "simulador-tre" / "app").resolve()
            if app_root not in target.parents:
                return _json(self, 403, {"error": "ruta no permitida"})
            if not target.is_file():
                return _json(self, 404, {"error": "archivo no encontrado"})
            ct = "application/wasm" if target.suffix == ".wasm" else (
                "text/javascript" if target.suffix == ".js" else (
                    "text/css" if target.suffix == ".css" else "application/octet-stream"))
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(target.stat().st_size))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            try:
                with target.open("rb") as fh:
                    shutil.copyfileobj(fh, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if path == "/api/porybattle/rom/file":
            rom_path = Path(os.environ.get("TRE_ROM") or "")
            if not rom_path.is_file():
                return _json(self, 404, {"error": "ROM no configurada"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(rom_path.stat().st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                with rom_path.open("rb") as fh:
                    shutil.copyfileobj(fh, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if path == "/api/porybattle/status":
            try:
                return _json(self, 200, _porybattle_status())
            except (OSError, UploadError) as exc:
                return _json(self, 500, {"error": "estado_porybattle", "detalle": str(exc)})
        if path == "/api/porybattle/save/specs":
            try:
                return _json(self, 200, _porybattle_save_specs())
            except (OSError, UploadError, json.JSONDecodeError) as exc:
                return _json(self, 404, {"error": str(exc)})
        if path == "/api/porybattle/catalogs":
            try:
                return _json(self, 200, _porybattle_catalogs())
            except (OSError, json.JSONDecodeError) as exc:
                return _json(self, 500, {"error": "catálogos_porybattle", "detalle": str(exc)})
        if path == "/api/porybattle/battles":
            try:
                return _json(self, 200, _porybattle_battle_dex())
            except (OSError, json.JSONDecodeError) as exc:
                return _json(self, 500, {"error": "dex_combates", "detalle": str(exc)})
        if path == "/api/porybattle/settings":
            return _json(self, 200, _porybattle_settings_load())
        if path == "/api/salud":
            return _json(self, 200, _salud_dex())
        if _dispatch_plugin_route(self, "GET", path, {}):
            return

        try:
            if path == "/api/health":
                return _json(self, 200, {"ok": True, "version": "1.2", "name": "Porydroid"})

            if path == "/api/sprite_pack":
                try:
                    sp = ROOT / "data" / "sprite_pack.json"
                    if not sp.exists():
                        return _json(self, 404, {"error": "sprite_pack missing"})
                    data = json.loads(sp.read_text(encoding="utf-8"))
                    return _json(self, 200, data)
                except Exception as e:
                    return _json(self, 500, {"error": str(e)})

            if path == "/api/sprite_index":
                try:
                    import unicodedata, re as _re
                    def _fold(s):
                        s = str(s or "").lower()
                        s = unicodedata.normalize("NFD", s)
                        s = "".join(c for c in s if not unicodedata.combining(c))
                        return _re.sub(r"[^a-z0-9]+", "", s)

                    pack_path = ROOT / "data" / "sprite_pack.json"
                    if pack_path.exists():
                        pack = json.loads(pack_path.read_text(encoding="utf-8"))
                        pmap = pack.get("p") or {}
                        qname = unquote((qs.get("name") or [""])[0]).strip()
                        if qname:
                            hit = pmap.get(_fold(qname)) or pmap.get(qname.lower())
                            if hit:
                                entry = {
                                    "icon_index": hit[0],
                                    "sprite_index": hit[1],
                                    "name": hit[2] if len(hit) > 2 else qname,
                                }
                                return _json(self, 200, {"entry": entry, "name": qname})
                            return _json(self, 200, {"entry": None, "name": qname})
                        return _json(self, 200, {"count": len(pmap), "hint": "Use /api/sprite_pack"})

                    sp = ROOT / "data" / "sprite_index_tre.json"
                    data = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"by_name": {}}
                    qname = unquote((qs.get("name") or [""])[0]).strip().lower()
                    if qname:
                        bn = data.get("by_name") or {}
                        hit = bn.get(qname) or bn.get(qname.replace(" ", "")) or bn.get(_fold(qname))
                        return _json(self, 200, {"entry": hit, "name": qname})
                    if (qs.get("full") or [""])[0] in ("1", "true", "yes"):
                        return _json(self, 200, data)
                    return _json(self, 200, {"count": len(data.get("by_name") or {}), "hint": "Use /api/sprite_pack"})
                except Exception as e:
                    return _json(self, 500, {"error": str(e)})

            if path == "/api/abilities_catalog":
                from core import tre_store as _ts
                abs_ = _ts.abilities_catalog()
                q = (qs.get("q") or [""])[0].strip().lower()
                out = [x for x in abs_ if not q or q in x["name"].lower() or q in str(x.get("name_en") or "").lower()
                       or q in x["description"].lower()]
                out.sort(key=lambda x: x.get("name", ""))
                return _json(self, 200, {"abilities": out[:200], "total": len(abs_), "source": "store_tre"})

            if path == "/api/moves":
                from core import tre_store as _ts
                mvs = _ts.moves_catalog()
                q = (qs.get("q") or [""])[0].strip().lower()
                typ = (qs.get("type") or [""])[0].strip().upper()
                out = [m for m in mvs if (not typ or m["type"] == typ)
                       and (not q or q in m["name"].lower() or q in str(m.get("name_en") or "").lower() or q in m["description"].lower())]
                out.sort(key=lambda x: (-(x.get("power") or 0), x.get("name", "")))
                return _json(self, 200, {"moves": out[:150], "total": len(mvs), "source": "store_tre"})

            if path == "/api/move":
                from core import tre_store as _ts
                q = (qs.get("id") or [""])[0].strip()
                qk = re.sub(r"[^A-Z0-9]", "", q.upper())
                mv = _ts.move(q) or next((m for m in _ts._moves().values() if re.sub(r"[^A-Z0-9]", "", str(m.get("name_en") or "").upper()) == qk), None)
                if not mv:
                    return _json(self, 404, {"error": "movimiento no encontrado"})
                learners = [x for x in _ts.move_learners(mv["name"]) if not is_hidden(x)][:80]
                return _json(self, 200, {"move": _ts._move_ui(mv), "learners": learners, "source": "store_tre"})

            if path == "/api/item_icon_map":
                return _json(self, 200, {"map": _load_json_data("item_icon_map.json") or {}})

            if path == "/api/learnset":
                from core import tre_store as _ts
                name = (qs.get("name") or [""])[0].strip()
                if is_hidden(name):
                    return _json(self, 404, {"error": "no disponible"})
                r = _ts.resolve_form(name)
                sp_name = r["species"]["name"] if r else name   # la forma comparte el movepool de su especie
                ls = _ts.learnset_detailed(sp_name)
                return _json(self, 200, {"name": name, "species": sp_name, "moves": ls["moves"], "count": len(ls["moves"]),
                                         "found": ls["found"], "source": "store_tre"})

            if path == "/api/damage":
                # Pure damage calculator
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except Exception:
                    length = 0
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except Exception:
                    body = {}
                from core.type_chart import effectiveness, normalize_type, TYPES
                from core.base_mecanica import approx_damage, defensive_type_modifier, offensive_ability_modifiers, incoming_damage_modifiers

                def _i(k, d=0):
                    try: return int(body.get(k, d) or d)
                    except: return d
                def _f(k, d=1.0):
                    try: return float(body.get(k, d) or d)
                    except: return d
                def _s(k, d=""):
                    return str(body.get(k, d) or d).strip()

                level = max(1, min(125, _i("level", 50)))
                power = max(1, _i("power", 80))
                atk = max(1, _i("atk", 150))
                defense = max(1, _i("defense", 100))
                move_type = normalize_type(_s("move_type", "Normal"))
                cat = _s("category", "Physical")  # Physical/Special
                atk_types = [normalize_type(t) for t in (body.get("attacker_types") or []) if t]
                def_types = [normalize_type(t) for t in (body.get("defender_types") or []) if t]
                atk_ability = _s("atk_ability", "")
                def_ability = _s("def_ability", "")
                weather = _s("weather", "")  # sun rain sand hail
                terrain = _s("terrain", "")
                crit = bool(body.get("crit"))
                burned = bool(body.get("burned")) and cat.lower().startswith("phys")
                screens = bool(body.get("screens"))  # reflect/lightscreen simplified
                # STAB
                stab = 1.0
                if move_type in atk_types:
                    stab = 1.5
                    if atk_ability.lower() in ("adaptability", "adaptable"):
                        stab = 2.0
                # type effectiveness
                eff = 1.0
                for dt in (def_types or ["Normal"]):
                    eff *= effectiveness(move_type, dt)
                # ability defensive immunities / reductions
                if def_ability:
                    imm = defensive_type_modifier(def_ability, move_type)
                    if imm == 0.0:
                        eff = 0.0
                    else:
                        try:
                            eff *= float(imm)
                        except Exception:
                            pass
                    # incoming modifiers (multiscale etc) approximate at full HP
                    try:
                        eff *= float(incoming_damage_modifiers(def_ability, eff, True) or 1.0)
                    except Exception:
                        pass
                # offensive ability
                item_boost = _f("item_boost", 1.0)
                ability_boost = 1.0
                if atk_ability:
                    try:
                        om = offensive_ability_modifiers(atk_ability, move_type, power, stab)
                        # function may return dict or float depending on version
                        if isinstance(om, dict):
                            ability_boost = float(om.get("mult", 1.0) or 1.0)
                            if om.get("stab"):
                                stab = float(om["stab"])
                        else:
                            ability_boost = float(om or 1.0)
                    except Exception:
                        pass
                # weather
                if weather.lower() in ("sun", "sol", "harsh sunlight"):
                    if move_type == "Fire": ability_boost *= 1.5
                    if move_type == "Water": ability_boost *= 0.5
                elif weather.lower() in ("rain", "lluvia"):
                    if move_type == "Water": ability_boost *= 1.5
                    if move_type == "Fire": ability_boost *= 0.5
                # terrain simple
                if terrain.lower() in ("electric", "eléctrico", "electrico") and move_type == "Electric":
                    ability_boost *= 1.3
                elif terrain.lower() in ("grassy", "hierba") and move_type == "Grass":
                    ability_boost *= 1.3
                elif terrain.lower() in ("psychic", "psíquico", "psiquico") and move_type == "Psychic":
                    ability_boost *= 1.3
                # burn
                burn_mult = 0.5 if burned else 1.0
                # screens
                screen_mult = 0.5 if screens else 1.0
                # crit
                crit_mult = 1.5 if crit else 1.0

                dmg_base = approx_damage(level, atk, defense, power, stab=stab, type_eff=eff,
                                         item_boost=item_boost, ability_boost=ability_boost)
                dmg = int(dmg_base * burn_mult * screen_mult * crit_mult)
                # random range 0.85-1.00
                dmg_min = int(dmg * 0.85)
                dmg_max = int(dmg * 1.00)
                foe_hp = max(1, _i("foe_hp", 200))
                rolls = [max(1, int(dmg * (0.85 + i * 0.01))) for i in range(16)]
                formula = (
                    f"((((2*{level}/5+2)*{power}*{atk}/{defense})/50)+2)"
                    f" × STAB {stab} × Eff {eff} × Item {item_boost} × Hab {ability_boost}"
                    f" × Burn {burn_mult} × Scr {screen_mult} × Crit {crit_mult} × roll 0.85–1.00"
                )
                return _json(self, 200, {
                    "damage": dmg,
                    "min": dmg_min,
                    "max": dmg_max,
                    "rolls": rolls,
                    "formula": formula,
                    "stab": stab,
                    "effectiveness": eff,
                    "modifiers": {
                        "item": item_boost,
                        "ability": ability_boost,
                        "weather": 1.0,
                        "terrain": 1.0,
                        "burn": burn_mult,
                        "screens": screen_mult,
                        "crit": crit_mult,
                    },
                    "percent": {
                        "min": round(100.0 * dmg_min / foe_hp, 1),
                        "max": round(100.0 * dmg_max / foe_hp, 1),
                        "avg": round(100.0 * dmg / foe_hp, 1),
                    },
                    "ko": {
                        "ohko": dmg_min >= foe_hp,
                        "ohko_max": dmg_max >= foe_hp,
                        "2hko": dmg_min * 2 >= foe_hp,
                        "2hko_max": dmg_max * 2 >= foe_hp,
                    },
                    "types": TYPES,
                })

            if path == "/api/tre/mon":
                # Datos TRE (TREGuia): forma base, stats reconciliados y aprendibles reales
                from core import tre_store as _ts
                name = (qs.get("name") or [""])[0].strip()
                resolved = _ts.resolve_form(name)
                if not resolved:
                    return _json(self, 404, {"error": "especie TRE no encontrada", "name": name})
                species_name = resolved["species"].get("name") or name
                base = _ts.base_form(species_name)
                if not base:
                    return _json(self, 404, {"error": "especie TRE no encontrada", "name": name})
                selected = _ts.form_card(name) if resolved["form_index"] else None
                return _json(self, 200, {
                    "base": base,
                    "forms": _ts.form_options(species_name),
                    "selected": selected,
                    "selected_form": (selected or {}).get("form_name") or "",
                    **_ts.learnset_display(species_name),
                })

            if path == "/api/tre/species":
                from core import tre_store as _ts
                return _json(self, 200, {"species": _ts.species_list()})

            if path == "/api/tre/items":
                # Catálogo unificado de objetos TRE (icono + efecto + obtención + fuente)
                cat = json.loads((ROOT / "data" / "tre" / "objetos" / "objetos_tre.json").read_text(encoding="utf-8"))
                # Excluir etiquetas de categoría que no son objetos reales
                _PSEUDO = {"tablas de arceus", "tablas arceus", "gemas elementales", "gemas elementale",
                           "gemas", "tablas", "categoría", "categoria"}
                cat = [x for x in cat if (x.get("name") or "").strip().lower() not in _PSEUDO]
                q = (qs.get("q") or [""])[0].strip().lower()
                if q:
                    cat = [x for x in cat if q in (x.get("name") or "").lower()]
                return _json(self, 200, {"items": cat, "total": len(cat)})

            if path == "/api/pokedex_entry":
                name = (qs.get("name") or [""])[0].strip()
                if is_hidden(name):
                    return _json(self, 404, {"error": "no disponible"})
                key = _norm_mon(name)
                pbs_norm = get_pbs_norm()
                tre = get_tre_dex().get(key)
                if isinstance(tre, dict) and is_hidden(tre.get("name") or ""):
                    tre = None
                entry = pbs_norm.get(key)
                # try partial: strip form words
                if not entry:
                    for alt in [key.replace("bloodmoon",""), key.replace("mega",""), key.replace("alolan",""),
                                key.replace("galarian",""), key.replace("hisuian",""), key.replace("primal","")]:
                        if alt and alt in pbs_norm:
                            entry = pbs_norm[alt]; break
                if not entry and not tre:
                    # last: search contains
                    for k,v in pbs_norm.items():
                        if key and (key in k or k in key) and isinstance(v, dict) and v.get("name"):
                            entry = v; break
                abs_ = get_abilities_es()
                mvs = get_moves_es()
                ab_names = []
                # Prefer TRE abilities if present
                ab_src = []
                if tre:
                    for a in [tre.get("ab1"), tre.get("ab2"), tre.get("hab")]:
                        if a and str(a).strip():
                            ab_src.append((a, a == tre.get("hab")))
                elif entry:
                    for a in entry.get("abilities") or []:
                        ab_src.append((a, False))
                    for a in entry.get("hidden_abilities") or []:
                        ab_src.append((a, True))
                for a, hidden in ab_src:
                    aid = str(a).upper().replace(" ", "")
                    # map common spaced names
                    info = abs_.get(aid) or abs_.get(str(a).upper()) or {}
                    # try by English-ish id
                    if not info:
                        for k,v in abs_.items():
                            if v.get("name","").lower() == str(a).lower() or k.replace("_","") == aid:
                                info = v; break
                    ab_names.append({
                        "id": a,
                        "name": info.get("name") or a,
                        "description": info.get("description") or "",
                        "hidden": bool(hidden),
                    })
                lv_moves = []
                # Movimientos desde el learnset TRE (store), no desde el archivo legacy retirado
                from core import tre_store as _tsm
                _nm = (tre or {}).get("name") or key
                _ld = _tsm.learnset_display(_nm) or {}
                _nombre = lambda e: e if isinstance(e, str) else (e.get("name") or "")
                for _e in _ld.get("level_up") or []:
                    _e = {"name": _nombre(_e), "level": (_e.get("level", 0) if isinstance(_e, dict) else 0)}
                    _mv = _tsm.move(_e["name"]) or {}
                    _id = _tsm.norm(_e["name"])
                    lv_moves.append({"level": _e.get("level", 0), "move": _id, "name": _mv.get("name", _e.get("name", "")),
                                     "type": _mv.get("type"), "power": _mv.get("power"), "category": _mv.get("category"),
                                     "accuracy": _mv.get("accuracy"), "pp": _mv.get("pp"),
                                     "description": (mvs.get(_id) or {}).get("description", "")})
                for _e in _ld.get("tm") or []:
                    _nm2 = _nombre(_e)
                    _mv = _tsm.move(_nm2) or {}
                    _id = _tsm.norm(_nm2)
                    lv_moves.append({"level": 0, "move": _id, "how": "TM/Tutor", "name": _mv.get("name", _nm2),
                                     "type": _mv.get("type"), "power": _mv.get("power"), "category": _mv.get("category"),
                                     "description": (mvs.get(_id) or {}).get("description", "")})
                # stats: TRE first (correct order HP Atk Def SpA SpD Spe)
                stats = None
                if tre and tre.get("hp"):
                    stats = [tre["hp"], tre["atk"], tre["def"], tre["spa"], tre["spd"], tre["spe"]]
                elif entry and entry.get("base_stats"):
                    # Essentials: HP Atk Def Spe SpA SpD -> reorder to HP Atk Def SpA SpD Spe
                    bs = entry["base_stats"]
                    if len(bs) >= 6:
                        stats = [bs[0], bs[1], bs[2], bs[4], bs[5], bs[3]]
                types = []
                if tre:
                    types = [t for t in [tre.get("t1"), tre.get("t2")] if t]
                elif entry:
                    types = entry.get("types") or []
                obtencion = ""
                if tre and tre.get("catch"):
                    obtencion = tre["catch"]
                # also try existing obtencion.json via name
                out_entry = dict(entry or {})
                out_entry["name"] = (tre or {}).get("name") or out_entry.get("name") or name
                out_entry["types"] = types
                out_entry["base_stats_display"] = stats
                out_entry["pokedex"] = out_entry.get("pokedex") or ""
                out_entry["category"] = out_entry.get("category") or ""
                out_entry["tre_region"] = (tre or {}).get("region") or ""
                
                # Merge Showdown learnset (methods) + TRE high level
                mvs = get_moves_es()
                by_name_move = { (v.get("name") or "").lower(): k for k,v in mvs.items() if isinstance(v, dict) }
                METHOD_ES = {"L":"Nivel","M":"MT/MO/TR","T":"Tutor","E":"Huevo","S":"Evento","D":"Dream World","V":"Transferencia","R":"Restringido"}
                merged = []
                seen = set()
                for lm in lv_moves:
                    mid = lm.get("move") or ""
                    seen.add(str(mid).upper())
                    how = lm.get("how") or ""
                    lv = lm.get("level")
                    try:
                        lv_i = int(lv) if lv is not None else 0
                    except Exception:
                        lv_i = 0
                    if lv_i > 0:
                        method, label = "Nivel", f"Nivel {lv_i}"
                    elif lv_i == -1:
                        method, label = "Evolución", "Al evolucionar / previo"
                    elif how:
                        method, label = str(how), str(how)
                    else:
                        method, label = "PBS", "PBS"
                    merged.append({**lm, "method": method, "method_label": label, "source": "pbs"})
                mon_name = out_entry.get("name") or name
                high = get_tre_high_moves() or {}
                high_list = high.get(mon_name) or high.get(str(mon_name).title()) or []
                if not high_list:
                    for k,v in high.items():
                        if str(mon_name).lower() in k.lower() or k.lower() in str(mon_name).lower():
                            high_list = v
                            break
                for h in high_list:
                    move_es = h.get("move_es") or ""
                    mid = by_name_move.get(move_es.lower()) or move_es.upper().replace(" ", "")
                    if str(mid).upper() in seen:
                        continue
                    seen.add(str(mid).upper())
                    info = mvs.get(mid, {}) if mid in mvs else {}
                    if not info:
                        for k,v in mvs.items():
                            if isinstance(v,dict) and (v.get("name") or "").lower() == move_es.lower():
                                info = v; mid = k; break
                    merged.append({
                        "level": h.get("level"), "move": mid,
                        "name": info.get("name") or move_es,
                        "type": info.get("type"), "power": info.get("power"),
                        "category": info.get("category"), "accuracy": info.get("accuracy"),
                        "pp": info.get("pp"), "description": info.get("description") or "",
                        "method": "Nivel TRE", "method_label": f"Nivel {h.get('level')} (TRE)",
                        "source": "tre_high",
                    })
                slug = re.sub(r"[^a-z0-9]", "", (mon_name or "").lower())
                sd = (get_showdown_ls() or {}).get(slug) or (get_showdown_ls() or {}).get((mon_name or "").lower())
                if not sd:
                    base = re.sub(r"(mega|alolan|galarian|hisuian|gmax|totem).*", "", slug)
                    sd = (get_showdown_ls() or {}).get(base)
                if sd:
                    for ent in sd:
                        mid = ent.get("move")
                        if str(mid).upper() in seen:
                            continue
                        info = mvs.get(mid, {})
                        if not info:
                            for k,v in mvs.items():
                                if isinstance(v,dict) and k.replace("_","") == str(mid).replace("_",""):
                                    info = v; mid = k; break
                        sources = ent.get("sources") or []
                        primary = None
                        for s in sources:
                            if s.get("method") != "T":
                                primary = s
                                break
                        if not primary:
                            primary = sources[0] if sources else {"method": "?", "level": None}
                        meth = primary.get("method")
                        label = METHOD_ES.get(meth, meth)
                        if meth == "L" and primary.get("level") is not None:
                            label = f"Nivel {primary['level']} (Showdown)"
                        elif meth == "T":
                            label = "Tutor (no existe en TRE)"
                        merged.append({
                            "level": primary.get("level") if meth == "L" else 0,
                            "move": mid,
                            "name": info.get("name") or mid,
                            "type": info.get("type"), "power": info.get("power"),
                            "category": info.get("category"), "accuracy": info.get("accuracy"),
                            "pp": info.get("pp"), "description": info.get("description") or "",
                            "method": "Tutor" if meth == "T" else METHOD_ES.get(meth, meth or "Showdown"),
                            "method_label": label,
                            "source": "showdown",
                            "tutor_only": bool(meth == "T"),
                        })
                        seen.add(str(mid).upper())
                lv_moves = merged
                # === Migración a store TRE (fuente: capturas > doc > TREGuia) ===
                from core import tre_store as _ts
                card = _ts.form_card(name)
                if card:
                    out_entry["name"] = card["form_name"]
                    out_entry["species"] = card["species"]
                    out_entry["form_key"] = card["form_key"]
                    out_entry["types"] = card["types"]
                    out_entry["category"] = card["category"] or out_entry.get("category", "")
                    out_entry["dex_text"] = card["dex_text"]
                    out_entry["stats_source"] = card["stats_source"]
                    out_entry["source"] = card["source"]
                    st = card["base_stats"]
                    out_entry["base_stats_display"] = [st["hp"], st["atk"], st["def"], st["spa"], st["spd"], st["spe"]]
                    ab_names = [{"id": a["name"], "name": a["name"], "description": a["description"],
                                 "hidden": a["hidden"]} for a in card["abilities"]]
                    lm = card["learnset"]
                    lv_moves = (
                        [{"level": m["level"], "move": m["name"], "name": m["name"],
                          "method": "Nivel" if m["level"] > 0 else "Nivel 0 (verificar)",
                          "method_label": f"Nivel {m['level']}" if m["level"] > 0 else "Nivel 0 (verificar)",
                          "source": "treguia", "verify": m["verify"]} for m in lm["level_up"]]
                        + [{"level": 0, "move": t, "name": t, "method": "MT", "method_label": "MT",
                            "source": "treguia"} for t in lm["tm"]]
                        + [{"level": 0, "move": e, "name": e, "method": "Huevo", "method_label": "Huevo",
                            "source": "treguia"} for e in lm["egg"]]
                        + [{"level": 0, "move": h, "name": h, "method": "Herencia", "method_label": "Herencia",
                            "source": "treguia"} for h in lm.get("herencia", [])]
                    )
                return _json(self, 200, {
                    "entry": out_entry,
                    "tre": tre,
                    "abilities_detail": ab_names,
                    "level_moves_detail": lv_moves,
                    "obtencion": obtencion,
                })


            if path == "/api/seasons":
                loader = DataLoader()
                out = []
                for s in range(1, 6):
                    battles = loader.get_battles(s)
                    out.append({
                        "id": s,
                        "battles": len(battles),
                        "max_level": loader.max_level_in_season(s),
                    })
                return _json(self, 200, {"seasons": out})

            if path == "/api/search":
                q = (qs.get("q") or [""])[0]
                season = qs.get("season", [None])[0]
                season = int(season) if season not in (None, "", "null", "0") else None
                limit = int((qs.get("limit") or ["15"])[0])
                from core import tre_store as _ts
                hits = [h for h in _ts.search_names(q, limit=limit * 2) if not is_hidden(h)][:limit]
                # filter availability soft
                return _json(self, 200, {"results": hits})

            if path == "/api/plugins":
                from core.plugins.host import get_host as _gh
                h = _gh()
                return _json(self, 200, {"plugins": list(h.manifests.values()),
                                         "engines": sorted(h.engines), "readers": sorted(h.readers)})

            if path == "/api/plugins/analitica/stats":
                from core.plugins.host import get_host as _gh
                return _json(self, 200, _gh().readers["analitica"].stats())

            if path == "/api/battle/report":
                b = _BATTLES.get((qs.get("id") or [""])[0])
                if not b:
                    return _json(self, 404, {"error": "batalla no existe"})
                return _json(self, 200, {"winner": b.winner, "turns": b.turn, "finished": b.finished,
                                         "precision": b.precision_report()})

            if path == "/api/battle/log":
                b = _BATTLES.get((qs.get("id") or [""])[0])
                if not b:
                    return _json(self, 404, {"error": "batalla no existe"})
                return _json(self, 200, b.log())

            if path == "/api/dex":
                name = unquote((qs.get("name") or [""])[0])
                if is_hidden(name):
                    return _json(self, 404, {"error": "no disponible"})
                from core import tre_store as _ts
                dex = _ts.dex_payload(name)
                if dex is None:
                    # Fallback legacy solo para especies que no existen en TREGuia; queda marcado.
                    dex = DataLoader().get_pokemon(name)
                    if not dex:
                        return _json(self, 404, {"error": "no encontrado"})
                    dex = dict(dex, source="legacy_dex_json")
                detail = tre_api.get_pokemon_detail(name) if hasattr(tre_api, "get_pokemon_detail") else None
                return _json(self, 200, {"dex": dex, "detail": detail})

            if path == "/api/recents":
                return _json(self, 200, get_recents())

            if path == "/api/last":
                return _json(self, 200, load_last_analysis() or {})

            if path == "/api/builds":
                return _json(self, 200, {"builds": list_builds()})

            if path == "/api/teams":
                return _json(self, 200, {"teams": list_teams()})


            
            if path == "/api/items":
                items = []
                cats_out = []
                try:
                    p = ROOT / "data" / "pokemon_tre_items.json"
                    data = json.loads(p.read_text(encoding="utf-8"))
                    categorias = data.get("categorias") or {}
                    CAT_LABELS = {
                        "objetos_exclusivos_pokemon_especificos": "Exclusivos (no listar genérico)",
                        "objetos_competitivos_modificados": "Competitivos modificados",
                        "objetos_competitivos_estandar": "Competitivos estándar",
                        "potenciadores_tipo_20_por_ciento": "Potenciadores de tipo (+20%)",
                        "tablas_arceus_30_por_ciento": "Tablas Arceus (+30%)",
                        "bayas": "Bayas",
                        "megapiedras": "Megapiedras",
                        "objetos_z": "Movimientos Z / cristales",
                        "otros": "Otros",
                    }
                    def walk(node, label, cat_key, bucket):
                        if isinstance(node, list):
                            for it in node:
                                if isinstance(it, str):
                                    bucket.append({"name": it, "category": label, "category_key": cat_key, "effect": "", "obtencion": ""})
                                elif isinstance(it, dict):
                                    nm = it.get("nombre") or it.get("name")
                                    if nm:
                                        bucket.append({
                                            "name": nm, "category": label, "category_key": cat_key,
                                            "effect": it.get("efecto") or it.get("effect") or "",
                                            "obtencion": it.get("obtencion") or "",
                                        })
                        elif isinstance(node, dict):
                            # list of stone names under keys, or nested groups
                            for sk, sv in node.items():
                                if sk in ("efecto_general", "efecto", "obtencion", "description"):
                                    continue
                                if isinstance(sv, list):
                                    walk(sv, label, cat_key, bucket)
                                elif isinstance(sv, dict):
                                    # group meta without names
                                    if any(k in sv for k in ("nombre", "name")):
                                        nm = sv.get("nombre") or sv.get("name")
                                        if nm:
                                            bucket.append({
                                                "name": nm, "category": label, "category_key": cat_key,
                                                "effect": sv.get("efecto") or "", "obtencion": sv.get("obtencion") or "",
                                            })
                                    else:
                                        walk(sv, f"{label} / {sk}", cat_key, bucket)
                                elif isinstance(sv, str) and sk not in ("efecto_general",):
                                    # sometimes value is name list as string - skip
                                    pass

                    CAT_LABELS.update({
                        "bayas_y_semillas": "Bayas y semillas",
                        "cristales_z": "Cristales Z",
                        "megapiedras": "Megapiedras",
                    })
                    for cat_key, arr in categorias.items():
                        if "exclusiv" in cat_key.lower():
                            continue
                        label = CAT_LABELS.get(cat_key, cat_key.replace("_", " ").title())
                        cat_items = []
                        walk(arr, label, cat_key, cat_items)
                        for entry in cat_items:
                            items.append(entry)
                        if cat_items:
                            cats_out.append({"key": cat_key, "label": label, "items": cat_items})
                except Exception as e:
                    items = [
                        {"name": "Restos", "category": "Competitivos estándar", "effect": "Cura 1/16 PS"},
                        {"name": "Vidasfera", "category": "Competitivos estándar", "effect": "+30% daño, coste PS"},
                        {"name": "Pañuelo Elegido", "category": "Competitivos estándar", "effect": "+50% Spe, choice"},
                        {"name": "Banda Focus", "category": "Competitivos estándar", "effect": "Sobreviene a 1 PS una vez"},
                    ]
                    cats_out = [{"key": "fallback", "label": "Básicos", "items": items}]
                # Enriquecer efecto/obtención desde catálogo unificado TRE + filtrar pseudo-categorías
                try:
                    tre_objs = json.loads((ROOT / "data" / "tre" / "objetos" / "objetos_tre.json").read_text(encoding="utf-8"))
                    by_name = {}
                    for o in tre_objs:
                        nm = (o.get("name") or "").strip()
                        if not nm:
                            continue
                        by_name[nm] = o
                        by_name[nm.lower()] = o
                    _PSEUDO = {
                        "tablas de arceus", "tablas arceus", "gemas elementales", "gemas elementale",
                        "gemas", "tablas", "categoría", "categoria",
                    }
                    for it in items:
                        nm = (it.get("name") or "").strip()
                        if nm.lower() in _PSEUDO:
                            it["_drop"] = True
                            continue
                        src = by_name.get(nm) or by_name.get(nm.lower())
                        if src:
                            if not (it.get("effect") or "").strip():
                                it["effect"] = src.get("efecto") or ""
                            if not (it.get("obtencion") or "").strip():
                                it["obtencion"] = src.get("obtencion") or ""
                            if src.get("icono"):
                                it["icon"] = src.get("icono")
                    items = [it for it in items if not it.get("_drop")]
                    for c in cats_out:
                        c["items"] = [it for it in (c.get("items") or []) if not it.get("_drop")
                                      and (it.get("name") or "").strip().lower() not in _PSEUDO]
                except Exception:
                    pass
                return _json(self, 200, {"items": items, "categories": cats_out})

            if path == "/api/types":
                types = ["Normal","Fire","Water","Electric","Grass","Ice","Fighting","Poison",
                         "Ground","Flying","Psychic","Bug","Rock","Ghost","Dragon","Dark","Steel","Fairy"]
                return _json(self, 200, {"types": types})

            if path == "/api/abilities":
                from core import tre_store as _ts
                from core.base_mecanica import (
                    ability_display_name, describe_ability_effect,
                    is_relevant_ability, filter_abilities_for_mon,
                )
                qs = parse_qs(parsed.query)
                name = (qs.get("name") or [""])[0]
                payload = _ts.dex_payload(name) if name else None
                out = []
                if payload:
                    source = "store_tre"
                    for key, es in zip(payload["ab"], payload["ab_es"]):
                        if not key:
                            continue
                        out.append({
                            "name": key,
                            "name_es": es,
                            "effect": _ts.ability_description(es).get("descripcion") or describe_ability_effect(key),
                            "relevant": bool(is_relevant_ability(key)),
                        })
                else:
                    source = "legacy_dex_json"
                    loader = DataLoader()
                    dex = loader.get_pokemon(name) if name else None
                    abs_raw = (dex or {}).get("ab") or (dex or {}).get("abilities") or []
                    if isinstance(abs_raw, str):
                        abs_raw = [abs_raw]
                    for ab in abs_raw:
                        if not ab:
                            continue
                        out.append({
                            "name": ab,
                            "name_es": ability_display_name(ab),
                            "effect": describe_ability_effect(ab),
                            "relevant": bool(is_relevant_ability(ab)),
                        })
                if not out:
                    out = [{"name": "Ninguna", "name_es": "Ninguna", "effect": "Sin habilidad modelada.", "relevant": False}]
                return _json(self, 200, {"abilities": out, "pokemon": name, "source": source})

            if path == "/api/battles":
                loader = DataLoader()
                qs = parse_qs(parsed.query)
                season = (qs.get("season") or [""])[0]
                q = (qs.get("q") or [""])[0].lower().strip()
                try:
                    season_i = int(season) if season not in ("", "all", "null", None) else None
                except Exception:
                    season_i = None
                out = []
                seasons = [season_i] if season_i else sorted(loader.seasons.keys())
                for s in seasons:
                    for b in loader.get_battles(s) or []:
                        trainer = b.get("trainer") or b.get("location") or b.get("name") or "Entrenador"
                        team = b.get("team") or []
                        if q and q not in str(trainer).lower() and not any(q in str(m.get("name") or "").lower() for m in team):
                            continue
                        out.append({
                            "season": s,
                            "trainer": trainer,
                            "location": b.get("location") or "",
                            "team_size": len(team),
                            "max_level": max([int(m.get("level") or 0) for m in team] or [0]),
                            "team": [
                                dict({"name": m.get("name"), "level": m.get("level"),
                                      "item": m.get("item"), "ability": m.get("ability"),
                                      "nature": m.get("nature"), "moves": m.get("moves") or [],
                                      "evs": m.get("evs") or {}, "ivs": m.get("ivs") or {}},
                                     **boss_names.normalize_mon(m, b.get("id")))
                                for m in team[:6]
                            ],
                        })
                return _json(self, 200, {"battles": out[:200], "total": len(out)})

            if path == "/api/ability_dex":
                from core import tre_store as _ts
                from core.base_mecanica import is_relevant_ability
                qs = parse_qs(parsed.query)
                q = (qs.get("q") or [""])[0].lower().strip()
                users_by = _ts.ability_users()
                items = []
                for a in _ts.abilities_catalog():
                    key = a.get("name_en") or a["name"]
                    nk = _ts.norm(a["name"])
                    raw_users = users_by.get(nk) or next((v for k, v in users_by.items() if len(nk) >= 8 and k.startswith(nk)), [])
                    users = [u for u in raw_users if not is_hidden(u)][:12]
                    items.append({
                        "name": key,
                        "name_es": a["name"],
                        "effect": a.get("description") or "",
                        "relevant": bool(is_relevant_ability(key)),
                        "users": users,
                    })
                if q:
                    items = [x for x in items if q in x["name"].lower() or q in (x["name_es"] or "").lower()]
                items.sort(key=lambda x: (x.get("name_es") or x["name"]).lower())
                return _json(self, 200, {"abilities": items[:300], "total": len(items), "source": "store_tre"})
            if path == "/api/natures":
                # catálogo TRE (25), no la tabla legacy de core/pokemon.py (23)
                from core import set_contract as _sc
                return _json(self, 200, {"natures": _sc.natures_public()})

            if path == "/api/roles":
                from core.spreads import list_spreads
                try:
                    spreads = list_spreads()
                except Exception:
                    spreads = []
                return _json(self, 200, {"spreads": spreads})

            # static
            if path == "/" or path == "":
                self.path = "/index.html"
            return super().do_GET()
        except Exception as e:
            return _json(self, 500, {"error": str(e), "trace": traceback.format_exc()[-800:]})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/porybattle/upload":
            return _handle_porybattle_upload(self)
        data = _read_json(self)
        if path == "/api/porybattle/settings":
            allowed = {"language", "speed", "idleFrames", "animations", "effects", "scanlines", "scale"}
            saved = {key: value for key, value in (data or {}).items() if key in allowed}
            settings = {**_porybattle_settings_load(), **saved}
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            _porybattle_settings_path().write_text(
                json.dumps(settings, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return _json(self, 200, settings)
        if path == "/api/porybattle/rom/start":
            try:
                from plugins.porybattle.rom.porybattle_rom_client import RomBattleClient, RomError

                rom = os.environ.get("TRE_ROM")
                sim = os.environ.get("TRE_SIM")
                driver = os.environ.get("PORYBATTLE_DRIVER")
                if not rom or not Path(rom).is_file():
                    return _json(self, 409, {"error": "la ROM no está configurada"})
                if not sim or not driver:
                    return _json(self, 409, {"error": "el motor ROM no está configurado"})
                _close_rom_battles()
                teams = _porybattle_demo_teams()
                player = (data or {}).get("player")
                if isinstance(player, list) and player:
                    teams["player"] = player
                teams["player"] = _clamp_player_evs(teams["player"])
                enemy = (data or {}).get("enemy")
                if isinstance(enemy, list) and enemy:
                    teams["enemy"] = enemy
                client = RomBattleClient(rom=rom, sim=sim, driver=driver)
                client.start(teams["player"], teams["enemy"], "normal", 0)
                battle_id = f"rom-{len(_ROM_BATTLES) + 1}"
                _ROM_BATTLES[battle_id] = client
                return _json(self, 200, {
                    "battle_id": battle_id,
                    **_rom_battle_payload(client),
                })
            except (OSError, UploadError, ValueError, RomError) as exc:
                return _json(self, 422, {"error": str(exc)})
        if path == "/api/porybattle/rom/action":
            battle_id = (data or {}).get("battle_id")
            client = _ROM_BATTLES.get(battle_id)
            if client is None:
                return _json(self, 404, {"error": "combate ROM no encontrado"})
            action = (data or {}).get("action")
            if not isinstance(action, dict):
                return _json(self, 400, {"error": "acción inválida"})
            try:
                result = client.apply(action)
                payload = _rom_battle_payload(client)
                if payload["state"].get("phase") == "ended":
                    client.close()
                    _ROM_BATTLES.pop(battle_id, None)
                return _json(self, 200, {
                    "battle_id": battle_id,
                    "result": result,
                    **payload,
                })
            except (OSError, ValueError, RomError) as exc:
                return _json(self, 422, {"error": str(exc)})
        if path == "/api/porybattle/rom/input":
            battle_id = (data or {}).get("battle_id")
            client = _ROM_BATTLES.get(battle_id)
            if client is None:
                return _json(self, 404, {"error": "combate ROM no encontrado"})
            try:
                mask = int((data or {}).get("mask") or 0)
                return _json(self, 200, client.set_keys(mask))
            except (OSError, ValueError, RomError) as exc:
                return _json(self, 422, {"error": str(exc)})
        if path == "/api/porybattle/rom/frame":
            battle_id = (data or {}).get("battle_id")
            client = _ROM_BATTLES.get(battle_id)
            if client is None:
                return _json(self, 404, {"error": "combate ROM no encontrado"})
            try:
                frames = int((data or {}).get("frames") or 2)
                return _json(self, 200, client.run_frames(frames))
            except (OSError, ValueError, RomError) as exc:
                return _json(self, 422, {"error": str(exc)})
        if path == "/api/porybattle/rom/log":
            battle_id = (data or {}).get("battle_id")
            client = _ROM_BATTLES.get(battle_id)
            if client is None:
                return _json(self, 404, {"error": "combate ROM no encontrado"})
            try:
                return _json(self, 200, client.log())
            except (OSError, ValueError, RomError) as exc:
                return _json(self, 422, {"error": str(exc)})
        if path == "/api/porybattle/rom/reset":
            _close_rom_battles()
            return _json(self, 200, {"ok": True})
        if _dispatch_plugin_route(self, "POST", path, data):
            return

        try:
            if path == "/api/damage":
                # reuse GET logic by stuffing qs-like body into a fake flow
                self.headers = self.headers  # noqa
                body = data or {}
                from core.type_chart import effectiveness, normalize_type, TYPES
                from core.base_mecanica import approx_damage, defensive_type_modifier, incoming_damage_modifiers

                def _i(k, d=0):
                    try: return int(body.get(k, d) or d)
                    except: return d
                def _f(k, d=1.0):
                    try: return float(body.get(k, d) or d)
                    except: return d
                def _s(k, d=""):
                    return str(body.get(k, d) or d).strip()

                level = max(1, min(125, _i("level", 50)))
                power = max(1, _i("power", 80))
                atk = max(1, _i("atk", 150))
                defense = max(1, _i("defense", 100))
                move_type = normalize_type(_s("move_type", "Normal"))
                cat = _s("category", "Physical")
                atk_types = [normalize_type(t) for t in (body.get("attacker_types") or []) if t]
                def_types = [normalize_type(t) for t in (body.get("defender_types") or []) if t]
                atk_ability = _s("atk_ability", "")
                def_ability = _s("def_ability", "")
                weather = _s("weather", "")
                terrain = _s("terrain", "")
                crit = bool(body.get("crit"))
                burned = bool(body.get("burned")) and cat.lower().startswith("phys")
                screens = bool(body.get("screens"))
                stab = 1.0
                if move_type in atk_types:
                    stab = 2.0 if atk_ability.lower() in ("adaptability", "adaptable") else 1.5
                eff = 1.0
                for dt in (def_types or ["Normal"]):
                    eff *= effectiveness(move_type, dt)
                if def_ability:
                    imm = defensive_type_modifier(def_ability, move_type)
                    if imm == 0.0:
                        eff = 0.0
                    else:
                        try: eff *= float(imm)
                        except Exception: pass
                    try:
                        eff *= float(incoming_damage_modifiers(def_ability, eff, True) or 1.0)
                    except Exception:
                        pass
                item_boost = _f("item_boost", 1.0)
                ability_boost = 1.0
                ab = atk_ability.lower()
                if ab in ("torrent",) and move_type == "Water": ability_boost *= 1.5
                if ab in ("blaze", "mar llamas") and move_type == "Fire": ability_boost *= 1.5
                if ab in ("overgrow", "espesura") and move_type == "Grass": ability_boost *= 1.5
                if ab in ("swarm", "enjambre") and move_type == "Bug": ability_boost *= 1.5
                if ab in ("huge power", "pure power", "potencia", "energía pura", "energia pura"): atk = int(atk * 2)
                if ab in ("technician", "experto") and power <= 60: ability_boost *= 1.5
                if weather.lower() in ("sun", "sol"):
                    if move_type == "Fire": ability_boost *= 1.5
                    if move_type == "Water": ability_boost *= 0.5
                elif weather.lower() in ("rain", "lluvia"):
                    if move_type == "Water": ability_boost *= 1.5
                    if move_type == "Fire": ability_boost *= 0.5
                if terrain.lower() in ("electric", "eléctrico", "electrico") and move_type == "Electric": ability_boost *= 1.3
                if terrain.lower() in ("grassy", "hierba") and move_type == "Grass": ability_boost *= 1.3
                if terrain.lower() in ("psychic", "psíquico", "psiquico") and move_type == "Psychic": ability_boost *= 1.3
                burn_mult = 0.5 if burned else 1.0
                screen_mult = 0.5 if screens else 1.0
                crit_mult = 1.5 if crit else 1.0
                dmg_base = approx_damage(level, atk, defense, power, stab=stab, type_eff=eff,
                                         item_boost=item_boost, ability_boost=ability_boost)
                dmg = int(dmg_base * burn_mult * screen_mult * crit_mult)
                dmg_min = int(dmg * 0.85)
                dmg_max = int(dmg * 1.00)
                foe_hp = max(1, _i("foe_hp", 200))
                rolls = [max(1, int(dmg * (0.85 + i * 0.01))) for i in range(16)]
                formula = f"((((2*{level}/5+2)*{power}*{atk}/{defense})/50)+2) ×STAB{stab} ×Eff{eff} ×Item{item_boost} ×Hab{ability_boost} ×Burn{burn_mult} ×Scr{screen_mult} ×Crit{crit_mult} ×roll"
                return _json(self, 200, {
                    "damage": dmg, "min": dmg_min, "max": dmg_max, "rolls": rolls, "formula": formula,
                    "stab": stab, "effectiveness": eff,
                    "modifiers": {"item": item_boost, "ability": ability_boost, "weather":1.0, "terrain":1.0, "burn": burn_mult, "screens": screen_mult, "crit": crit_mult},
                    "percent": {"min": round(100.0*dmg_min/foe_hp,1), "max": round(100.0*dmg_max/foe_hp,1), "avg": round(100.0*dmg/foe_hp,1)},
                    "ko": {"ohko": dmg_min>=foe_hp, "ohko_max": dmg_max>=foe_hp, "2hko": dmg_min*2>=foe_hp, "2hko_max": dmg_max*2>=foe_hp},
                })

            if path == "/api/analyze":
                config = data.get("config") or data
                if is_hidden((config or {}).get("name") or ""):
                    return _json(self, 404, {"error": "Pokémon no disponible"})
                season = data.get("season")
                if season in (0, "0", "null", ""):
                    season = None
                elif season is not None:
                    season = int(season)
                res = _analisis_mod().simulate_mon(config, season=season)
                try:
                    from core.gerente import run_mon_pipeline
                    pipe = run_mon_pipeline(res)
                    res = dict(res)
                    res["analyst"] = pipe.get("analyst")
                    res["manager"] = "Gerente-Z"
                    if pipe.get("analyst"):
                        res["verdict"] = pipe["analyst"].get("body")
                        res["verdict_action"] = pipe["analyst"].get("action")
                        res["verdict_headline"] = pipe["analyst"].get("headline")
                except Exception as _e:
                    res = dict(res)
                    res["analyst_error"] = "modulo_no_instalado: Analista-Y (plugin analisis)"; res["modulo_faltante"] = "analisis"
                try:
                    save_last_analysis("mon", {
                        "name": config.get("name"),
                        "config": config,
                        "SE%": res.get("SE%"),
                        "OUT%": res.get("OUT%"),
                        "CLEAN%": res.get("CLEAN%"),
                        "THR%": res.get("THR%"),
                        "season": res.get("season"),
                    })
                except Exception:
                    pass
                return _json(self, 200, res)

            if path == "/api/analyze_team":
                members = [m for m in (data.get("members") or []) if not is_hidden((m or {}).get("name") or "")]
                season = data.get("season")
                if season in (0, "0", "null", ""):
                    season = None
                elif season is not None:
                    season = int(season)
                res = _analisis_mod().evaluate_team(members, season=season)
                try:
                    from core.gerente import run_team_pipeline
                    pipe = run_team_pipeline(res, intent=data.get("intent"))
                    res = dict(res)
                    res["analyst"] = pipe.get("analyst")
                    res["ranker"] = pipe.get("ranker")
                    res["manager"] = "Gerente-Z"
                    res["qa"] = pipe.get("qa")
                    if pipe.get("analyst"):
                        res["verdict"] = pipe["analyst"].get("body")
                        res["verdict_action"] = pipe["analyst"].get("action")
                    if pipe.get("ranker") and not res.get("grade"):
                        res["grade"] = pipe["ranker"].get("grade")
                except Exception as _e:
                    res = dict(res)
                    res["analyst_error"] = "modulo_no_instalado: Analista-Y (plugin analisis)"; res["modulo_faltante"] = "analisis"
                try:
                    save_last_analysis("team", {
                        "members": [m.get("name") for m in members],
                        "score": res.get("score"),
                        "grade": res.get("grade"),
                        "v6_winrate": res.get("v6_winrate"),
                        "season": res.get("season"),
                    })
                except Exception:
                    pass
                return _json(self, 200, res)

            
            
            if path == "/api/report/mon.pdf":
                body = data if isinstance(data, dict) else {}
                sim = body.get("result") or body
                analyst = body.get("analyst") or (sim.get("analyst") if isinstance(sim, dict) else None)
                try:
                    from core.pdf_report import mon_pdf_bytes
                    pdf = mon_pdf_bytes(sim, analyst)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", "attachment; filename=porydroid_analisis.pdf")
                    self.send_header("Content-Length", str(len(pdf)))
                    self.end_headers()
                    self.wfile.write(pdf)
                    return
                except Exception as e:
                    return _json(self, 500, {"error": str(e)})

            if path == "/api/report/team.pdf":
                body = data if isinstance(data, dict) else {}
                sim = body.get("result") or body
                try:
                    from core.pdf_report import team_pdf_bytes
                    pdf = team_pdf_bytes(sim, body.get("analyst") or sim.get("analyst"), body.get("ranker") or sim.get("ranker"), entrada=body.get("entrada"))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", "attachment; filename=porydroid_equipo.pdf")
                    self.send_header("Content-Length", str(len(pdf)))
                    self.end_headers()
                    self.wfile.write(pdf)
                    return
                except Exception as e:
                    return _json(self, 500, {"error": str(e)})

            if path == "/api/battle/start":
                from core.plugins.host import get_host as _gh_pb
                _pe = _gh_pb().module("porybattle")
                d = data or {}
                bid = d.get("battle_id") or f"b{len(_BATTLES)+1}"
                try:
                    b = _pe.Battle(bid, d.get("user_set") or (d.get("user_team") or [None])[0],
                                   d.get("enemy_set") or (d.get("enemy_team") or [None])[0],
                                   difficulty=d.get("difficulty", "normal"), seed=d.get("seed", 0),
                                   user_team=d.get("user_team"), enemy_team=d.get("enemy_team"))
                except (ValueError, KeyError) as e:
                    return _json(self, 400, {"error": str(e)})
                _BATTLES[bid] = b
                from core.plugins.host import get_host as _gh
                for ev in b.events:
                    _gh().publish(ev)
                return _json(self, 200, {"battle_id": bid, "events": b.events})

            if path == "/api/battle/step":
                from core.plugins.host import get_host as _gh
                b = _BATTLES.get((data or {}).get("battle_id", ""))
                if not b:
                    return _json(self, 404, {"error": "batalla no existe"})
                try:
                    evs = b.step((data or {}).get("move"))
                except (ValueError, RuntimeError) as e:
                    return _json(self, 400, {"error": str(e)})
                for ev in evs:
                    _gh().publish(ev)
                return _json(self, 200, {"events": evs, "finished": b.finished, "winner": b.winner})

            if path == "/api/battle/autoplay":
                from core.plugins.host import get_host as _gh
                b = _BATTLES.get((data or {}).get("battle_id", ""))
                if not b:
                    return _json(self, 404, {"error": "batalla no existe"})
                evs = b.autoplay((data or {}).get("policy", "best")) if not b.finished else []
                for ev in evs:
                    _gh().publish(ev)
                return _json(self, 200, {"events": evs, "finished": b.finished, "winner": b.winner,
                                         "precision": b.precision_report()})

            if path == "/api/maestro/analyze":
                from core.plugins.host import get_host as _gh_m
                evaluate_sandboxed = _gh_m().module("maestro").evaluate_sandboxed
                d = data or {}
                log = d.get("log")
                if log is None:
                    b = _BATTLES.get(d.get("battle_id", ""))
                    if not b:
                        return _json(self, 404, {"error": "batalla no existe"})
                    log = b.log()
                res = evaluate_sandboxed(log, budget_nodes=int(d.get("budget_nodes", 5000)),
                                         timeout_s=float(d.get("timeout_s", 60)))
                return _json(self, 200 if "error" not in res else 500, res)

            if path == "/api/plugins/event":
                from core.plugins.host import get_host as _gh
                errs = _gh().publish(data or {})
                return _json(self, 200 if not errs else 400, {"ok": not errs, "errors": errs})

            if path == "/api/set/validate":
                from core import set_contract as _sc
                return _json(self, 200, _sc.validate(data or {}))

            if path == "/api/set/to_showdown":
                from core import set_contract as _sc
                return _json(self, 200, _sc.to_showdown(data or {}))

            if path == "/api/set/from_showdown":
                from core import set_contract as _sc
                return _json(self, 200, _sc.from_showdown((data or {}).get("text", "")))

            if path == "/api/showdown/export":
                from core import showdown as _sd
                return _json(self, 200, _sd.export_set(data or {}))

            if path == "/api/showdown/import":
                from core import showdown as _sd
                return _json(self, 200, _sd.import_set((data or {}).get("text", "")))

            if path == "/api/tre/validate":
                # Valida un set contra el movepool TRE real (sin cobertura genérica)
                from core import tre_store as _ts
                name = (data or {}).get("name") or ""
                moves = (data or {}).get("moves") or []
                level = int((data or {}).get("level") or 100)
                if not _ts.species(name):
                    return _json(self, 404, {"error": "especie TRE no encontrada", "name": name})
                res = _ts.validate_moves(name, moves, level=level)
                res["coverage_types"] = sorted(_ts.coverage_types(res["legal"]))
                return _json(self, 200, res)

            if path == "/api/save_build":
                entry = save_build(data.get("config") or {}, label=data.get("label"),
                                   result_summary=data.get("summary"))
                return _json(self, 200, entry)

            if path == "/api/save_team":
                entry = save_team(data.get("members") or [], label=data.get("label"),
                                  result_summary=data.get("summary"))
                return _json(self, 200, entry)

            if path == "/api/delete_build":
                ok = delete_build(data.get("index", data.get("label")))
                return _json(self, 200, {"ok": ok})

            if path == "/api/delete_team":
                ok = delete_team(data.get("index", data.get("label")))
                return _json(self, 200, {"ok": ok})


            if path == "/api/compare_deep":
                # Comparación real: reanaliza ambos builds en la misma temporada
                season = data.get("season")
                if season in ("", "null", "None", "all", "ALL"):
                    season = None
                elif season is not None:
                    try: season = int(season)
                    except Exception: season = None
                ca = data.get("a") or load_build(data.get("index_a", 0)) or {}
                cb = data.get("b") or load_build(data.get("index_b", 1)) or {}
                res_a = _analisis_mod().simulate_mon(ca, season=season) if ca.get("name") else {}
                res_b = _analisis_mod().simulate_mon(cb, season=season) if cb.get("name") else {}
                base = compare_builds(ca, cb, res_a, res_b)
                # roles
                try:
                    from core.spreads import best_role_for_mon
                    da = tre_api.get_pokemon(ca.get("name") or "")
                    db = tre_api.get_pokemon(cb.get("name") or "")
                    role_a = best_role_for_mon(da) if da else {}
                    role_b = best_role_for_mon(db) if db else {}
                except Exception:
                    role_a = role_b = {}
                threats_a = (res_a.get("top_threats") or [])[:8]
                threats_b = (res_b.get("top_threats") or [])[:8]
                base["deep"] = {
                    "season": season if season is not None else "ALL",
                    "metrics": {
                        "SE%": {"a": res_a.get("SE%"), "b": res_b.get("SE%")},
                        "OUT%": {"a": res_a.get("OUT%"), "b": res_b.get("OUT%")},
                        "CLEAN%": {"a": res_a.get("CLEAN%"), "b": res_b.get("CLEAN%")},
                        "THR%": {"a": res_a.get("THR%"), "b": res_b.get("THR%")},
                        "teams_cleared_pct": {"a": res_a.get("teams_cleared_pct"), "b": res_b.get("teams_cleared_pct")},
                    },
                    "out_breakdown": {
                        "a": res_a.get("OUT_breakdown"),
                        "b": res_b.get("OUT_breakdown"),
                    },
                    "roles": {"a": role_a, "b": role_b},
                    "worst_threats": {"a": threats_a, "b": threats_b},
                    "winner": None,
                }
                # simple winner by composite
                def score(r):
                    if not r: return -1
                    return (r.get("SE%") or 0)*0.25 + (r.get("OUT%") or 0)*0.3 + (r.get("CLEAN%") or 0)*0.25 + max(0, 100-(r.get("THR%") or 0))*0.2
                sa, sb = score(res_a), score(res_b)
                base["deep"]["composite"] = {"a": round(sa,1), "b": round(sb,1)}
                base["deep"]["winner"] = "A" if sa > sb else ("B" if sb > sa else "empate")
                return _json(self, 200, base)
            if path == "/api/compare_builds":
                a = data.get("a") or load_build(data.get("index_a", 0))
                b = data.get("b") or load_build(data.get("index_b", 1))
                return _json(self, 200, compare_builds(a or {}, b or {}))

            if path == "/api/compare_teams":
                a = data.get("a") or load_team(data.get("index_a", 0))
                b = data.get("b") or load_team(data.get("index_b", 1))
                return _json(self, 200, compare_teams(a or [], b or []))

            return _json(self, 404, {"error": "ruta desconocida"})
        except Exception as e:
            return _json(self, 500, {"error": str(e), "trace": traceback.format_exc()[-800:]})



def create_server(host="127.0.0.1", port=8765):
    """Crea el HTTPServer. En Android conviene 127.0.0.1."""
    import socket
    last_err = None
    for candidate in [port, port + 1, port + 2, 8787, 8888]:
        try:
            httpd = ThreadingHTTPServer((host, candidate), Handler)
            try:
                httpd.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            except Exception:
                pass
            return httpd, candidate
        except OSError as e:
            last_err = e
    raise OSError(f"No se pudo abrir puerto: {last_err}")


def start_server_in_thread(host="0.0.0.0", port=8765):
    """Arranca el servidor en un hilo daemon. Devuelve (thread, port, url).
    En Android/Pydroid se bindea 0.0.0.0 pero la URL de acceso es 127.0.0.1.
    """
    import threading
    httpd, bound = create_server(host=host, port=port)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{bound}/"
    return t, bound, url, httpd


def main():
    import socket
    host = "0.0.0.0"  # importante en Android/Pydroid: no uses solo 127.0.0.1 al bindear
    port = 8765
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass

    httpd = None
    last_err = None
    for candidate in [port, port + 1, port + 2, 8787, 8888]:
        try:
            httpd = ThreadingHTTPServer((host, candidate), Handler)
            # reutilizar puerto tras reinicios rápidos
            httpd.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            port = candidate
            break
        except OSError as e:
            last_err = e
            httpd = None
    if httpd is None:
        print("No se pudo abrir un puerto. Error:", last_err)
        print("Cierra otra instancia de webapp.py o prueba: python webapp.py 8790")
        sys.exit(1)

    print("=" * 52)
    print("  Porydroid 3  –  GUI local v0.9")
    print("  Deja ESTA ventana abierta (es el servidor).")
    print("  En EL MISMO dispositivo abre el navegador en:")
    print(f"    http://127.0.0.1:{port}/")
    print(f"    http://localhost:{port}/")
    print("  Notas Pydroid / Android:")
    print("  · No uses un link de otra app si el proceso no está corriendo aquí.")
    print("  · Dos navegadores en el mismo móvil SÍ pueden abrir la URL local.")
    print("  · Si no carga: revisa que el proceso no se haya dormido/minimizado.")
    print("  Ctrl+C para detener")
    print("=" * 52)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrado.")


if __name__ == "__main__":
    main()
