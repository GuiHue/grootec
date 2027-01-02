// Hood control of the tool rack, ESP32-S3 on the rack's board. See docs/RACK-HOOD.md.
// WiFi and Bluetooth are never started.
#include <atomic>
#include <initializer_list>
#include "driver/gpio.h"
#include "driver/gptimer.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/gpio_ll.h"
#include "hood.h"
#include "tmc2209.h"

static const char *TAG = "hood";

// Board revision. Rev C (true): inputs come over dividers, HIGH = 24 V on the wire. The jumpers J2 (NPN | PNP) and J3
// (normally closed | normally open) are read here, and SENSOR_POL tells the XOR gates in front of the place inputs and the
// green LEDs whether to invert. Rev A and B (false): inputs pass a Schmitt trigger that inverts, and a gate on the board combines
// OPEN and CLOSED with the end switch.
constexpr bool REV_C = true;
// Rev C takes the two commands at the top edge of the module, next to their filters
constexpr gpio_num_t IN_OPEN = REV_C ? GPIO_NUM_38 : GPIO_NUM_4, IN_CLOSE = REV_C ? GPIO_NUM_39 : GPIO_NUM_5;
constexpr gpio_num_t SW_OPEN = GPIO_NUM_6, SW_CLOSED = GPIO_NUM_7;
constexpr gpio_num_t SENSOR_NC = GPIO_NUM_18;   // Rev C only, jumper J3: HIGH = the sensors are normally closed
constexpr gpio_num_t SENSOR_NPN = GPIO_NUM_9;   // Rev C only, jumper J2 over a divider: HIGH = pull resistors at 24 V = NPN
constexpr gpio_num_t HOOD_NC = GPIO_NUM_10;     // 9 place board only, jumper J4: HIGH = the two hood switches are normally closed
constexpr bool HOOD_JUMPER = true;              // true: 9 place board (hood switches fixed PNP, own jumper J4). false: J2 and J3 apply to them too
// 9 place board: kind of the two hood switches, Omron TL-W3MB2 = normally closed. Fixed here on purpose. J4 is only compared with it:
// if J4 set the kind, a missing jumper would report "open" while the hood is closed, without an error.
constexpr bool HOOD_SWITCHES_NC = true;
constexpr gpio_num_t SENSOR_POL = GPIO_NUM_8;   // Rev C only, output: HIGH = invert the place sensors
constexpr gpio_num_t OUT_OPEN = GPIO_NUM_15, OUT_CLOSED = GPIO_NUM_16, OUT_OK = GPIO_NUM_17, LED = GPIO_NUM_21;
constexpr gpio_num_t STEP = GPIO_NUM_1, DIR = GPIO_NUM_2, MOTOR_OFF = GPIO_NUM_42;
constexpr int TMC_TX = 41, TMC_RX = 40;

constexpr int RUN = 17, HOLD = 8;  // 1.0 A rms while moving, 0.5 A when stopped on the way

static StepGen gen;
static std::atomic<bool> driver_ok{false};

static bool IRAM_ATTR on_timer(gptimer_handle_t, const gptimer_alarm_event_data_t *, void *) {
    gen.tick();
    gpio_ll_set_level(&GPIO, DIR, gen.dir);
    gpio_ll_set_level(&GPIO, STEP, gen.step);
    return false;
}

