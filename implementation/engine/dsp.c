#include "dsp.h"

#include <math.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define PI 3.14159265358979323846
#define CEILING 0.70794578438413791
#define SUSTAINED 0.14962356560944343 /* -16.5 dBFS RMS */
#define LOW_SUSTAINED 0.05011872336272722 /* -26 dBFS RMS in the detector */
#define TRIM 0.3981071705534972 /* -8 dB */
#define CONTROL_PERIOD 32u
/* Sustained-level guard after the makeup: never more than stock Linux sends with loud
 * mastered music at 100 % (measured -13 dBFS RMS full band); bass kept 4 dB below that. */
#define GUARD_FULL 0.22387211385683395 /* -13 dBFS RMS */
#define GUARD_LOW 0.12589254117941673 /* -18 dBFS RMS in the ~155 Hz detector */
#define LOOKAHEAD_MS 1.5
#define LOOKAHEAD_MAX 512u
#ifndef LIMITER_RELEASE_MS
#define LIMITER_RELEASE_MS 30.
#endif

enum eq_type { HIGH_PASS, LOW_PASS, PEAK, HIGH_SHELF };
struct biquad { double b0, b1, b2, a1, a2; };
struct state { double z[2][2]; };
struct filter { struct biquad b; struct state s; };
struct curve { int n; double x[6], y[6]; };
#include "profile.h"

struct dsp {
    double rate, volume, tuned_volume, wet[8], gate, trim, makeup;
    bool started;
    unsigned tick;
    double fast_slew, volume_slew;
    struct filter mfx[10], efx[10], peq3[4], mfx_delta[2], host_voicing[4], protect;
    struct filter bass_in[2], bass_out[2], hi, hi_split;
    double bass_envelope, bass_drive, bass_mix;
    double cross[2][2], cross_slew[2], band_power[3];
    double volume_power, level_power, comp_gain, level_gain, low_level_gain;
    double comp_attack, comp_release, level_attack, level_release;
    double peak_gain, rms_gain, power, low_power, load_lp[2], load_slew;
    double peak_release, safety_attack, safety_release, rms_release;
    /* Post-makeup sustained guard and look-ahead peak limiter (see finish()). */
    double guard_lp[2], guard_power, guard_low_power, guard_gain, guard_average, guard_attack, guard_release;
    double la_x[LOOKAHEAD_MAX][2], la_v[LOOKAHEAD_MAX], la_g[LOOKAHEAD_MAX], la_sum, la_gain, la_release;
    uint64_t la_t[LOOKAHEAD_MAX], la_time;
    unsigned la_len, la_head, la_count;
};

static double clamp(double x, double lo, double hi) { return fmin(hi, fmax(lo, x)); }
static double mix(double a, double b, double x) { return a + (b - a) * x; }
static double amp(double db) { return pow(10., db / 20.); }
static double slew(double rate, double ms) { return -expm1(-1000. / (rate * ms)); }
static double clean(double x) { return fabs(x) > 1e-28 ? x : 0.; }
static double input(float v) { return isfinite(v) ? clamp(v, -4., 4.) : 0.; }

static struct biquad design(enum eq_type t, double rate, double f, double q, double g)
{
    const double w = (2 * PI * fmin(f, rate * .465)) / rate;
    const double s = sin(w), c = cos(w), a = s / (2 * q), A = amp(g / 2.);
    double al = 1. + a;
    struct biquad b;
    switch (t) {
    case PEAK:
        al = 1. + a / A;
        b = (struct biquad){1. + a*A, -2*c, 1. - a*A, -2*c, 1. - a/A};
        break;
    case HIGH_SHELF: {
        double p = A + 1., m = A - 1., d = 2 * sqrt(A) * a;
        al = p - m*c + d;
        b = (struct biquad){A*(p+m*c+d), -2*A*(m+p*c), A*(p+m*c-d),
                            2*(m-p*c), p-m*c-d};
        break;
    }
    case LOW_PASS:
        b = (struct biquad){(1.-c)/2, 1.-c, (1.-c)/2, -2*c, 1.-a};
        break;
    default:
        b = (struct biquad){(1.+c)/2, -1.-c, (1.+c)/2, -2*c, 1.-a};
    }
    return (struct biquad){b.b0/al, b.b1/al, b.b2/al, b.a1/al, b.a2/al};
}

