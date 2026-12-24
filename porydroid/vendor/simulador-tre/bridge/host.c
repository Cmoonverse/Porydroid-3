/* Host libretro mínimo: núcleo mGBA + Battle Bridge en un único módulo (WASM o nativo).
 * Expone una API plana para el frontend (JavaScript en web/PC/móvil). */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "bridge.h"
#include "../mgba/src/platform/libretro/libretro.h"

#ifdef __EMSCRIPTEN__
#include <emscripten.h>
#define API EMSCRIPTEN_KEEPALIVE
#else
#define API
#endif

#define BOOT_FRAMES 600      /* pantalla de título: estado base neutro */

static tb_mem g_mem;
static uint8_t *g_rom;
static uint32_t g_rom_size;
static uint32_t g_fb[240 * 160];
static int g_render = 1, g_difficulty = TB_NORMAL, g_battle = 0;
static uint32_t g_keys, g_filtered;
static void *g_base;
static size_t g_base_size;
static char g_err[256];

static bool env_cb(unsigned cmd, void *data) {
    switch (cmd & 0xFFFF) {
    case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
    case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
        *(const char **)data = "/tmp";
        return true;
    case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
        return *(enum retro_pixel_format *)data == RETRO_PIXEL_FORMAT_RGB565;
    case RETRO_ENVIRONMENT_GET_CAN_DUPE:
        *(bool *)data = true;
        return true;
    case RETRO_ENVIRONMENT_SET_MEMORY_MAPS & 0xFFFF: {
        const struct retro_memory_map *mm = (const struct retro_memory_map *)data;
        for (unsigned i = 0; i < mm->num_descriptors; i++) {
            const struct retro_memory_descriptor *d = &mm->descriptors[i];
            if (!d->ptr) continue;
            if (d->start == 0x02000000 && d->len >= 0x40000) g_mem.ewram = (uint8_t *)d->ptr + d->offset;
            if (d->start == 0x03000000 && d->len >= 0x8000) g_mem.iwram = (uint8_t *)d->ptr + d->offset;
        }
        return true;
    }
    }
    return false;
}

static void video_cb(const void *data, unsigned w, unsigned h, size_t pitch) {
    if (!g_render || !data || w != 240 || h != 160) return;
    for (unsigned y = 0; y < h; y++) {
        const uint16_t *row = (const uint16_t *)((const uint8_t *)data + y * pitch);
        for (unsigned x = 0; x < w; x++) {
            uint16_t v = row[x];
            uint32_t r = (v >> 11) << 3, g = ((v >> 5) & 63) << 2, b = (v & 31) << 3;
            g_fb[y * 240 + x] = 0xFF000000u | b << 16 | g << 8 | r;   /* RGBA en little endian */
        }
    }
}
static void audio_cb(int16_t l, int16_t r) { (void)l; (void)r; }
static size_t audio_batch_cb(const int16_t *d, size_t n) { (void)d; return n; }
static void poll_cb(void) {
    g_filtered = g_battle ? tb_filter_keys(&g_mem, g_keys, g_difficulty) : g_keys;
}
static int16_t state_cb(unsigned port, unsigned device, unsigned index, unsigned id) {
    (void)index;
    if (port || device != RETRO_DEVICE_JOYPAD) return 0;
    if (id == RETRO_DEVICE_ID_JOYPAD_MASK) return (int16_t)g_filtered;
    return (g_filtered >> id) & 1;
}

/* 1 = ok, 0 = SHA-1 distinto (ROM no compatible), -1 = error del núcleo */
API int host_init(uint8_t *rom, uint32_t size) {
    if (!tb_check_rom(rom, size)) return 0;
    g_rom = rom;
    g_rom_size = size;
    retro_set_environment(env_cb);
    retro_set_video_refresh(video_cb);
    retro_set_audio_sample(audio_cb);
    retro_set_audio_sample_batch(audio_batch_cb);
    retro_set_input_poll(poll_cb);
    retro_set_input_state(state_cb);
    retro_init();
    struct retro_game_info gi = {"/tmp/PkmnTeamRocket.gba", rom, size, NULL};
    if (!retro_load_game(&gi)) return -1;
    g_render = 0;
    retro_run();                       /* el núcleo publica el mapa de memoria en el primer frame */
    if (!g_mem.ewram || !g_mem.iwram) return -2;
    g_mem.rom = rom;
    g_mem.rom_size = size;
    return 1;
}

