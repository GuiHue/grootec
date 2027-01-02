// Hood of the tool rack: state machine, ramp and step generator. No ESP32 code, so test/test_hood.cpp runs the same file.
#pragma once
#include <cstdint>
#include <cstdlib>

struct HoodConfig {
    // 1600 steps per motor turn (1/8 steps), 7:1, 174.6 degrees between the switches
    int travel = 5432;
    int v_max = 2400;        // steps/s
    int v_seek = 600;        // position unknown, e.g. after power-on in the middle
    int v_creep = 300;       // last part before the end switch
    int accel = 4000;        // steps/s^2
    int creep_steps = 250;
    int overrun = 600;       // steps past the expected end without the switch: error
    int release = 400;       // the start switch must be off after this many steps
    int cmd_ms = 20, switch_ms = 5, both_switches_ms = 50, jumper_ms = 50, reset_ms = 200, settle_ms = 300;
    int retries = 3;         // hood drifted off its end switch after the motor was switched off
};

enum HoodError : uint8_t {  // number of blinks of the LED
    HOOD_OK = 0,
    HOOD_ERR_COMMANDS = 1,      // open and close at the same time
    HOOD_ERR_SWITCHES = 2,      // both end switches on
    HOOD_ERR_NOT_RELEASED = 3,  // start switch stays on: wrong direction, blocked, or switch stuck
    HOOD_ERR_NOT_REACHED = 4,   // end switch did not come: blocked, steps lost, or cable broken
    HOOD_ERR_DRIVER = 5,        // motor driver reports a fault or does not answer
    HOOD_ERR_DRIFT = 6,         // hood does not stay at its end switch
    HOOD_ERR_JUMPER = 7,        // jumper J4 is missing or does not match the switches the firmware is built for
};

struct HoodInputs { bool cmd_open, cmd_close, sw_open, sw_closed, driver_ok, jumper_ok = true; };
struct HoodOutputs { bool open, closed, ok, motor_on; };

// Rev C: the two plug-in jumpers of the board give the kind of the inductive sensors. A PNP sensor that is on puts 24 V on
// its wire, an NPN sensor pulls it to 0 V; a normally closed sensor is on when nothing is in front of it. "Actuated" is
// therefore wire HIGH for PNP normally open and NPN normally closed, and wire LOW for the other two.
inline bool sensor_inverted(bool npn, bool normally_closed) { return npn != normally_closed; }

// Pin levels to inputs. Rev C: HIGH = 24 V on the wire; with inverted end switches an end switch is on when its wire
// is LOW. On the 9 place board the end switches are always PNP and their kind is fixed in main.cpp, never read from a jumper: with the
// wrong kind "open" and "closed" change places without any error. Rev A and B: every input is inverted on the board.
inline HoodInputs read_inputs(bool pin_open, bool pin_close, bool pin_sw_open, bool pin_sw_closed, bool switches_inverted, bool rev_c,
                              bool driver_ok, bool jumper_ok = true) {
    if (!rev_c) return {!pin_open, !pin_close, !pin_sw_open, !pin_sw_closed, driver_ok, jumper_ok};
    return {pin_open, pin_close, pin_sw_open != switches_inverted, pin_sw_closed != switches_inverted, driver_ok, jumper_ok};
}

// Runs in the timer interrupt. Position counts up towards "open".
struct StepGen {
    static constexpr int RATE = 20000;  // calls per second
    volatile int32_t velocity = 0;      // steps/s, signed
    volatile int32_t position = 0;
    int32_t phase = 0;
    bool step = false, dir = false;

    void tick() {
        step = false;  // a pulse lasts one tick; velocity must stay below RATE / 2
        const int32_t v = velocity;
        if (v == 0) { phase = 0; return; }
        const bool d = v > 0;
        if (d != dir) { dir = d; phase = 0; return; }  // direction settles before the next pulse
        phase += d ? v : -v;
        if (phase < RATE) return;
        phase -= RATE;
        step = true;
        position = position + (d ? 1 : -1);
    }
};

class Hood {
public:
    explicit Hood(StepGen &g, HoodConfig c = {}) : gen(g), cfg(c) {}

    HoodError error = HOOD_OK;
    bool known = false;  // position counter is valid
    bool moving() const { return v != 0 || dir != 0; }