static double run_filter(struct filter *f, int c, double x)
{
    double *z = f->s.z[c];
    double y = f->b.b0 * x + z[0];
    z[0] = clean(f->b.b1*x - f->b.a1*y + z[1]);
    z[1] = clean(f->b.b2*x - f->b.a2*y);
    return y;
}

static struct biquad decode(const int32_t x[5], double rate)
{
    const double q = 0x1p-30;
    struct biquad b = {x[4]*q, x[0]*q, x[1]*q, -x[2]*q, -x[3]*q};
    if (b.b0 == 1 && b.b1 == b.a1 && b.b2 == b.a2)
        return (struct biquad){1, 0, 0, 0, 0};
    if (rate == 48000.) return b;
    /* Preserve the prototype via inverse/forward bilinear substitution. */
    double k = (48000.-rate)/(48000.+rate), kk = k*k;
    double a = 1. + b.a1*k + b.a2*kk;
    return (struct biquad){(b.b0+b.b1*k+b.b2*kk)/a,
        (2*k*(b.b0+b.b2)+(1+kk)*b.b1)/a, (b.b0*kk+b.b1*k+b.b2)/a,
        (2*k*(1+b.a2)+(1+kk)*b.a1)/a, (kk+b.a1*k+b.a2)/a};
}

static double value(int index, double volume)
{
    const struct curve *c = &curves[index];
    double x = 1000 * volume;
    for (int i = 1; i < c->n; ++i)
        if (x <= c->x[i])
            return mix(c->y[i-1], c->y[i], (x-c->x[i-1])/(c->x[i]-c->x[i-1]));
    return c->y[c->n-1];
}

static void retune(struct dsp *d)
{
    const double ui = d->tuned_volume = d->volume, f = d->rate;
    /* Preserve endpoints and the observed capture anchor; the full vendor law is unknown. */
    const double v = ui <= REF_UI_CAPTURE ? (ui/REF_UI_CAPTURE)*REF_CURVE_CAPTURE :
        mix(REF_CURVE_CAPTURE, 1., (ui-REF_UI_CAPTURE)/(1.-REF_UI_CAPTURE));
    /* Differences from the compiled snapshot; BAND8 is inactive in the original. */
    d->mfx_delta[0].b = design(PEAK, f, 66, 3, value(1, v) - value(1, REF_CURVE_CAPTURE));
    d->mfx_delta[1].b = design(PEAK, f, 121, .42, value(2, v) - value(2, REF_CURVE_CAPTURE));
    d->peq3[0].b = design(HIGH_SHELF, f, 10932, 1.4142, fmin(4.5, value(7, v)));
    d->low_level_gain = fmin(2.5, .12 * value(0, v));
    d->bass_drive = 1.0 + .045 * (value(4, v) - 40.);
    d->bass_mix = .22 * value(5, v);
    d->bass_out[1].b = design(LOW_PASS, f, value(6, v)*REF_MAXX_BASS_FREQUENCY, .707, 0);
}

struct dsp *dsp_new(double rate)
{
    if (!isfinite(rate) || rate < 32000 || rate > 192000) return NULL;
    struct dsp *d = calloc(1, sizeof(*d));
    if (d) { d->rate = rate; dsp_reset(d); }
    return d;
}

void dsp_free(struct dsp *d) { free(d); }