// The UART may block, so it has its own task
static void driver_task(void *) {
    Tmc2209 tmc(UART_NUM_1, TMC_TX, TMC_RX);
    int silent = 0;
    bool configured = false;
    for (;;) {
        if (!configured) {
            configured = tmc.configure(RUN, HOLD) && tmc.status() == Tmc2209::GOOD;
            driver_ok = configured;
            if (!configured) ESP_LOGE(TAG, "driver does not answer or reports a fault");
        } else {
            const auto s = tmc.status();
            silent = s == Tmc2209::SILENT ? silent + 1 : 0;
            if (s == Tmc2209::FAULT || s == Tmc2209::RESTARTED || silent >= 3) {
                ESP_LOGE(TAG, "driver fault %d", s);
                driver_ok = false;
                configured = false;
                silent = 0;
                vTaskDelay(pdMS_TO_TICKS(1000));
            }
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

static void output(gpio_num_t pin, int level) {
    gpio_set_level(pin, level);
    gpio_set_direction(pin, GPIO_MODE_OUTPUT);
}

static bool led(int ms, HoodError error, bool moving) {
    if (error) return ms % 3000 < error * 300 && ms % 300 < 150;  // counts the error number
    return moving ? ms % 200 < 100 : true;
}

extern "C" void app_main() {
    output(MOTOR_OFF, 1);
    for (auto p : {OUT_OPEN, OUT_CLOSED, OUT_OK, LED, STEP, DIR}) output(p, 0);
    for (auto p : {IN_OPEN, IN_CLOSE, SW_OPEN, SW_CLOSED}) {
        gpio_set_direction(p, GPIO_MODE_INPUT);
        // Rev A, B: nothing connected reads as off. Rev C: the dividers on the board set the level, a pull would shift it
        gpio_set_pull_mode(p, REV_C ? GPIO_FLOATING : GPIO_PULLUP_ONLY);
    }
    // no jumper on J3 reads as normally open; J2 comes over a divider, a pull would shift it
    gpio_set_direction(SENSOR_NC, GPIO_MODE_INPUT);
    gpio_set_pull_mode(SENSOR_NC, GPIO_PULLDOWN_ONLY);
    gpio_set_direction(HOOD_NC, GPIO_MODE_INPUT);   // no jumper on J4 reads LOW = does not match = error 7
    gpio_set_pull_mode(HOOD_NC, GPIO_PULLDOWN_ONLY);
    gpio_set_direction(SENSOR_NPN, GPIO_MODE_INPUT);
    gpio_set_pull_mode(SENSOR_NPN, REV_C ? GPIO_FLOATING : GPIO_PULLDOWN_ONLY);
    if (REV_C) output(SENSOR_POL, 0);

    gptimer_handle_t timer;
    gptimer_config_t tc = {};
    tc.clk_src = GPTIMER_CLK_SRC_DEFAULT;
    tc.direction = GPTIMER_COUNT_UP;
    tc.resolution_hz = 1000000;
    ESP_ERROR_CHECK(gptimer_new_timer(&tc, &timer));
    gptimer_event_callbacks_t cb = {.on_alarm = on_timer};
    ESP_ERROR_CHECK(gptimer_register_event_callbacks(timer, &cb, nullptr));
    ESP_ERROR_CHECK(gptimer_enable(timer));
    gptimer_alarm_config_t ac = {};
    ac.alarm_count = 1000000 / StepGen::RATE;
    ac.flags.auto_reload_on_alarm = true;
    ESP_ERROR_CHECK(gptimer_set_alarm_action(timer, &ac));
    ESP_ERROR_CHECK(gptimer_start(timer));

    xTaskCreate(driver_task, "driver", 4096, nullptr, 5, nullptr);
    for (int i = 0; i < 1000 && !driver_ok; i++) vTaskDelay(1);

    ESP_ERROR_CHECK(esp_task_wdt_add(nullptr));  // a hang resets the chip, and all outputs drop
    static Hood hood(gen);
    vTaskPrioritySet(nullptr, 10);
    HoodOutputs last{};
    HoodError last_error = HOOD_OK;
    TickType_t wake = xTaskGetTickCount();
    for (int ms = 0;; ms = ms < 599999 ? ms + 1 : 0) {
        const bool inverted = sensor_inverted(gpio_get_level(SENSOR_NPN), gpio_get_level(SENSOR_NC));
        if (REV_C) gpio_set_level(SENSOR_POL, inverted);
        const HoodInputs in = read_inputs(gpio_get_level(IN_OPEN), gpio_get_level(IN_CLOSE), gpio_get_level(SW_OPEN),
                                          gpio_get_level(SW_CLOSED), HOOD_JUMPER ? HOOD_SWITCHES_NC : inverted, REV_C,
                                          driver_ok, !HOOD_JUMPER || gpio_get_level(HOOD_NC) == HOOD_SWITCHES_NC);
        const HoodOutputs out = hood.update(in);
        gpio_set_level(OUT_OPEN, out.open);
        gpio_set_level(OUT_CLOSED, out.closed);
        gpio_set_level(OUT_OK, out.ok);
        gpio_set_level(MOTOR_OFF, !out.motor_on);
        gpio_set_level(LED, led(ms, hood.error, hood.moving()));
        if (out.open != last.open || out.closed != last.closed || hood.error != last_error)
            ESP_LOGI(TAG, "open %d closed %d error %d position %d", out.open, out.closed, hood.error, (int)gen.position);
        last = out;
        last_error = hood.error;
        esp_task_wdt_reset();
        vTaskDelayUntil(&wake, 1);
    }
}