    // Call every millisecond.
    HoodOutputs update(const HoodInputs &raw) {
        const bool open = cmd_open.update(raw.cmd_open, cfg.cmd_ms);
        const bool close = cmd_close.update(raw.cmd_close, cfg.cmd_ms);
        const bool at_open = sw_open.update(raw.sw_open, cfg.switch_ms);
        const bool at_closed = sw_closed.update(raw.sw_closed, cfg.switch_ms);

        both_ms = at_open && at_closed ? both_ms + 1 : 0;
        idle_ms = !open && !close ? idle_ms + 1 : 0;
        jumper_bad_ms = raw.jumper_ok ? 0 : jumper_bad_ms < cfg.jumper_ms ? jumper_bad_ms + 1 : jumper_bad_ms;

        if (error != HOOD_OK) {
            // Reset: both commands off, cause gone
            if (idle_ms >= cfg.reset_ms && both_ms == 0 && jumper_bad_ms == 0 && raw.driver_ok && v == 0) error = HOOD_OK;
        } else if (!raw.driver_ok) fail(HOOD_ERR_DRIVER);
        else if (open && close) fail(HOOD_ERR_COMMANDS);
        else if (jumper_bad_ms >= cfg.jumper_ms) fail(HOOD_ERR_JUMPER);
        else if (both_ms >= cfg.both_switches_ms) fail(HOOD_ERR_SWITCHES);

        if (error == HOOD_ERR_DRIVER) { v = 0; dir = 0; on = false; known = false; }
        else run(error != HOOD_OK ? 0 : open ? 1 : close ? -1 : 0, at_open, at_closed);

        gen.velocity = v;
        const bool still = v == 0 && error == HOOD_OK;
        return {still && at_open && !at_closed, still && at_closed && !at_open, error == HOOD_OK, on};
    }

private:
    struct Debounce {
        bool state = false;
        int ms = 0;
        bool update(bool raw, int limit) {
            ms = raw == state ? 0 : ms + 1;
            if (ms >= limit) { state = raw; ms = 0; }
            return state;
        }
    };

    void fail(HoodError e) { error = e; }

    void run(int want, bool at_open, bool at_closed) {
        // --- at an end switch ---
        const int end = at_open ? 1 : at_closed ? -1 : 0;
        if (dir != 0 && end == dir) {  // arrived, at creep or seek speed: stop at once
            v = 0; dir = 0; settle = cfg.settle_ms; last_end = end;
            gen.position = end > 0 ? cfg.travel : 0;
            known = true;
        }
        if (v == 0 && dir == 0) {
            if (end != 0) {
                if (last_end != end) drifts = 0;
                last_end = end;
                gen.position = end > 0 ? cfg.travel : 0;
                known = true;
                if (settle > 0) settle--; else on = false;  // gravity keeps the hood at both ends
            }
            if (end == 0 && !on) known = false;  // may have been moved by hand
            if (want == 0 || want == end) return;
            if (end == 0 && want == last_end && !on && ++drifts > cfg.retries) { fail(HOOD_ERR_DRIFT); return; }
            if (end != 0) drifts = 0;
            // --- start ---
            dir = want; on = true; start = gen.position; rest = 0;
            if (end == 0 && want != last_end) last_end = 0;
        }
        if (dir == 0) return;

        // --- on the way ---
        const int32_t pos = gen.position, done = std::abs(pos - start);
        // At any time, not just once: a hood pushed against its stop bounces and releases the switch for a moment
        if (end == -dir && done > cfg.release) { fail(HOOD_ERR_NOT_RELEASED); want = 0; }
        const int32_t to_go = known ? (dir > 0 ? cfg.travel - pos : pos) : cfg.travel - done;
        if (to_go < -cfg.overrun) { fail(HOOD_ERR_NOT_REACHED); known = false; want = 0; }

        int target = 0;
        if (want == dir) {
            target = known ? cfg.v_max : cfg.v_seek;
            if (known) {
                // brake in time: v^2 = v_creep^2 + 2 a s
                const int64_t s = to_go - cfg.creep_steps;
                const int64_t limit = (int64_t)cfg.v_creep * cfg.v_creep + (s > 0 ? 2 * (int64_t)cfg.accel * s : 0);
                while ((int64_t)target * target > limit && target > cfg.v_creep) target -= 1;
            }
        }
        const int speed = std::abs(v);
        rest += cfg.accel;
        const int dv = rest / 1000;
        rest %= 1000;
        const int next = speed < target ? (speed + dv < target ? speed + dv : target)
                                        : (speed - dv > target ? speed - dv : target);
        v = dir * next;
        if (next == 0 && target == 0) dir = 0;  // stopped on the way: motor stays on and holds the hood
    }

    StepGen &gen;
    HoodConfig cfg;
    Debounce cmd_open, cmd_close, sw_open, sw_closed;
    int v = 0, dir = 0, rest = 0, settle = 0, drifts = 0;
    int last_end = 0, both_ms = 0, idle_ms = 0, jumper_bad_ms = 0;
    int32_t start = 0;
    bool on = false;
};