void dsp_reset(struct dsp *d)
{
    double r = d->rate;
    memset(d, 0, sizeof(*d));
    d->rate = r;
    d->volume = XPS_VOLUME;
    d->fast_slew = slew(r, 18);
    d->volume_slew = slew(r, 55);
    for (int i = 0; i < 10; ++i) {
        d->mfx[i].b = decode(mfx_q30[i], r);
        d->efx[i].b = decode(efx_q30[i], r);
    }
    d->peq3[1].b = design(HIGH_PASS, r, 25, 3, 0);
    d->peq3[2].b = design(PEAK, r, 160, 4, 4.5);
    d->peq3[3].b = design(PEAK, r, 835, .4, -4.1);
    d->host_voicing[0].b = design(PEAK, r, 49, 1.65, -7.5);
    d->host_voicing[1].b = design(PEAK, r, 220, 1.65, -5.0);
    d->host_voicing[2].b = design(PEAK, r, 398, 1.85, -8.0);
    d->host_voicing[3].b = design(PEAK, r, 2970, 3.2, -7.0);
    d->protect.b = design(HIGH_PASS, r, 53, .64, 0);
    d->bass_in[0].b = design(HIGH_PASS, r, 46, .71, 0);
    d->bass_in[1].b = design(LOW_PASS, r, REF_MAXX_BASS_FREQUENCY * 1.45, .71, 0);
    d->bass_out[0].b = design(HIGH_PASS, r, 132, .71, 0);
    d->hi.b = design(HIGH_SHELF, r, fmin(REF_MAXX_HF_FREQUENCY, r*.39), .70, 8.0);
    d->hi_split.b = design(HIGH_PASS, r, REF_VARISLOPE_XOV_BAND3_FREQ, .71, 0);
    d->cross_slew[0] = -expm1(-2*PI*230/r);
    d->cross_slew[1] = -expm1(-2*PI*3100/r);
    d->load_slew = -expm1(-2*PI*155/r);
    d->comp_attack = slew(r, REF_VOLUME_COMPRESSOR_ATTACK);
    d->comp_release = slew(r, REF_VOLUME_COMPRESSOR_RELEASE);
    d->level_attack = slew(r, REF_LEVELER_ATTACK);
    d->level_release = slew(r, REF_LEVELER_RELEASE);
    d->peak_release = slew(r, 65);
    d->safety_attack = slew(r, 35);
    d->safety_release = slew(r, 420);
    d->rms_release = slew(r, 440);
    d->peak_gain = d->rms_gain = d->comp_gain = d->level_gain = 1.;
    d->guard_gain = d->la_gain = 1.;
    d->guard_average = slew(r, 300);
    d->guard_attack = slew(r, 150);
    d->guard_release = slew(r, 1000);
    d->la_release = slew(r, LIMITER_RELEASE_MS);
    d->la_len = (unsigned)fmax(1., fmin(LOOKAHEAD_MAX - 1., round(r * LOOKAHEAD_MS / 1000.)));
    for (unsigned i = 0; i < d->la_len; ++i) d->la_g[i] = 1.;
    d->la_sum = d->la_len;
    retune(d);
}

static double follow(double old, double x, double attack, double release)
{
    return clean(mix(old, x, x > old ? attack : release));
}

static double compress(double power, double threshold, double ratio)
{
    return power > threshold ? pow(power / threshold, -.5 * (1.-1./ratio)) : 1.;
}

static void protect(struct dsp *d, double y[2])
{
    for (int c = 0; c < 2; ++c) {
        y[c] = run_filter(&d->protect, c, y[c]);
        d->load_lp[c] = clean(mix(d->load_lp[c], y[c], d->load_slew));
    }
    double mag = fmax(fabs(y[0]), fabs(y[1]));
    double low = fmax(fabs(d->load_lp[0]), fabs(d->load_lp[1]));
    d->power = follow(d->power, mag*mag, d->safety_attack, d->safety_release);
    d->low_power = follow(d->low_power, low*low, d->safety_attack, d->safety_release);
    double request = fmin(1., fmin(SUSTAINED/sqrt(fmax(1e-30,d->power)),
                                  LOW_SUSTAINED/sqrt(fmax(1e-30,d->low_power))));
    d->rms_gain = follow(d->rms_gain, request, d->rms_release, d->safety_attack);
    request = fmin(1., CEILING / fmax(1e-30, mag * d->rms_gain));
    d->peak_gain = fmin(request, mix(d->peak_gain, 1., d->peak_release));
    for (int c = 0; c < 2; ++c)
        y[c] = clamp(y[c]*d->rms_gain*d->peak_gain, -CEILING, CEILING);
}

/* After the makeup: a stereo-linked look-ahead limiter at CEILING, then a slow sustained-level
 * guard (full band and bass) on the limited signal. The limiter gain is the sliding minimum of the required gain
 * over the look-ahead window, released, then box-averaged over the window, so it is never above
 * what the delayed sample needs; the final clamp only catches rounding. Adds LOOKAHEAD_MS. */
