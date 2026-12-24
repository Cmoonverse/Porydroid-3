#!/bin/sh
# Compila núcleo mGBA (libretro) + Battle Bridge + host a WebAssembly -> app/tre_core.{js,wasm}
# Requisitos: emscripten (probado con 3.1.6), cmake, git.
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
[ -d "$ROOT/mgba" ] || git clone --depth 1 https://github.com/libretro/mgba.git "$ROOT/mgba"
B=/tmp/tre-mgba-wasm; O=/tmp/tre-core-obj; rm -rf "$O"; mkdir -p "$O"
emcmake cmake -S "$ROOT/mgba" -B "$B" -DCMAKE_BUILD_TYPE=Release -DBUILD_LIBRETRO=ON -DLIBRETRO_STATIC=ON \
  -DBUILD_QT=OFF -DBUILD_SDL=OFF -DBUILD_SHARED=OFF -DBUILD_STATIC=OFF -DM_CORE_GB=ON -DENABLE_DEBUGGERS=OFF \
  -DENABLE_GDB_STUB=OFF -DENABLE_SCRIPTING=OFF -DUSE_FFMPEG=OFF -DUSE_ZLIB=OFF -DUSE_MINIZIP=OFF -DUSE_PNG=OFF \
  -DUSE_LIBZIP=OFF -DUSE_SQLITE3=OFF -DUSE_ELF=OFF -DUSE_LUA=OFF -DUSE_JSON_C=OFF -DUSE_FREETYPE=OFF -DUSE_LZMA=OFF \
  -DUSE_DISCORD_RPC=OFF -DUSE_EDITLINE=OFF -DUSE_EPOXY=OFF -DBUILD_GL=OFF -DBUILD_GLES2=OFF -DBUILD_GLES3=OFF \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON >/dev/null
python3 - "$B" "$ROOT" > "$O/srcs.txt" <<'PY'
import json, sys
b, root = sys.argv[1], sys.argv[2]
fs = {c["file"] for c in json.load(open(b + "/compile_commands.json")) if "mgba_libretro.dir" in c["command"]}
fs |= {root + "/mgba/src/util/vfs/vfs-file.c", root + "/mgba/src/util/vfs/vfs-dirent.c"}
print("\n".join(sorted(fs)))
PY
DEFS="-DCOLOR_16_BIT -DCOLOR_5_6_5 -DDISABLE_THREADING -DENABLE_DIRECTORIES -DENABLE_VFS -DENABLE_VFS_FD -DENABLE_VFS_FILE \
 -DHAVE_STRDUP -DHAVE_STRNDUP -DHAVE_LOCALTIME_R -DHAVE_STRTOF_L -DHAVE_LOCALE -DHAVE_NEWLOCALE -DHAVE_USELOCALE \
 -DHAVE_FREELOCALE -DMGBA_STANDALONE -DMINIMAL_CORE=2 -DM_CORE_GBA -DM_CORE_GB -DM_PI=3.14159265358979323846 \
 -DPATH_MAX=4096 -D_GNU_SOURCE -D__LIBRETRO__"
INC="-I$B/include -I$ROOT/mgba/src -I$ROOT/mgba/include"
export DEFS INC O
xargs -P8 -I{} sh -c 'emcc -O3 -std=gnu11 -fwrapv -w $DEFS $INC -c "{}" -o "$O/$(echo "{}" | md5sum | cut -c1-12).o"' < "$O/srcs.txt"
emar rcs "$O/libmgba_core.a" "$O"/*.o
emcc -O3 -std=gnu11 -Wall -Wextra -Werror "$ROOT/bridge/host.c" "$ROOT/bridge/bridge.c" "$O/libmgba_core.a" -o "$ROOT/app/tre_core.js" \
 -sMODULARIZE=1 -sEXPORT_NAME=TRECore -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=67108864 -sENVIRONMENT=web,node -sFILESYSTEM=1 \
 -sEXPORTED_FUNCTIONS=_host_init,_host_run,_host_framebuffer,_host_set_keys,_host_unlock_gimmicks,_host_make_base,_host_start,_host_error,_host_outcome,_host_summary,_host_catalog,_host_validate,_host_free,_host_alloc,_host_spec_size,_host_read32,_malloc,_free \
 -sEXPORTED_RUNTIME_METHODS=UTF8ToString,stringToUTF8,HEAPU8
echo "OK -> app/tre_core.js + app/tre_core.wasm"
