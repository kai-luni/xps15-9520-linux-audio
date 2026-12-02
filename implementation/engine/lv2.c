#include "dsp.h"
#include <lv2/core/lv2.h>
#include <stdlib.h>

struct plugin {
    struct dsp *dsp;
    float *port[XPS_PORTS];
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
}

static void run(LV2_Handle handle, uint32_t n)
{
    struct plugin *p = handle;
    float **v = p->port;
    dsp_run(p->dsp, n, v[IN_L], v[IN_R], v[OUT_L], v[OUT_R],
            v[VOLUME] ? *v[VOLUME] : XPS_VOLUME,
            v[STAGES] ? *v[STAGES] : XPS_STAGES,
            v[GATE] ? *v[GATE] : XPS_CAPTURE_GATE);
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