static void finish(struct dsp *d, double y[2])
{
    const unsigned n = d->la_len, w = n + 1u, M = LOOKAHEAD_MAX;
    const uint64_t t = d->la_time++;
    double need = fmin(1., CEILING / fmax(1e-30, fmax(fabs(y[0]), fabs(y[1]))));
    while (d->la_count && d->la_v[(d->la_head + d->la_count - 1u) % M] >= need) --d->la_count;
    unsigned back = (d->la_head + d->la_count++) % M;
    d->la_v[back] = need;
    d->la_t[back] = t;
    while (d->la_t[d->la_head] + w <= t) { d->la_head = (d->la_head + 1u) % M; --d->la_count; }
    d->la_gain = fmin(d->la_v[d->la_head], mix(d->la_gain, 1., d->la_release));
    unsigned slot = (unsigned)(t % n);
    d->la_sum += d->la_gain - d->la_g[slot];
    d->la_g[slot] = d->la_gain;
    if (slot == n - 1u) { d->la_sum = 0.; for (unsigned i = 0; i < n; ++i) d->la_sum += d->la_g[i]; }
    double gain = fmin(1., d->la_sum / n);
    unsigned now = (unsigned)(t % M), then = (unsigned)((t + M - n) % M);
    double x0 = d->la_x[then][0], x1 = d->la_x[then][1];
    d->la_x[now][0] = y[0];
    d->la_x[now][1] = y[1];
    y[0] = clamp(x0*gain, -CEILING, CEILING);
    y[1] = clamp(x1*gain, -CEILING, CEILING);
    for (int c = 0; c < 2; ++c)
        d->guard_lp[c] = clean(mix(d->guard_lp[c], y[c], d->load_slew));
    double mag = fmax(fabs(y[0]), fabs(y[1]));
    double low = fmax(fabs(d->guard_lp[0]), fabs(d->guard_lp[1]));
    /* Symmetric averaging: a true ~300 ms RMS, not a peak-biased envelope. */
    d->guard_power = clean(mix(d->guard_power, mag*mag, d->guard_average));
    d->guard_low_power = clean(mix(d->guard_low_power, low*low, d->guard_average));
    double request = fmin(1., fmin(GUARD_FULL/sqrt(fmax(1e-30, d->guard_power)),
                                  GUARD_LOW/sqrt(fmax(1e-30, d->guard_low_power))));
    d->guard_gain = follow(d->guard_gain, request, d->guard_release, d->guard_attack);
    y[0] *= d->guard_gain; /* gain <= 1: the ceiling still holds */
    y[1] *= d->guard_gain;
}

