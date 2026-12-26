/* Runs the real firmware of the rack controller on a simulated ATmega328P (simavr), with the board around it.
 *
 *   nano_sim firmware.elf <serial fd>
 *
 * stdin:  "P <hex>" sets the 8 place sensors, bit 0 = place 1
 * stdout: "L <red hex> <green hex>" whenever the outputs of the two 74HC595 change (0 0 while OE is off)
 */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <simavr/avr_ioport.h>
#include <simavr/avr_uart.h>
#include <simavr/sim_avr.h>
#include <simavr/sim_elf.h>

static int serial_fd, shift, latched, oe = 1, data, shown = -1;
static avr_irq_t *uart_in;

static void show(void) {
    int now = oe ? 0 : latched;
    if (now == shown) return;
    shown = now;
    /* LEDs on U1 QA..QH, then U2 QA..QH, as in the net list of the board */
    static const char *net[16] = {"R4", "G4", "R3", "G3", "R2", "G2", "R1", "G1", "R8", "G8", "R7", "G7", "R6", "G6", "R5", "G5"};
    int red = 0, green = 0;
    for (int i = 0; i < 16; i++)
        if (now >> i & 1) *(net[i][0] == 'R' ? &red : &green) |= 1 << (net[i][1] - '1');
    printf("L %02x %02x\n", red, green);
    fflush(stdout);
}
static void on_oe(struct avr_irq_t *i, uint32_t v, void *p) { oe = v; show(); }
static void on_data(struct avr_irq_t *i, uint32_t v, void *p) { data = v; }
static void on_clock(struct avr_irq_t *i, uint32_t v, void *p) { if (v && !i->value) shift = ((shift << 1) | (data & 1)) & 0xFFFF; }
static void on_latch(struct avr_irq_t *i, uint32_t v, void *p) { if (v && !i->value) { latched = shift; show(); } }
static void on_uart(struct avr_irq_t *i, uint32_t v, void *p) { uint8_t b = v; if (write(serial_fd, &b, 1) < 0) exit(0); }

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }

int main(int argc, char **argv) {
    static const char port[8] = {'B', 'B', 'D', 'D', 'D', 'D', 'D', 'D'};   /* D9, D8, D7 .. D2 */
    static const int bit[8] = {1, 0, 7, 6, 5, 4, 3, 2};
    elf_firmware_t fw = {{0}};
    if (argc != 3 || elf_read_firmware(argv[1], &fw)) return 1;
    serial_fd = atoi(argv[2]);
    fcntl(serial_fd, F_SETFL, O_NONBLOCK);
    fcntl(0, F_SETFL, O_NONBLOCK);

    avr_t *avr = avr_make_mcu_by_name("atmega328p");
    avr_init(avr);
    fw.frequency = 16000000;
    avr_load_firmware(avr, &fw);
    uint32_t flags = 0;
    avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
    uart_in = avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_INPUT);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), UART_IRQ_OUTPUT), on_uart, 0);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ('C'), 0), on_oe, 0);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ('B'), 2), on_latch, 0);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ('B'), 3), on_data, 0);
    avr_irq_register_notify(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ('B'), 4), on_clock, 0);

    int places = 0;
    double start = now();
    char line[64];
    for (;;) {
        /* one millisecond of the chip, then wait for the clock on the wall */
        avr_cycle_count_t until = avr->cycle + 16000;
        for (int i = 0; i < 8; i++)
            avr_raise_irq(avr_io_getirq(avr, AVR_IOCTL_IOPORT_GETIRQ(port[i]), bit[i]), (places >> i) & 1);
        while (avr->cycle < until) {
            int s = avr_run(avr);
            if (s == cpu_Done || s == cpu_Crashed) return 2;
        }
        uint8_t b[4];
        int n = read(serial_fd, b, 4);          /* 38400 baud = 3.84 bytes per ms */
        if (n == 0) return 0;
        for (int i = 0; i < n; i++) avr_raise_irq(uart_in, b[i]);
        n = read(0, line, sizeof line - 1);
        if (n == 0) return 0;
        if (n > 0) {
            line[n] = 0;
            char *last = strrchr(line, 'P');
            if (last) places = strtol(last + 1, 0, 16);
        }
        double ahead = avr->cycle / 16e6 - (now() - start);
        if (ahead > 0) usleep(ahead * 1e6);
    }
}