API void host_run(int frames, int render) {
    for (int i = 0; i < frames; i++) {
        g_render = render && i == frames - 1;
        retro_run();
    }
}
API uint32_t *host_framebuffer(void) { return g_fb; }
API void host_set_keys(uint32_t mask) { g_keys = mask; }

/* Desbloquea Mega en el bolsillo de objetos clave del SaveBlock activo.
 * No modifica el objeto equipado (held item) de ningún Pokémon. */
API void host_unlock_gimmicks(void) {
    if (!g_mem.ewram || !g_mem.iwram) return;
    for (uint32_t off = 0; off < 0x8000; off += 4) {
        uint32_t ptr = g_mem.iwram[off] | g_mem.iwram[off + 1] << 8 |
                       g_mem.iwram[off + 2] << 16 | g_mem.iwram[off + 3] << 24;
        if (ptr < 0x02000000u || ptr >= 0x02040000u) continue;
        uint32_t bag = ptr + 0x560u;
        uint32_t key = bag + 30u * 4u;
        if (key + 4u > 0x02040000u) continue;
        uint32_t *slot = (uint32_t *)(g_mem.ewram + (key - 0x02000000u));
        if ((uint16_t)*slot == 889u || (uint16_t)*slot == 0u) {
            slot[0] = (1u << 16) | 889u;
        }
    }
}

API int host_make_base(void) {
    g_render = 0;
    for (int i = 0; i < BOOT_FRAMES; i++) retro_run();
    g_base_size = retro_serialize_size();
    free(g_base);
    g_base = malloc(g_base_size);
    return g_base && retro_serialize(g_base, g_base_size);
}

/* Reinicia desde el estado base e inicia el combate. 0 = ok; si no, ver host_error(). */
API int host_start(const tb_spec *player, int np, const tb_spec *enemy, int ne, int difficulty, int is_double) {
    if (!g_base || !retro_unserialize(g_base, g_base_size)) { strcpy(g_err, "estado base no disponible"); return -10; }
    g_keys = g_filtered = 0;
    g_difficulty = difficulty;
    int r = tb_start_battle(&g_mem, player, np, enemy, ne, difficulty, is_double, g_err, sizeof g_err);
    g_battle = r == TB_OK;
    if (g_battle) host_unlock_gimmicks();
    return r;
}
API const char *host_error(void) { return g_err; }
API int host_outcome(void) { return g_battle ? tb_outcome(&g_mem) : 0; }
API char *host_summary(void) { return tb_summary_json(&g_mem); }
API char *host_catalog(void) { return tb_catalog_json(g_rom, g_rom_size); }
API int host_validate(const tb_spec *team, int n, int difficulty) {
    return tb_validate_team(g_rom, g_rom_size, team, n, difficulty, g_err, sizeof g_err);
}
API void host_free(void *p) { free(p); }
API void *host_alloc(size_t n) { return malloc(n); }
/* lectura de diagnóstico (tests) */
API uint32_t host_read32(uint32_t addr) {
    uint8_t *b = addr >= 0x03000000u && addr < 0x03008000u ? g_mem.iwram + (addr - 0x03000000u)
               : addr >= 0x02000000u && addr < 0x02040000u ? g_mem.ewram + (addr - 0x02000000u) : NULL;
    return b ? (uint32_t)b[0] | b[1] << 8 | b[2] << 16 | (uint32_t)b[3] << 24 : 0;
}
API int host_spec_size(void) { return (int)sizeof(tb_spec); }
