// TMC2209 stepper driver module over its one-wire UART. TX reaches the pin through 1 kOhm, so every byte sent is also received.
#pragma once
#include <cstdint>
#include "driver/uart.h"
#include "freertos/FreeRTOS.h"

class Tmc2209 {
public:
    Tmc2209(uart_port_t port, int tx, int rx) : port(port) {
        const uart_config_t c = {.baud_rate = 115200, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
                                 .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
                                 .rx_flow_ctrl_thresh = 0, .source_clk = UART_SCLK_DEFAULT, .flags = {}};
        ESP_ERROR_CHECK(uart_driver_install(port, 256, 0, 0, nullptr, 0));
        ESP_ERROR_CHECK(uart_param_config(port, &c));
        ESP_ERROR_CHECK(uart_set_pin(port, tx, rx, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    }

    // Current with 0.11 Ohm on the module (R110): 1.77 A rms * (run + 1) / 32. The write counter proves that all registers arrived.
    bool configure(int run, int hold) {
        uint32_t in, before, after;
        if (!read(IOIN, in) || in >> 24 != 0x21) return false;            // no TMC2209 in the socket
        const uint32_t spread = in & 1 << 8 ? 0 : 1 << 2;                 // the SPREAD pin inverts this bit, modules differ
        if (!read(IFCNT, before)) return false;
        write(GCONF, spread | 1 << 6 | 1 << 7 | 1 << 8);  // SpreadCycle, UART on, microsteps by register, step filter
        write(IHOLD_IRUN, hold | run << 8 | 8 << 16);
        write(TPOWERDOWN, 20);
        write(CHOPCONF, 0x15010053);                      // 1/8 steps interpolated to 1/256, full sense range
        write(GSTAT, 7);                                  // clear the old flags
        return read(IFCNT, after) && ((after - before) & 0xFF) == 5;
    }

    enum Status { GOOD, FAULT, RESTARTED, SILENT };
    Status status() {
        uint32_t g, d;
        if (!read(GSTAT, g) || !read(DRV_STATUS, d)) return SILENT;
        if (d & 0x3E || g & 2) return FAULT;              // too hot, or short to ground or supply
        return g & 1 ? RESTARTED : GOOD;                  // lost its supply, and with it the registers
    }

private:
    enum : uint8_t { GCONF = 0x00, GSTAT = 0x01, IFCNT = 0x02, IOIN = 0x06, IHOLD_IRUN = 0x10, TPOWERDOWN = 0x11, CHOPCONF = 0x6C, DRV_STATUS = 0x6F };

    static uint8_t crc(const uint8_t *p, int n) {
        uint8_t c = 0;
        while (n--) for (int i = 0, b = *p++; i < 8; i++, b >>= 1) c = ((c >> 7) ^ (b & 1)) ? c << 1 ^ 7 : c << 1;
        return c;
    }
    bool send(const uint8_t *p, int n) {
        uint8_t echo[8];
        uart_flush_input(port);
        uart_write_bytes(port, p, n);
        return uart_read_bytes(port, echo, n, pdMS_TO_TICKS(10)) == n;
    }
    void write(uint8_t reg, uint32_t v) {
        uint8_t m[8] = {0x05, 0, uint8_t(reg | 0x80), uint8_t(v >> 24), uint8_t(v >> 16), uint8_t(v >> 8), uint8_t(v), 0};
        m[7] = crc(m, 7);
        send(m, 8);
    }
    bool read(uint8_t reg, uint32_t &v) {
        uint8_t m[4] = {0x05, 0, reg, 0}, a[8];
        m[3] = crc(m, 3);
        if (!send(m, 4) || uart_read_bytes(port, a, 8, pdMS_TO_TICKS(10)) != 8) return false;
        if (a[0] != 0x05 || a[1] != 0xFF || a[2] != reg || a[7] != crc(a, 7)) return false;
        v = uint32_t(a[3]) << 24 | a[4] << 16 | a[5] << 8 | a[6];
        return true;
    }
    uart_port_t port;
};
