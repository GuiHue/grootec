/* lcec_sim - stand-in for the EtherCAT driver, for testing the groot config WITHOUT the machine.
 *
 * It creates the lcec.* pins that lib/*.hal uses and plays a very simple machine behind them:
 * drives follow the position command, home switches close beyond the end of travel, the spindle
 * ramps, the drawbar sensor follows the valve. Everything the test wants to change is a sim.* pin.
 *
 * The module is called lcec_sim on purpose. Never build or install it as "lcec" on the mill,
 * it would replace the real driver. See README.md.
 */
#include "rtapi.h"
#include "rtapi_app.h"
#include "rtapi_string.h"
#include "rtapi_math.h"
#include "hal.h"

MODULE_LICENSE("GPL");

static int comp_id;

/* ---- pins the config sees ---- */
#define DRIVES 5
static const char *drive_name[DRIVES] = {"x-axis", "y1-axis", "y2-axis", "z-axis", "a-axis"};
/* side on which the home switch sits: -1 = negative end, +1 = positive end */
static const int home_side[DRIVES] = {-1, -1, -1, 1, 1};
/* DI1 channel of the home switch of each drive, see lib/io.hal (Y1/Y2 are crossed) */
static const int home_din[DRIVES] = {0, 3, 2, 4, 1};

typedef struct {
  hal_float_t *pos_cmd, *pos_fb, *torque, *rpm, *pos_scale, *extenc_scale;
  hal_u32_t *pprev, *alarm_code, *error_code;
  hal_bit_t *switch_on, *enable, *enable_volt, *fault_reset;
  hal_bit_t *ready, *switched_on, *oper_enabled, *fault, *warning, *online, *oper;
  /* sim side */
  hal_bit_t *sim_fault, *sim_warning;
  hal_u32_t *sim_alarm;
  hal_float_t *sim_torque;
  double last;
} drive_t;

typedef struct {
  hal_bit_t *din[8], *din_not[8], *sim[8];
} din_t;

typedef struct {
  hal_bit_t *link_up, *all_op, *sim_link, *sim_all_op;
  hal_u32_t *responding, *sim_responding;

  hal_float_t *ain_val[4], *ain_scale[4];
  hal_bit_t *dout[16];
  hal_bit_t *hmi_in[64], *hmi_out[56], *hmi_oper;
  hal_float_t *hmi_analog[2];
  hal_s32_t *hmi_enc[2];
  hal_bit_t *sim_hmi_in[64], *sim_hmi_oper;
  hal_float_t *sim_hmi_analog[2];
  hal_s32_t *sim_hmi_enc[2];

  hal_float_t *sp_cmd, *sp_fb, *sp_fb_abs, *sp_current, *sp_temp, *sp_scale;
  hal_u32_t *sp_error, *sp_warn, *sp_up, *sp_down;
  hal_bit_t *sp_enable, *sp_reset, *sp_quick, *sp_halt;
  hal_bit_t *sp_at_speed, *sp_fault, *sp_op_enabled, *sp_warning;

  hal_float_t *sim_ntc_temp, *sim_vfd_temp, *sim_current;
  hal_bit_t *sim_ntc_open, *sim_vfd_fault;
  hal_u32_t *sim_vfd_error, *sim_vfd_warn;

  hal_bit_t *mql_enable, *mql_reset, *mql_ready, *mql_err, *sim_mql_error;
  hal_float_t *mql_velocity, *sim_mql_turns;

  /* laser tool sensor, see laser() */
  hal_bit_t *la_block, *la_on, *la_hood_stuck, *la_crash, *la_dirty;
  hal_float_t *la_gap, *la_beam, *la_z, *la_length, *la_dia, *la_angle, *la_flat, *la_corner, *la_pos[3];
} data_t;

static drive_t *drv;
static din_t *di; /* DI1..DI4 */
static data_t *d;
static const int di_channels[4] = {8, 4, 4, 8};

static double mql_on, mql_turns;
static int mql_error;

static int bit(hal_bit_t **p, hal_pin_dir_t dir, int init, const char *fmt, const char *a, int n) {
  int r = hal_pin_bit_newf(dir, p, comp_id, fmt, a, n);
  if (r == 0) **p = init;
  return r;
}
static int flt(hal_float_t **p, hal_pin_dir_t dir, double init, const char *fmt, const char *a, int n) {
  int r = hal_pin_float_newf(dir, p, comp_id, fmt, a, n);
  if (r == 0) **p = init;
  return r;
}
static int u32(hal_u32_t **p, hal_pin_dir_t dir, unsigned init, const char *fmt, const char *a, int n) {
  int r = hal_pin_u32_newf(dir, p, comp_id, fmt, a, n);
  if (r == 0) **p = init;
  return r;
}

