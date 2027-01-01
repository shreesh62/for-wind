/* JARVIS tinyasr shim: persistent JSON-lines STT server.
 * Links the pinned dkaraush/tinyasr staticlib (Apache-2.0,
 * commit 82df8aaa) + include/tinyasr.h. Packs stay loaded.
 * Usage: tinyasr-shim --vad silero_vad.onnx --threads N
 *        --pack en=en-ru-uk.tzf --pack hi=hi-mr-ur.tzf
 * stdin, one JSON object per line: {"lang":"hi","wav":"path"}
 * stdout, one per line: {"text":"..."} or {"error":"..."}
 * Audio: 16 kHz mono int16 WAV (what the voice pipeline writes).
 * Marathi shares the hi pack file; lang "mr" routes to it. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "tinyasr.h"

#define MAX_PACKS 8
static struct { char lang[16]; tinyasr_models *m; } packs[MAX_PACKS];
static int npacks = 0;

static void json_escape_print(const char *s) {
  for (; *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c == '"' || c == '\\') printf("\\%c", c);
    else if (c < 0x20) printf("\\u%04x", c);
    else putchar(c);
  }
}
static void reply_error(const char *msg) {
  printf("{\"error\":\""); json_escape_print(msg); printf("\"}\n");
  fflush(stdout);
}
/* Extract "key":"value" from a flat JSON line (no escapes in our
 * own requests except backslash paths on Windows: unescape \\). */
static int json_get(const char *line, const char *key,
                    char *out, size_t cap) {
  char pat[64]; snprintf(pat, sizeof pat, "\"%s\"", key);
  const char *p = strstr(line, pat);
  if (!p) return 0;
  p = strchr(p + strlen(pat), ':');
  if (!p) return 0;
  p++;
  while (*p == ' ' || *p == '\t') p++;
  if (*p != '"') return 0;
  p++;
  size_t n = 0;
  while (*p && *p != '"' && n + 1 < cap) {
    if (*p == '\\' && p[1]) p++;
    out[n++] = *p++;
  }
  out[n] = 0;
  return *p == '"';
}
static float *read_wav16(const char *path, long *out_n) {
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  unsigned char hdr[44];
  if (fread(hdr, 1, 44, f) != 44 || memcmp(hdr, "RIFF", 4) ||
      memcmp(hdr + 8, "WAVE", 4)) { fclose(f); return NULL; }
  /* Walk chunks to data (fmt may carry extra bytes). */
  long data_len = -1;
  if (memcmp(hdr + 36, "data", 4) == 0) {
    data_len = hdr[40] | hdr[41] << 8 | hdr[42] << 16 |
               (long)hdr[43] << 24;
  } else {
    fseek(f, 12, SEEK_SET);
    unsigned char ch[8];
    while (fread(ch, 1, 8, f) == 8) {
      long len = ch[4] | ch[5] << 8 | ch[6] << 16 | (long)ch[7] << 24;
      if (memcmp(ch, "data", 4) == 0) { data_len = len; break; }
      fseek(f, len + (len & 1), SEEK_CUR);
    }
  }
  if (data_len <= 0 || data_len > 35L * 32000) { fclose(f); return NULL; }
  long n = data_len / 2;
  short *pcm = malloc(data_len);
  float *out = malloc(n * sizeof(float));
  if (!pcm || !out || fread(pcm, 2, n, f) != (size_t)n) {
    free(pcm); free(out); fclose(f); return NULL;
  }
  fclose(f);
  for (long i = 0; i < n; i++) out[i] = pcm[i] / 32768.0f;
  free(pcm);
  *out_n = n;
  return out;
}
int main(int argc, char **argv) {
  const char *vad = NULL;
  int threads = 4;
  char err[512];
  for (int i = 1; i + 1 < argc; i += 2) {
    if (!strcmp(argv[i], "--vad")) vad = argv[i + 1];
    else if (!strcmp(argv[i], "--threads")) threads = atoi(argv[i + 1]);
    else if (!strcmp(argv[i], "--pack") && npacks < MAX_PACKS) {
      const char *eq = strchr(argv[i + 1], '=');
      if (!eq) { fprintf(stderr, "bad --pack\n"); return 2; }
      size_t ln = eq - argv[i + 1];
      if (ln >= sizeof packs[0].lang) ln = sizeof packs[0].lang - 1;
      memcpy(packs[npacks].lang, argv[i + 1], ln);
      packs[npacks].lang[ln] = 0;
      /* Model load deferred until vad known: store path in lang slot
       * via a second pass below using argv again. */
      npacks++;
    }
  }
  if (!vad || !npacks) { fprintf(stderr, "usage\n"); return 2; }
  int idx = 0;
  for (int i = 1; i + 1 < argc; i += 2) {
    if (strcmp(argv[i], "--pack")) continue;
    const char *path = strchr(argv[i + 1], '=') + 1;
    err[0] = 0;
    packs[idx].m = tinyasr_load_file(path, vad, err, sizeof err);
    if (!packs[idx].m) {
      fprintf(stderr, "load %s: %s\n", path, err);
      return 1;
    }
    tinyasr_set_threads(packs[idx].m, threads > 0 ? threads : 1);
    idx++;
  }
  char line[8192];
  while (fgets(line, sizeof line, stdin)) {
    char lang[16], wav[4096];
    if (!json_get(line, "lang", lang, sizeof lang) ||
        !json_get(line, "wav", wav, sizeof wav)) {
      reply_error("bad request");
      continue;
    }
    tinyasr_models *m = NULL;
    const char *want = !strcmp(lang, "mr") ? "hi" : lang;
    for (int i = 0; i < npacks; i++)
      if (!strcmp(packs[i].lang, want)) m = packs[i].m;
    if (!m) { reply_error("no pack for language"); continue; }
    long n = 0;
    float *pcm = read_wav16(wav, &n);
    if (!pcm) { reply_error("bad wav"); continue; }
    err[0] = 0;
    tinyasr_session *s =
        tinyasr_session_new(m, lang, NULL, 4, 0, err, sizeof err);
    if (!s) { free(pcm); reply_error(err[0] ? err : "session"); continue; }
    /* Collect commit words from push + finish events. The event
     * JSON is upstream-shaped; extract "text":"..." inside
     * commit objects only, in order. */
    printf("{\"text\":\"");
    int first = 1;
    for (int pass = 0; pass < 2; pass++) {
      const char *r = pass == 0
          ? tinyasr_session_push(s, pcm, n)
          : tinyasr_session_finish(s);
      if (!r) continue;
      const char *p = r;
      while ((p = strstr(p, "\"commit\"")) != NULL) {
        const char *end = strstr(p, "]}");
        const char *q = p;
        while ((q = strstr(q, "\"text\":\"")) != NULL &&
               (!end || q < end)) {
          q += 8;
          if (!first) putchar(' ');
          first = 0;
          while (*q && *q != '"') {
            if (*q == '\\' && q[1]) q++;
            unsigned char c = (unsigned char)*q;
            if (c == '"' || c == '\\') printf("\\%c", c);
            else if (c < 0x20) printf("\\u%04x", c);
            else putchar(c);
            q++;
          }
        }
        p = end ? end + 2 : p + 8;
      }
    }
    printf("\"}\n");
    fflush(stdout);
    tinyasr_session_free(s);
    free(pcm);
  }
  return 0;
}
