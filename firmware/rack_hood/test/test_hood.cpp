// Test of main/hood.h against a simulated motor, belt drive, hood and switches. No board needed.
//   g++ -std=c++17 -O2 -Wall -Wextra -o /tmp/test_hood test/test_hood.cpp && /tmp/test_hood
#include <algorithm>
#include <cmath>
#include <cstdio>
#include "../main/hood.h"

static int failed = 0;
static void check(bool ok, const char *what, const char *note = "") {
    failed += !ok;
    printf("%s %s %s\n", ok ? "ok  " : "FAIL", what, note);
}

struct Sim {
    // Hood angle 0 = switch "closed", 174.6 degrees = switch "open". Rubber stops lie 0.8 and 1.1 degrees behind.
    static constexpr double DEG = M_PI / 180, SPAN = 174.6 * DEG, RATIO = 7;
    double motor_torque = 0.17;  // Nm at the motor, weakest Ender 3 motor at 1 A
    double gravity = 0.43, friction = 0.12, inertia = 0.02;
    double angle = -0.5 * DEG, speed = 0;
    double block_at = -1;        // angle the hood cannot pass
    bool cut_open = false, cut_closed = false, stuck_open = false, stuck_closed = false, reversed = false;
    StepGen gen;
    Hood hood;
    HoodInputs in{false, false, false, false, true};
    HoodOutputs out{};
    long ticks = 0, field = 0;   // field = position of the magnetic field in steps
    double top_speed = 0;
    int wrong = 0;               // "open" or "closed" reported although the hood is somewhere else
    bool before = false;

    explicit Sim(double at = -0.5 * DEG) : angle(at), hood(gen) { align(); }
    void align() { field = lround(angle * RATIO / (2 * M_PI) * 1600 / 32) * 32; }
    bool sw_open() const { return stuck_open || (!cut_open && angle > SPAN); }
    bool sw_closed() const { return stuck_closed || (!cut_closed && angle < 0); }

    void ms(int n) {
        for (int k = 0; k < n; k++) {
            in.sw_open = sw_open(); in.sw_closed = sw_closed();
            const bool was_on = out.motor_on;
            out = hood.update(in);
            if (out.motor_on && !was_on) align();
            // what the gates on the board let through
            if ((out.open && sw_open() && angle < SPAN - DEG) || (out.closed && sw_closed() && angle > DEG)) wrong++;
            for (int i = 0; i < StepGen::RATE / 1000; i++) tick();
        }
    }
    void tick() {
        gen.tick();
        if (gen.step && !before) field += gen.dir != reversed ? 1 : -1;
        before = gen.step;
        const double dt = 1.0 / StepGen::RATE;
        double t = -gravity * std::sin((angle / SPAN - 74.0 / 174.6) * M_PI * 0.75) * -1;  // tips over at 74 degrees
        if (out.motor_on) {
            const double lag = field * 2 * M_PI / 1600 - angle * RATIO;  // motor angle
            t += RATIO * motor_torque * std::sin(lag * 50) - 0.05 * speed;
        }
        const double stop = 40;  // rubber stop, Nm/rad
        if (angle < -0.8 * DEG) t += (-0.8 * DEG - angle) * stop * 10;
        if (angle > SPAN + 1.1 * DEG) t += (SPAN + 1.1 * DEG - angle) * stop * 10;
        if (block_at >= 0 && angle > block_at) t += (block_at - angle) * stop * 100;
        t -= 0.02 * speed;
        // dry friction, may hold but never push
        const double dv = friction / inertia * dt;
        speed += t / inertia * dt;
        speed = std::fabs(speed) <= dv ? 0 : speed - std::copysign(dv, speed);
        angle += speed * dt;
        top_speed = std::max(top_speed, std::fabs(speed));
        ticks++;
    }
    int until_open(int limit) { int n = 0; while (!out.open && n < limit) { ms(1); n++; } return n; }
    int until_closed(int limit) { int n = 0; while (!out.closed && n < limit) { ms(1); n++; } return n; }
    void cmd(int w) { in.cmd_open = w > 0; in.cmd_close = w < 0; }
};