static double sp_speed, tool_angle, hood;
static int hood_error;

/* does the interval a..b (any order) cover at least 0.1 mm of the 0.3 mm wide beam at y? */
static int covers(double a, double b, double y) {
  double lo = fmin(a, b), hi = fmax(a, b);
  return fmin(hi, y + 0.15) - fmax(lo, y - 0.15) >= 0.1;
}

/* Fork light barrier and a turning tool with two edges.
 * The fork lies under the hood of the tool rack, open towards Y-, beam along X (sizes from the 3D model).
 *   sim.laser.beam      Y of the beam      .gap  X of the middle of the gap      .z  nose height at the beam
 *   sim.laser.block     1: a block on the hood arm covers the beam while the hood is not open
 *   sim.laser.hood-stuck   the hood does not move and the rack reports an error
 *   sim.laser.tool-length, .tool-dia                  sim.laser.tool-angle  0 = end mill, else point angle
 *   sim.laser.tool-flat  diameter of the flattened tip   sim.laser.tool-corner  radius of round inserts
 * Returns 1 if the beam is broken. sim.laser.crash latches when tool, nose or portal touch something. */
static int laser(double x, double y, double z, double rpm, double dt) {
  double R = *d->la_dia / 2, tip = z - *d->la_length - *d->la_z; /* tip above the beam */
  double h = -tip, dy, dx, half, a, b, s, c, back, nose;
  int k, moving, open = *d->dout[12], close = *d->dout[13];

  /* hood of the rack, 3.6 s per swing. Both commands = error until both are off */
  if (open && close) hood_error = 1;
  if (!open && !close) hood_error = 0;
  moving = (open || close) && !hood_error && !*d->la_hood_stuck;
  if (moving) hood += (open ? dt : -dt) / 3.6;
  hood = hood < 0 ? 0 : hood > 1 ? 1 : hood;

  back = y - *d->la_beam; /* axis of the spindle behind the beam */
  dy = -back;
  dx = fabs(x - *d->la_gap);
  /* swinging hood against the bracket on the portal, closed or half open hood against the spindle */
  if (hood > 0 && hood < 1 && y > 830) *d->la_crash = 1;
  if (hood < 1 && y + 55 > 1200) *d->la_crash = 1;
  /* nose against hood arm and clamp plate, tools in the other pockets not included */
  nose = z - *d->la_z;
  if (nose < (back > 23.5 ? 60 : back > 13.5 ? 35 : 10) && back > -60 && dx < 150) *d->la_crash = 1;

  tool_angle = fmod(tool_angle + rpm / 60.0 * 2 * M_PI * dt, 2 * M_PI);

  /* fork: arms from 23.4 mm on, front 5.6 before the beam, back wall 48.4 behind it, top 6.6 above it, table 88 below */
  if (tip < 6.6 && dx < 38 + R) {
    if (back + R > 48.4) *d->la_crash = 1;
    a = fmax(0, dy - 5.6);
    if (a < R && dx + sqrt(R * R - a * a) > 23.4) *d->la_crash = 1;
  }
  if (tip < -88) *d->la_crash = 1;

  if (hood < 1 && *d->la_block) return 1;
  if (*d->la_dirty) return 1;
  if (h < 0 || dx > 23.4) return 0;
  if (*d->la_angle > 0) { /* cone, round */
    a = *d->la_flat / 2 + h * tan(*d->la_angle * M_PI / 360.0);
    a = a > R ? R : a;
    return covers(-a, a, dy);
  }
  if (*d->la_dia < 1) return covers(-R, R, dy);
  if (h > 2 + *d->la_corner && covers(-0.6 * R, 0.6 * R, dy)) return 1; /* core */
  a = 0.3 * R; b = R; /* edge from a to b, does not reach the middle */
  if (*d->la_corner > 0 && h < *d->la_corner) {
    c = *d->la_corner;
    half = sqrt(c * c - (c - h) * (c - h));
    a = R - c - half;
    b = R - c + half;
  }
  for (k = 0; k < 2; k++) {
    s = sin(tool_angle + k * M_PI);
    c = 0.05 * R * fabs(cos(tool_angle)); /* thickness of the tooth, must not reach beyond R */
    if (covers(fmax(fmin(a * s, b * s) - c, -b), fmin(fmax(a * s, b * s) + c, b), dy)) return 1;
  }
  return 0;
}

