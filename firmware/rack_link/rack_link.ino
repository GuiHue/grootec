// Controller of the BT30 tool rack: 8 place sensors in, 8 two-colour LEDs out, RS232 to a Beckhoff EL6001.
// Counterpart: components/rack_link.comp. Board, pins, wiring: docs/RACK-SERIAL.md.
//
// Arduino Nano (ATmega328P). A Nano Every works too, then the link uses its Serial1 on the same two pins.
//
//   PC to rack:  A5 12 seq-low  red        green   seq-high  crc
//   rack to PC:  A5 11 echo-low echo-high  places  status    crc
//   echo: last seq received. status bit 0: the PC has been heard in the last 500 ms.
//   crc: CRC-8, polynomial 0x07, start 0xFF, over bytes 0 to 5.
//
// No watchdog on purpose: the old Nano bootloader hangs in a reset loop after a watchdog reset. If the firmware
// stops, the telegrams stop and the PC reports the link as lost after 100 ms.

#if defined(ARDUINO_AVR_NANO_EVERY)
#define LINK Serial1
#else
#define LINK Serial
#endif

const uint32_t BAUD = 38400;          // same value in the EL6001: 0x8000:11 = 8
const uint8_t PLACE_PIN[8] = {9, 8, 7, 6, 5, 4, 3, 2};   // sensor of place 1 to 8, HIGH = tool there
const uint8_t LED_ENABLE = A0;        // 74HC595 OE, LOW = LEDs on, pulled up on the board
const uint8_t LED_LATCH = 10;         // 74HC595 RCLK
const uint8_t LED_DATA = 11;          // 74HC595 SER of U1
const uint8_t LED_CLOCK = 12;         // 74HC595 SRCLK

const uint8_t DEBOUNCE_MS = 5;
const uint8_t SEND_MS = 10;
const uint16_t PC_TIMEOUT_MS = 500;

const uint8_t LEN = 7;
const uint8_t SOF = 0xA5, TO_PC = 0x11, TO_RACK = 0x12;

uint8_t places, stableFor[8];
uint8_t rx[LEN], rxCount;
uint8_t echoLow, echoHigh, red, green;
bool heard;
uint32_t lastHeard, lastSample, lastSend;

uint8_t crc8(const uint8_t *data, uint8_t len) {
  uint8_t crc = 0xFF;
  while (len--) {
    crc ^= *data++;
    for (uint8_t i = 0; i < 8; i++) crc = (crc & 0x80) ? (crc << 1) ^ 0x07 : crc << 1;
  }
  return crc;
}

// One 74HC595 drives four places, U1 places 1 to 4, U2 places 5 to 8. The highest place is on QA (red) and QB (green),
// the lowest on QG and QH, as the terminals sit on the board.
uint8_t fourPlaces(uint8_t r, uint8_t g) {
  uint8_t out = 0;
  for (uint8_t i = 0; i < 4; i++) {
    if (r & (1 << i)) out |= 1 << (6 - 2 * i);
    if (g & (1 << i)) out |= 1 << (7 - 2 * i);
  }
  return out;
}

void showLeds(uint8_t r, uint8_t g) {
  digitalWrite(LED_LATCH, LOW);
  shiftOut(LED_DATA, LED_CLOCK, MSBFIRST, fourPlaces(r >> 4, g >> 4));   // passes through into U2
  shiftOut(LED_DATA, LED_CLOCK, MSBFIRST, fourPlaces(r, g));             // stays in U1
  digitalWrite(LED_LATCH, HIGH);
}

void samplePlaces() {
  for (uint8_t i = 0; i < 8; i++) {
    bool now = digitalRead(PLACE_PIN[i]);
    if (now == bool(places & (1 << i))) stableFor[i] = 0;
    else if (++stableFor[i] >= DEBOUNCE_MS) {
      places ^= 1 << i;
      stableFor[i] = 0;
    }
  }
}

void receive(uint8_t b) {
  rx[rxCount++] = b;
  while (rxCount) {
    bool good = rx[0] == SOF && (rxCount < 2 || rx[1] == TO_RACK);
    if (good && rxCount < LEN) return;
    if (good && crc8(rx, LEN - 1) == rx[LEN - 1]) {
      echoLow = rx[2];
      echoHigh = rx[5];
      red = rx[3];
      green = rx[4];
      heard = true;
      lastHeard = millis();
      rxCount = 0;
      return;
    }
    memmove(rx, rx + 1, --rxCount);
  }
}

void setup() {
  digitalWrite(LED_ENABLE, HIGH);
  pinMode(LED_ENABLE, OUTPUT);
  pinMode(LED_LATCH, OUTPUT);
  pinMode(LED_DATA, OUTPUT);
  pinMode(LED_CLOCK, OUTPUT);
  for (uint8_t i = 0; i < 8; i++) {
    pinMode(PLACE_PIN[i], INPUT);
    if (digitalRead(PLACE_PIN[i])) places |= 1 << i;
  }
  showLeds(0, 0);
  digitalWrite(LED_ENABLE, LOW);
  LINK.begin(BAUD);
}

void loop() {
  uint32_t now = millis();
  while (LINK.available()) receive(LINK.read());
  if (heard && now - lastHeard > PC_TIMEOUT_MS) heard = false;

  if (now - lastSample >= 1) {
    lastSample = now;
    samplePlaces();
  }

  if (now - lastSend >= SEND_MS) {
    lastSend = now;
    uint8_t tx[LEN] = {SOF, TO_PC, echoLow, echoHigh, places, heard, 0};
    tx[LEN - 1] = crc8(tx, LEN - 1);
    LINK.write(tx, LEN);
    // no PC: all places blink red, once a second
    if (heard) showLeds(red, green);
    else showLeds(now & 512 ? 0xFF : 0, 0);
  }
}