int main() {
    {
        const auto no = read_inputs(1, 0, 1, 0, false, true, true), nc = read_inputs(0, 1, 1, 0, true, true, true);
        const auto cut = read_inputs(0, 0, 0, 0, true, true, true), old = read_inputs(0, 1, 0, 1, false, false, true);
        check(no.cmd_open && !no.cmd_close && no.sw_open && !no.sw_closed, "Rev C, sensors not inverted: HIGH is on");
        check(!nc.cmd_open && nc.cmd_close && !nc.sw_open && nc.sw_closed, "Rev C, sensors inverted: LOW is on, commands unchanged");
        check(cut.sw_open && cut.sw_closed, "Rev C, sensors inverted, both wires dead: both switches on (error 2 follows)");
        check(old.cmd_open && !old.cmd_close && old.sw_open && !old.sw_closed, "Rev A and B: LOW is on");
        check(!sensor_inverted(false, false) && sensor_inverted(false, true), "PNP: normally open direct, normally closed inverted");
        check(sensor_inverted(true, false) && !sensor_inverted(true, true), "NPN: normally open inverted, normally closed direct");
    }
    char note[160];
    {
        Sim s; s.ms(1000);
        check(s.out.closed && s.out.ok && !s.out.motor_on, "power-on, closed: reports closed, does not move");
        int worst = 0; double lost = 0;
        for (int i = 0; i < 10; i++) {
            s.cmd(1); s.ms(30); check(!s.out.closed || i, "closed goes off as soon as it moves");
            worst = std::max(worst, s.until_open(8000)); s.ms(1500);
            if (!s.out.open || s.out.motor_on) lost++;
            s.cmd(-1); s.ms(30); worst = std::max(worst, s.until_closed(8000)); s.ms(1500);
            if (!s.out.closed || s.out.motor_on) lost++;
        }
        snprintf(note, sizeof note, "slowest %.2f s, top speed %.0f deg/s", worst / 1e3, s.top_speed / Sim::DEG);
        check(lost == 0 && worst < 4000 && s.out.ok, "10 times open and closed, motor off at the ends", note);
        check(s.wrong == 0, "never reported a wrong end");
    }
    for (double at : {20., 74., 150.}) for (int w : {1, -1}) {
        Sim s(at * Sim::DEG); s.gravity = 0;
        s.ms(500); bool quiet = !s.out.open && !s.out.closed && s.out.ok && std::fabs(s.angle - at * Sim::DEG) < 0.01;
        s.cmd(w); w > 0 ? s.until_open(12000) : s.until_closed(12000);
        snprintf(note, sizeof note, "from %.0f degrees to %s", at, w > 0 ? "open" : "closed");
        check(quiet && (w > 0 ? s.out.open : s.out.closed), "power-on in the middle: waits, then finds the end", note);
    }
    {
        Sim s; s.ms(100); s.cmd(1); s.ms(1500); s.cmd(0); s.ms(1000);
        double a = s.angle; s.ms(5000);
        check(std::fabs(s.angle - a) < 0.02 && s.out.motor_on && s.out.ok && !s.out.open && !s.out.closed, "command drops on the way (E-stop): stops and holds");
        s.cmd(1); s.until_open(6000); check(s.out.open, "goes on afterwards");
        s.cmd(-1); s.ms(1200); s.cmd(1); s.until_open(8000); s.ms(500);
        check(s.out.open && s.out.ok, "turns round on the way");
    }
    auto fault = [&](const char *what, HoodError want, auto set, auto mend, HoodError or_else = HOOD_OK) {
        if (or_else == HOOD_OK) or_else = want;
        Sim s; s.ms(100); set(s); s.cmd(1); s.ms(20000);
        double a = s.angle; bool ok = (s.hood.error == want || s.hood.error == or_else) && !s.out.ok && !s.out.open && !s.out.closed; s.ms(1000);
        ok = ok && std::fabs(s.angle - a) < 0.02;
        mend(s); s.ms(1000); bool held = !s.out.ok;  // command still on: must not start again by itself
        s.cmd(0); s.ms(500); bool cleared = s.out.ok;
        s.cmd(-1); s.until_closed(15000); s.cmd(1); s.ms(50); s.until_open(8000);
        snprintf(note, sizeof note, "held %d, cleared %d, runs again %d", held, cleared, s.out.open);
        check(ok && held && cleared && s.out.open && s.wrong == 0, what, note);
    };
    fault("switch 'open' cable broken", HOOD_ERR_NOT_REACHED, [](Sim &s) { s.cut_open = true; }, [](Sim &s) { s.cut_open = false; });
    fault("hood blocked half way", HOOD_ERR_NOT_REACHED, [](Sim &s) { s.block_at = 60 * Sim::DEG; }, [](Sim &s) { s.block_at = -1; },
          HOOD_ERR_NOT_RELEASED);  // a slipping motor may let it fall back onto the switch
    fault("switch 'closed' stuck", HOOD_ERR_NOT_RELEASED, [](Sim &s) { s.stuck_closed = true; }, [](Sim &s) { s.stuck_closed = false; });
    fault("motor turns the wrong way", HOOD_ERR_NOT_RELEASED, [](Sim &s) { s.reversed = true; }, [](Sim &s) { s.reversed = false; });
    fault("both switches on", HOOD_ERR_SWITCHES, [](Sim &s) { s.stuck_open = true; }, [](Sim &s) { s.stuck_open = false; });
    fault("driver fault", HOOD_ERR_DRIVER, [](Sim &s) { s.in.driver_ok = false; }, [](Sim &s) { s.in.driver_ok = true; });
    fault("jumper J4 missing or wrong", HOOD_ERR_JUMPER, [](Sim &s) { s.in.jumper_ok = false; }, [](Sim &s) { s.in.jumper_ok = true; });
    fault("motor unplugged", HOOD_ERR_NOT_RELEASED, [](Sim &s) { s.motor_torque = 0; }, [](Sim &s) { s.motor_torque = 0.17; });
    {
        Sim s; s.ms(100); s.reversed = true; s.cmd(1); int n = 0; while (s.out.ok && n < 9000) { s.ms(1); n++; }
        snprintf(note, sizeof note, "after %d ms", n);
        check(n < 1000, "wrong way is noticed within a second", note);
    }
    {
        Sim s; s.ms(100); s.cmd(1); s.ms(1000); s.in.cmd_close = true; s.ms(1500);
        check(s.hood.error == HOOD_ERR_COMMANDS && !s.out.ok && s.hood.moving() == false, "both commands: stops with an error");
    }
    {
        Sim s; s.ms(100); s.stuck_open = true; s.ms(200);
        check(!s.out.open && !s.out.closed && !s.out.ok, "short on switch 'open' while closed: open is not reported");
    }
    for (bool open : {false, true}) {  // at rest, normally closed switches, jumper J4 pulled: no end may be reported, above all not the other one
        StepGen g; Hood h(g); HoodOutputs o{}; bool swapped = false;
        auto run = [&](bool jumper, int n) {
            for (int i = 0; i < n; i++) { o = h.update(read_inputs(false, false, !open, open, true, true, true, jumper)); swapped |= open ? o.closed : o.open; }
        };
        run(true, 200); bool right = open ? o.open && !o.closed : o.closed && !o.open;
        run(false, 30); bool bounce = o.ok; run(true, 50);
        run(false, 200); bool off = !o.ok && !o.open && !o.closed && !o.motor_on;
        run(true, 500); bool back = o.ok && (open ? o.open : o.closed);
        check(right && bounce && off && back && !swapped, "J4 pulled at rest: error, never the wrong end", open ? "(hood open)" : "(hood closed)");
    }
    for (double torque : {0.26, 0.17, 0.12, 0.09}) {
        Sim s; s.motor_torque = torque; s.ms(100); s.cmd(1); int n = s.until_open(15000);
        snprintf(note, sizeof note, "%.2f Nm: %s after %.2f s, error %d", torque, s.out.open ? "open" : "not open", n / 1e3, s.hood.error);
        check(s.out.open != (s.hood.error != 0) && s.wrong == 0, "motor torque, arrives or reports an error", note);
    }
    puts(failed ? "FAILED" : "all passed");
    return failed != 0;
}