static void read_all(void *arg, long period) {
  int i, c, sto, fault;
  double dt = period * 1e-9, target, step, r;

  *d->link_up = *d->sim_link;
  *d->all_op = *d->sim_all_op;
  *d->responding = *d->sim_responding;

  for (i = 0; i < DRIVES; i++) {
    drive_t *x = &drv[i];
    int f = *x->sim_fault;
    *x->fault = f;
    *x->warning = *x->sim_warning;
    *x->alarm_code = (f || *x->sim_warning) ? *x->sim_alarm : 0;
    *x->error_code = 0;
    *x->online = *x->oper = 1;
    *x->ready = !f;
    *x->switched_on = *x->switch_on && !f;
    *x->oper_enabled = *x->enable && *x->switch_on && !f;
    /* like the real drive: when it is off the axis stays where it is */
    if (*x->oper_enabled) *x->pos_fb = *x->pos_cmd;
    *x->rpm = (*x->pos_fb - x->last) / dt * 60.0 / (*x->pos_scale ? *x->pos_scale : 1.0);
    x->last = *x->pos_fb;
    *x->torque = *x->oper_enabled ? *x->sim_torque : 0;
    /* home switch: closes 5 units beyond the end of travel, the input goes low */
    *di[0].sim[home_din[i]] = !(home_side[i] < 0 ? *x->pos_fb < -5 : *x->pos_fb > 5);
  }

  /* Siemens panel. A lost slave reads as 0 everywhere, like the real driver: all keys look pressed. */
  *d->hmi_oper = *d->sim_hmi_oper;
  for (i = 0; i < 64; i++) *d->hmi_in[i] = *d->sim_hmi_oper && *d->sim_hmi_in[i];
  for (i = 0; i < 2; i++) {
    *d->hmi_analog[i] = *d->sim_hmi_oper ? *d->sim_hmi_analog[i] : 0.0;
    *d->hmi_enc[i] = *d->sim_hmi_oper ? *d->sim_hmi_enc[i] : 0;
  }

  /* drawbar sensor follows the valve */
  *di[1].sim[0] = *d->dout[4];

  /* laser tool sensor: input low = beam broken. The drives count from the switch-on position, so the
     test links joint.*.pos-fb to sim.laser.pos-0 to -2 (X, Y, Z) */
  if (*d->la_on) {
    *di[2].sim[0] = !laser(*d->la_pos[0], *d->la_pos[1], *d->la_pos[2], sp_speed, dt);
    *di[0].sim[6] = hood >= 1;
    *di[0].sim[7] = hood <= 0;
    *di[3].sim[3] = !hood_error && !*d->la_hood_stuck;
  }

  for (i = 0; i < 4; i++)
    for (c = 0; c < di_channels[i]; c++) {
      *di[i].din[c] = *di[i].sim[c];
      *di[i].din_not[c] = !*di[i].sim[c];
    }

  /* field voltage 24.23 V behind the divider ([NTC]VDIV_REFSCALE = 3.15) and the NTC divider
     (10k B3950 against [NTC]VDIV_RES = 3250). Open wire: no current, 0 V. */
  *d->ain_val[0] = 24.23 / 3.15;
  r = 10000.0 * exp(3950.0 * (1.0 / (*d->sim_ntc_temp + 273.15) - 1.0 / 298.15));
  *d->ain_val[1] = *d->sim_ntc_open ? 0.0 : 24.23 * 3250.0 / (3250.0 + r);

  /* spindle: ramps 0..24000 in 8 s. The speed value is the setpoint of the drive: with STO (safety relay
     open) or a fault it drops to 0 at once, although a real spindle would still coast. */
  sto = !*di[1].sim[2];
  fault = sto || *d->sim_vfd_fault;
  target = (*d->sp_enable && !fault) ? *d->sp_cmd : 0.0;
  if (fault) sp_speed = 0.0;
  step = 24000.0 / 8.0 * dt;
  if (sp_speed < target - step) sp_speed += step;
  else if (sp_speed > target + step) sp_speed -= step;
  else sp_speed = target;
  *d->sp_fb = sp_speed;
  *d->sp_fb_abs = fabs(sp_speed);
  *d->sp_op_enabled = *d->sp_enable && !fault;
  *d->sp_at_speed = fabs(sp_speed - *d->sp_cmd) < 1.0;
  *d->sp_fault = fault;
  *d->sp_error = *d->sim_vfd_fault ? *d->sim_vfd_error : (sto ? 76 : 0);
  *d->sp_warn = *d->sim_vfd_warn;
  *d->sp_warning = *d->sim_vfd_warn != 0;
  *d->sp_current = *d->sp_op_enabled ? *d->sim_current : 0;
  *d->sp_temp = *d->sim_vfd_temp;

  /* MQL stepper terminal: ready 0.1 s after enable, an error stays until reset */
  if (*d->mql_reset) mql_error = 0;
  if (*d->sim_mql_error) mql_error = 1;
  mql_on = (*d->mql_enable && !mql_error) ? mql_on + dt : 0.0;
  *d->mql_ready = mql_on > 0.1;
  *d->mql_err = mql_error;
  if (*d->mql_ready) mql_turns += *d->mql_velocity * dt;
  *d->sim_mql_turns = mql_turns;
}

