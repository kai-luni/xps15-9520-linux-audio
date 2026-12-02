#ifndef NOVA_XPS9520_DSP_H
#define NOVA_XPS9520_DSP_H
#include <stdint.h>

#define XPS_URI "urn:nova:xps9520:dsp"
#define XPS_STAGES 255u
#define XPS_VOLUME .44f
#define XPS_CAPTURE_GATE 1.f
#define XPS_MAKEUP_MAX_DB 20.f

enum xps_port { IN_L, IN_R, OUT_L, OUT_R, VOLUME, STAGES, GATE, HOST_L, HOST_R, MAKEUP, XPS_PORTS };

struct dsp;
struct dsp *dsp_new(double rate);
void dsp_free(struct dsp *d);
void dsp_reset(struct dsp *d);
void dsp_run(struct dsp *d, uint32_t length, const float *left, const float *right,
             float *out_left, float *out_right, float volume, float stages, float gate, float makeup_db);
#endif