void dsp_run(struct dsp *d, uint32_t length, const float *left, const float *right,
             float *out_left, float *out_right, float volume, float stages, float gate, float makeup_db)
{
    /* Level makeup after speaker protection (the listening-test placement), then finish(). */
    const double makeup_target = amp(isfinite(makeup_db) ? clamp(makeup_db, 0., XPS_MAKEUP_MAX_DB) : 0.);
    const double v = isfinite(volume) ? clamp(volume, 0., 1.) : XPS_VOLUME;
    /* A fractional mask has no stable interpretation (e.g. host automation). */
    const unsigned mask = isfinite(stages) && stages >= 0 && stages <= XPS_STAGES && stages == truncf(stages)
        ? (unsigned)stages : 0;
    const bool open = isfinite(gate) && gate >= .5;
    const double trim_target = mask ? TRIM : 1.;
    double wants[8];
    for (unsigned j = 0; j < 8; ++j) wants[j] = (mask >> j) & 1u;
    if (!d->started) {
        d->started = true;
        d->volume = v;
        d->trim = trim_target;
        d->makeup = makeup_target;
        d->gate = open ? 1. : 0.;
        memcpy(d->wet, wants, sizeof(wants));
        retune(d);
    }
    if (!open) d->gate = 0.;
    const double comp_t = amp(2*REF_VOLUME_COMPRESSOR_THRESHOLD);
    const double level_t = amp(2*REF_LEVELER_THRESHOLD);
    for (uint32_t i = 0; i < length; ++i) {
        double source[2] = {left ? input(left[i]) : 0., right ? input(right[i]) : 0.}, y[2], band[3][2];
        d->volume = mix(d->volume, v, d->volume_slew);
        d->trim = mix(d->trim, trim_target, d->fast_slew);
        d->makeup = mix(d->makeup, makeup_target, d->fast_slew);
        if (open) d->gate = mix(d->gate, 1., d->fast_slew);
        for (int j = 0; j < 8; ++j) d->wet[j] = mix(d->wet[j], wants[j], d->fast_slew);
        if (++d->tick == CONTROL_PERIOD) {
            if (fabs(d->tuned_volume - d->volume) > .00001) retune(d);
            d->tick = 0;
        }
        double mag = fmax(fabs(source[0]), fabs(source[1]));
        /* Retain the proven EQ, keep 9 dB of unknown IVolume makeup out of the default profile. */
        for (int c = 0; c < 2; ++c) {
            double x = source[c], q = x;
            for (int j = 0; j < 10; ++j) q = run_filter(&d->mfx[j], c, q);
            x = mix(x, q, d->wet[0]);
            q = run_filter(&d->mfx_delta[1], c, run_filter(&d->mfx_delta[0], c, x));
            x = mix(x, q, d->wet[0]*d->wet[2]);
            q = x;
            for (int j = 0; j < 4; ++j) q = run_filter(&d->peq3[j], c, q);
            x = mix(x, q, d->wet[2]);
            /* IIR residual bands sum to the original sample at unity gain. */
            double lo = d->cross[0][c] = clean(mix(d->cross[0][c], x, d->cross_slew[0]));
            double lp = d->cross[1][c] = clean(mix(d->cross[1][c], x, d->cross_slew[1]));
            band[0][c] = lo;
            band[1][c] = lp-lo;
            band[2][c] = x-lp;
            y[c] = x;
        }
        static const double band_threshold[3] = {.001995262315, .01584893192, .007943282347};
        static const double band_ratio[3] = {2.1, 1.65, 1.7};
        for (int b = 0; b < 3; ++b) {
            double m = fmax(fabs(band[b][0]), fabs(band[b][1]));
            d->band_power[b] = follow(d->band_power[b], m*m, d->safety_attack, d->safety_release);
            double delta = d->wet[4]*(compress(d->band_power[b], band_threshold[b], band_ratio[b])-1.);
            for (int c = 0; c < 2; ++c) y[c] += band[b][c]*delta;
        }
        d->volume_power = follow(d->volume_power, mag*mag, d->comp_attack, d->comp_release);
        d->level_power = follow(d->level_power, mag*mag, d->level_attack, d->level_release);
        d->comp_gain = mix(d->comp_gain, compress(d->volume_power, comp_t, REF_VOLUME_COMPRESSOR_RATIO), d->fast_slew);
        d->level_gain = mix(d->level_gain, compress(d->level_power, level_t, 1.42), d->fast_slew);
        /* A bounded low-level lift, not a reconstruction of proprietary Maximum Volume. */
        double lift = amp(d->low_level_gain * (1. - clamp((sqrt(d->volume_power)-.005)/.1, 0, 1))) - 1.;
        double dyn = mix(1., d->comp_gain*d->level_gain, d->wet[3]) * (1. + d->wet[3]*d->wet[2]*lift);
        d->bass_envelope = follow(d->bass_envelope, mag, d->safety_attack, d->safety_release);
        for (int c = 0; c < 2; ++c) {
            double low = run_filter(&d->bass_in[1], c, run_filter(&d->bass_in[0], c, source[c]));
            double norm = fmax(.004, d->bass_envelope);
            double t = clamp(low * d->bass_drive / norm, -1., 1.);
            /* Bounded odd/even harmonics; the output bandpass attenuates fundamental/DC. */
            double h = (t*t*t - .75*t + .105*t*t) * fmin(.10, norm);
            h = run_filter(&d->bass_out[1], c, run_filter(&d->bass_out[0], c, h));
            double x = y[c]*dyn + d->wet[5]*h*d->bass_mix;
            double high = run_filter(&d->hi_split, c, x);
            double voiced = run_filter(&d->hi, c, x) + high*.12 + .04 * high * clamp(fabs(high)*10., 0, 1);
            /* Residual cuts are fit to Windows loopback, not decoded Windows stages. */
            for (int j = 0; j < 4; ++j) voiced = run_filter(&d->host_voicing[j], c, voiced);
            y[c] = mix(x, voiced, d->wet[6]);
        }
        double mid = (y[0]+y[1])*.5, side = (y[0]-y[1])*.5;
        double mid_gain = mix(1., REF_CENTER_GAIN_CENTER/REF_CENTER_GAIN_LEFTRIGHT, d->wet[7]);
        side *= 1. + .15*d->wet[7];
        y[0] = mid*mid_gain + side;
        y[1] = mid*mid_gain - side;
        for (int c = 0; c < 2; ++c) {
            double eq = y[c];
            for (int j = 0; j < 10; ++j) eq = run_filter(&d->efx[j], c, eq);
            y[c] = mix(y[c], eq, d->wet[1])*d->trim;
        }
        protect(d, y);
        y[0] *= d->makeup;
        y[1] *= d->makeup;
        finish(d, y);
        if (out_left) out_left[i] = (float)(y[0]*d->gate);
        if (out_right) out_right[i] = (float)(y[1]*d->gate);
    }
}