static void write_all(void *arg, long period) {}

int rtapi_app_main(void) {
  int i, c, r = 0;

  comp_id = hal_init("lcec_sim");
  if (comp_id < 0) return comp_id;
  drv = hal_malloc(sizeof(drive_t) * DRIVES);
  di = hal_malloc(sizeof(din_t) * 4);
  d = hal_malloc(sizeof(data_t));
  if (!drv || !di || !d) goto fail;

  r |= bit(&d->link_up, HAL_OUT, 1, "lcec.link-up", "", 0);
  r |= bit(&d->all_op, HAL_OUT, 1, "lcec.all-op", "", 0);
  r |= u32(&d->responding, HAL_OUT, 16, "lcec.slaves-responding", "", 0);
  r |= bit(&d->sim_link, HAL_IN, 1, "sim.link-up", "", 0);
  r |= bit(&d->sim_all_op, HAL_IN, 1, "sim.all-op", "", 0);
  r |= u32(&d->sim_responding, HAL_IN, 16, "sim.slaves-responding", "", 0);

  for (i = 0; i < DRIVES; i++) {
    drive_t *x = &drv[i];
    const char *n = drive_name[i];
    r |= flt(&x->pos_cmd, HAL_IN, 0, "lcec.0.%s.srv-pos-cmd", n, 0);
    r |= flt(&x->pos_fb, HAL_OUT, 0, "lcec.0.%s.enc-pos-abs", n, 0);
    r |= flt(&x->torque, HAL_OUT, 0, "lcec.0.%s.srv-torque-rel", n, 0);
    r |= flt(&x->rpm, HAL_OUT, 0, "lcec.0.%s.srv-vel-fb-rpm", n, 0);
    r |= flt(&x->pos_scale, HAL_IN, 1, "lcec.0.%s.pos-scale", n, 0);
    r |= flt(&x->extenc_scale, HAL_IN, 1, "lcec.0.%s.extenc-scale", n, 0);
    r |= u32(&x->pprev, HAL_IN, 1, "lcec.0.%s.srv-pulses-per-rev", n, 0);
    r |= u32(&x->alarm_code, HAL_OUT, 0, "lcec.0.%s.srv-alarm-code", n, 0);
    r |= u32(&x->error_code, HAL_OUT, 0, "lcec.0.%s.srv-error-code", n, 0);
    r |= bit(&x->switch_on, HAL_IN, 0, "lcec.0.%s.srv-switch-on", n, 0);
    r |= bit(&x->enable, HAL_IN, 0, "lcec.0.%s.srv-enable", n, 0);
    r |= bit(&x->enable_volt, HAL_IN, 0, "lcec.0.%s.srv-enable-volt", n, 0);
    r |= bit(&x->fault_reset, HAL_IN, 0, "lcec.0.%s.srv-fault-reset", n, 0);
    r |= bit(&x->ready, HAL_OUT, 0, "lcec.0.%s.srv-ready", n, 0);
    r |= bit(&x->switched_on, HAL_OUT, 0, "lcec.0.%s.srv-switched-on", n, 0);
    r |= bit(&x->oper_enabled, HAL_OUT, 0, "lcec.0.%s.srv-oper-enabled", n, 0);
    r |= bit(&x->fault, HAL_OUT, 0, "lcec.0.%s.srv-fault", n, 0);
    r |= bit(&x->warning, HAL_OUT, 0, "lcec.0.%s.srv-warning", n, 0);
    r |= bit(&x->online, HAL_OUT, 1, "lcec.0.%s.slave-online", n, 0);
    r |= bit(&x->oper, HAL_OUT, 1, "lcec.0.%s.slave-oper", n, 0);
    r |= bit(&x->sim_fault, HAL_IN, 0, "sim.%s.fault", n, 0);
    r |= bit(&x->sim_warning, HAL_IN, 0, "sim.%s.warning", n, 0);
    r |= u32(&x->sim_alarm, HAL_IN, 0, "sim.%s.alarm-code", n, 0);
    r |= flt(&x->sim_torque, HAL_IN, 0, "sim.%s.torque", n, 0);
  }

  {
    static const char *names[4] = {"DI1", "DI2", "DI3", "DI4"};
    for (i = 0; i < 4; i++)
      for (c = 0; c < di_channels[i]; c++) {
        r |= bit(&di[i].din[c], HAL_OUT, 1, "lcec.0.%s.din-%d", names[i], c);
        r |= bit(&di[i].din_not[c], HAL_OUT, 0, "lcec.0.%s.din-%d-not", names[i], c);
        r |= bit(&di[i].sim[c], HAL_IO, 1, "sim.%s.din-%d", names[i], c);
      }
  }
  *di[1].sim[0] = 0; /* drawbar closed */
  *di[3].sim[0] = 0; /* manual drawbar button released */

  for (i = 0; i < 4; i++) {
    r |= flt(&d->ain_val[i], HAL_OUT, 0, "lcec.0.%s.ain-%d-val", "AI1", i);
    r |= flt(&d->ain_scale[i], HAL_IO, 1, "lcec.0.%s.ain-%d-scale", "AI1", i);
  }
  for (i = 0; i < 16; i++) r |= bit(&d->dout[i], HAL_IN, 0, "lcec.0.%s.dout-%d", "DO1", i);
  r |= bit(&d->hmi_oper, HAL_OUT, 0, "lcec.0.%s.slave-oper", "EasyCAT", 0);
  r |= bit(&d->sim_hmi_oper, HAL_IN, 1, "sim.%s.slave-oper", "EasyCAT", 0);
  for (i = 0; i < 64; i++) {
    r |= bit(&d->hmi_in[i], HAL_OUT, 1, "lcec.0.%s.in-%d", "EasyCAT", i + 1);
    /* pressed = 0. At rest: key switch down (54), both override switches at 100 % (55 to 57, 62) */
    r |= bit(&d->sim_hmi_in[i], HAL_IN, !(i >= 53 && i <= 56) && i != 61, "sim.%s.in-%d", "EasyCAT", i + 1);
  }
  for (i = 0; i < 56; i++) r |= bit(&d->hmi_out[i], HAL_IN, 0, "lcec.0.%s.out-%d", "EasyCAT", i + 1);
  for (i = 0; i < 2; i++) {
    r |= flt(&d->hmi_analog[i], HAL_OUT, 0, "lcec.0.%s.analog%d", "EasyCAT", i + 1);
    r |= hal_pin_s32_newf(HAL_OUT, &d->hmi_enc[i], comp_id, "lcec.0.EasyCAT.enc%d", i + 1);
    r |= flt(&d->sim_hmi_analog[i], HAL_IN, 0.5, "sim.%s.analog%d", "EasyCAT", i + 1);
    r |= hal_pin_s32_newf(HAL_IN, &d->sim_hmi_enc[i], comp_id, "sim.EasyCAT.enc%d", i + 1);
  }

#define S "lcec.0.spindle."
  r |= flt(&d->sp_cmd, HAL_IN, 0, S "vel-rpm-cmd", "", 0);
  r |= flt(&d->sp_fb, HAL_OUT, 0, S "vel-fb-rpm", "", 0);
  r |= flt(&d->sp_fb_abs, HAL_OUT, 0, S "vel-fb-rpm-abs", "", 0);
  r |= flt(&d->sp_current, HAL_OUT, 0, S "act-current", "", 0);
  r |= flt(&d->sp_temp, HAL_OUT, 0, S "drive-temp", "", 0);
  r |= flt(&d->sp_scale, HAL_IN, 1, S "vel-scale", "", 0);
  r |= u32(&d->sp_error, HAL_OUT, 0, S "error-code", "", 0);
  r |= u32(&d->sp_warn, HAL_OUT, 0, S "warn-code", "", 0);
  r |= u32(&d->sp_up, HAL_IN, 0, S "vel-ramp-up", "", 0);
  r |= u32(&d->sp_down, HAL_IN, 0, S "vel-ramp-down", "", 0);
  r |= bit(&d->sp_enable, HAL_IN, 0, S "enable", "", 0);
  r |= bit(&d->sp_reset, HAL_IN, 0, S "fault-reset", "", 0);
  r |= bit(&d->sp_quick, HAL_IN, 0, S "quick-stop", "", 0);
  r |= bit(&d->sp_halt, HAL_IN, 0, S "halt", "", 0);
  r |= bit(&d->sp_at_speed, HAL_OUT, 0, S "stat-at-speed", "", 0);
  r |= bit(&d->sp_fault, HAL_OUT, 0, S "stat-fault", "", 0);
  r |= bit(&d->sp_op_enabled, HAL_OUT, 0, S "stat-op-enabled", "", 0);
  r |= bit(&d->sp_warning, HAL_OUT, 0, S "stat-warning", "", 0);
  r |= flt(&d->sim_ntc_temp, HAL_IN, 25, "sim.spindle.ntc-temp", "", 0);
  r |= bit(&d->sim_ntc_open, HAL_IN, 0, "sim.spindle.ntc-open", "", 0);
  r |= flt(&d->sim_vfd_temp, HAL_IN, 35, "sim.spindle.vfd-temp", "", 0);
  r |= flt(&d->sim_current, HAL_IN, 2.1, "sim.spindle.current", "", 0);
  r |= bit(&d->sim_vfd_fault, HAL_IN, 0, "sim.spindle.fault", "", 0);
  r |= u32(&d->sim_vfd_error, HAL_IN, 0, "sim.spindle.error-code", "", 0);
  r |= u32(&d->sim_vfd_warn, HAL_IN, 0, "sim.spindle.warn-code", "", 0);

#define M "lcec.0.MQL."
  r |= bit(&d->mql_enable, HAL_IN, 0, M "stm-enable", "", 0);
  r |= bit(&d->mql_reset, HAL_IN, 0, M "stm-reset", "", 0);
  r |= flt(&d->mql_velocity, HAL_IN, 0, M "stm-velocity", "", 0);
  r |= bit(&d->mql_ready, HAL_OUT, 0, M "stm-ready", "", 0);
  r |= bit(&d->mql_err, HAL_OUT, 0, M "stm-error", "", 0);
  r |= bit(&d->sim_mql_error, HAL_IN, 0, "sim.mql.error", "", 0);
  r |= flt(&d->sim_mql_turns, HAL_OUT, 0, "sim.mql.turns", "", 0);

#define L "sim.laser."
  r |= bit(&d->la_on, HAL_IN, 0, L "on", "", 0);
  r |= bit(&d->la_hood_stuck, HAL_IN, 0, L "hood-stuck", "", 0);
  r |= bit(&d->la_dirty, HAL_IN, 0, L "dirty", "", 0);
  r |= bit(&d->la_crash, HAL_IO, 0, L "crash", "", 0);
  r |= bit(&d->la_block, HAL_IN, 0, L "block", "", 0);
  r |= flt(&d->la_gap, HAL_IN, 661, L "gap", "", 0);
  r |= flt(&d->la_beam, HAL_IN, 1236.6, L "beam", "", 0);
  r |= flt(&d->la_z, HAL_IN, -187, L "z", "", 0);
  r |= flt(&d->la_length, HAL_IN, 60, L "tool-length", "", 0);
  r |= flt(&d->la_dia, HAL_IN, 10, L "tool-dia", "", 0);
  r |= flt(&d->la_angle, HAL_IN, 0, L "tool-angle", "", 0);
  r |= flt(&d->la_flat, HAL_IN, 0, L "tool-flat", "", 0);
  for (i = 0; i < 3; i++) r |= flt(&d->la_pos[i], HAL_IN, 0, L "%spos-%d", "", i);
  r |= flt(&d->la_corner, HAL_IN, 0, L "tool-corner", "", 0);

  if (r) goto fail;
  if (hal_export_funct("lcec.read-all", read_all, 0, 1, 0, comp_id)) goto fail;
  if (hal_export_funct("lcec.write-all", write_all, 0, 1, 0, comp_id)) goto fail;
  hal_ready(comp_id);
  return 0;

fail:
  hal_exit(comp_id);
  return -1;
}

void rtapi_app_exit(void) { hal_exit(comp_id); }
