#include "dsp.h"
#include <errno.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Static_assert(sizeof(float) == 4 && FLT_MANT_DIG == 24 && FLT_MAX_EXP == 128,
               "The renderer needs IEEE 754 binary32 floats");

static float load32(const unsigned char *p)
{
    uint32_t bits = p[0] | ((uint32_t)p[1]<<8) | ((uint32_t)p[2]<<16) | ((uint32_t)p[3]<<24);
    float f;
    memcpy(&f, &bits, sizeof(f));
    return f;
}

static void store32(unsigned char *p, float f)
{
    uint32_t bits;
    memcpy(&bits, &f, sizeof(f));
    for (unsigned j = 0; j < 4; ++j) p[j] = (unsigned char)(bits >> (j*8));
}

static int number(const char *arg, double *value)
{
    char *end;
    errno = 0;
    *value = strtod(arg, &end);
    return *arg && !*end && !errno && isfinite(*value);
}

int main(int argc, char **argv)
{
    double rate, vol, stages, makeup = 0;
    if (argc < 4 || argc > 5 || !number(argv[1], &rate) || !number(argv[2], &vol) || !number(argv[3], &stages)
        || (argc == 5 && (!number(argv[4], &makeup) || makeup < 0 || makeup > XPS_MAKEUP_MAX_DB))
        || rate < 32000 || rate > 192000 || rate != floor(rate) || vol < 0 || vol > 1
        || stages < 0 || stages > XPS_STAGES || stages != floor(stages)) {
        fputs("Usage: render RATE VOLUME_0_1 STAGE_MASK [MAKEUP_DB_0_20] <in.f32le >out.f32le (stereo)\n", stderr);
        return 2;
    }
    struct dsp *d = dsp_new(rate);
    if (!d) { fputs("DSP allocation failed\n", stderr); return 1; }
    enum { BLOCK = 512 };
    unsigned char raw[BLOCK*8];
    float left[BLOCK], right[BLOCK];
    int result = 0;
    size_t n;
    while ((n = fread(raw, 1, sizeof(raw), stdin)) != 0) {
        if (n % 8) { fputs("Incomplete stereo binary32 frame\n", stderr); result = 1; break; }
        for (size_t i = 0; i < n/8; ++i) {
            left[i] = load32(raw + i*8);
            right[i] = load32(raw + i*8 + 4);
        }
        dsp_run(d, (uint32_t)(n/8), left, right, left, right, (float)vol, (float)stages, XPS_CAPTURE_GATE, (float)makeup);
        for (size_t i = 0; i < n/8; ++i) {
            store32(raw+i*8, left[i]);
            store32(raw+i*8+4, right[i]);
        }
        if (fwrite(raw, 1, n, stdout) != n) { perror("write"); result = 1; break; }
    }
    if (ferror(stdin)) { perror("read"); result = 1; }
    if (fflush(stdout) != 0) { perror("flush"); result = 1; }
    dsp_free(d);
    return result;
}
