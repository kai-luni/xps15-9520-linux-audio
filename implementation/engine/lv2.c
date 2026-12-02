#include "dsp.h"
#include <lv2/core/lv2.h>
#include <math.h>
#include <stdbool.h>
#include <stdlib.h>

struct plugin {
    struct dsp *dsp;
    float *port[XPS_PORTS];
    float gain[2], slew;
    bool gain_ready;
};

static LV2_Handle instantiate(const LV2_Descriptor *descriptor, double rate,
                              const char *path, const LV2_Feature *const *features)
{
    (void)descriptor;
    (void)path;
    (void)features;
    struct plugin *p = calloc(1, sizeof(*p));
    if (!p) return NULL;
    p->dsp = dsp_new(rate);
    if (!p->dsp) { free(p); return NULL; }
    p->slew = (float)-expm1(-1. / (.008 * rate));
    return p;
}

static void connect_port(LV2_Handle handle, uint32_t port, void *data)
{
    struct plugin *p = handle;
    if (port < XPS_PORTS) p->port[port] = data;
}

static void activate(LV2_Handle handle)
{
    struct plugin *p = handle;
    dsp_reset(p->dsp);
    p->gain_ready = false;
}

static float bounded_gain(float value)
{
    return isfinite(value) && value > 0.f ? fminf(value, 1.f) : 0.f;
}

static void run(LV2_Handle handle, uint32_t n)
{
    struct plugin *p = handle;
    float **v = p->port;
    const float left = v[HOST_L] ? *v[HOST_L] : -1.f;
    const float right = v[HOST_R] ? *v[HOST_R] : -1.f;
    const bool host = left != -1.f || right != -1.f;
    const float target[2] = {bounded_gain(left), bounded_gain(right)};
    dsp_run(p->dsp, n, v[IN_L], v[IN_R], v[OUT_L], v[OUT_R],
            host ? cbrtf(fmaxf(target[0], target[1])) : (v[VOLUME] ? *v[VOLUME] : XPS_VOLUME),
            v[STAGES] ? *v[STAGES] : XPS_STAGES,
            v[GATE] ? *v[GATE] : XPS_CAPTURE_GATE,
            v[MAKEUP] ? *v[MAKEUP] : 0.f);
    if (!host) {
        p->gain_ready = false;
        return;
    }
    /* The DSP's volume tunes its curves. Apply linear gain once, after protection. */
    for (unsigned c = 0; c < 2; ++c) {
        if (!p->gain_ready || target[c] == 0.f)
            p->gain[c] = target[c];
        float *out = v[OUT_L + c];
        for (uint32_t i = 0; i < n; ++i) {
            p->gain[c] += (target[c] - p->gain[c]) * p->slew;
            if (out) out[i] *= p->gain[c];
        }
    }
    p->gain_ready = true;
}

static void cleanup(LV2_Handle handle)
{
    struct plugin *p = handle;
    dsp_free(p->dsp);
    free(p);
}

LV2_SYMBOL_EXPORT const LV2_Descriptor *lv2_descriptor(uint32_t n)
{
    static const LV2_Descriptor d = {XPS_URI, instantiate, connect_port, activate, run, NULL, cleanup, NULL};
    return n == 0 ? &d : NULL;
}
