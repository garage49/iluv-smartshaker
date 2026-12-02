#pragma once

// =============================================================================
// iLuv SmartShaker 3: everything this component knows about the device.
//
// None of it comes from the vendor. It was read from the vendor app's Bluetooth
// traffic (HCI captures on an iPhone, 2026-12-01) and then confirmed by talking
// to the device from an ESP32-S3 the same day. The frames that were seen, with
// what was done to produce each, are in docs/protocol.md; the Python twin of
// this file is smartshaker_ble/protocol.py.
//
// THE DEVICE
//   Product            iLuv SmartShaker 3, model SMSHAKER3BK: a bed shaker (a puck that
//                      goes under the pillow and vibrates), battery 1500 mAh, USB-C
//   Vendor app         "SmartShaker 3": Android package com.iluv.smartshaker3,
//                      iOS version 3.2.8 r111 was the one captured
//   Inside             Nordic nRF52 (PnP ID: vendor 0x1915, product 0xEEEE, version 0x0001)
//   Device Information manufacturer "JWIN", model "SmartShaker3", hardware "1.0",
//                      firmware "1.2", software "3.7" (the app updated it from 3.5
//                      at its first connection, without asking)
//   Advertised name    "SmartShaker3"
//   Address            random static: it does not rotate, so a unit can be named by it
//   Advertising        flags 06 while it has no bond and 04 once it has one,
//                      appearance 00C1, TX power +4 dBm, service solicitation 1805.
//                      FFD0 is not in the advertisement. About one packet per 0.8 s.
//                      It does not advertise while connected: one central at a time.
//   On the device      a snooze button, an alarm on/off slide switch, a reset button
//                      (it only reboots), LEDs
//
// GATT  (handles as of software revision 3.7; the component looks them up by UUID)
//   1800  Generic Access        0x0001..0x0009   device name 0x0003
//   1801  Generic Attribute     0x000A
//   180A  Device Information    0x000B..0x0017   2A29 0x000D  2A24 0x000F  2A27 0x0011
//                                                2A26 0x0013  2A28 0x0015  2A50 0x0017
//   180F  Battery               0x0018..0x001B   2A19 0x001A (read, notify), CCCD 0x001B
//   FFD0  the shaker's service  0x001C..0x0021   FFD1 0x001E (write, write without response)
//                                                FFD2 0x0020 (notify), CCCD 0x0021
//   FE59  Nordic Secure DFU     0x0022..         8EC90003-F315-4F60-9FB8-838830DAEA50 0x0024
//                                                (write, indicate), CCCD 0x0025
//         NEVER write to 0x0024. Writing 01 reboots the shaker into its bootloader
//         (address + 1, name "DfuTarg"); that is how the app updates the firmware.
//   ATT MTU is 23 (the shaker answers 23 whatever is asked), so a value is 20 bytes at most.
//
// THE LINK
//   Security     As soon as it is connected the shaker sends an SMP Security Request.
//                Pairing is LE Legacy, Just Works, with bonding; the shaker's IO
//                capability is NoInputNoOutput, no MITM, no Secure Connections.
//                Writing FFD2's CCCD on an unencrypted link fails with ATT error 05
//                (Insufficient Authentication). A reconnection encrypts with the
//                stored bond, without pairing.
//   Bond lock    Once it has a bond the shaker accepts connections ONLY from the
//                bonded central. Any other central gets no answer to its connection
//                request (the ESP32 sees disconnect reason 0x3E and open status 133).
//   Pairing mode Hold the snooze button for 10 seconds: the LED blinks blue and a
//                new central may connect and pair. The reset button does not clear
//                the bond. Whether pairing mode drops the previous bond is not known.
//   Parameters   The shaker asks (L2CAP) for a connection interval of 200..500 ms,
//                latency 2, supervision timeout 6 s. A command lands in 0.5..1 s.
//   Measured     From the ESP32: connection to paired 0.7 s, to ready 2.6 s; with a
//                bond, connection to ready 0.6 s. The bond survives restart and OTA.
//   The phone    The shaker is also a GATT client of an iPhone: it subscribes to
//                the Apple Notification Center Service to vibrate on calls and app
//                notifications. An ESP32 has no such service and nothing else is
//                affected by its absence.
//
// FRAMES
//   [kind][opcode][length][data ...]       length counts the data only
//   kind 01 = a command, written to FFD1;  kind 02 = a report, notified on FFD2
//   No checksum, no sequence number. Integers are little-endian.
//   The shaker takes a command as Write Request or Write Command alike, and answers
//   none of them with a frame, except GET_STATUS.
//
// VIBRATION
//   One VIBRATE command is one pulse of about 1.2 s (ten sent at once played for
//   12.3 s). Commands that arrive during a pulse queue up and play one after the
//   other. There is no stop command. It vibrates even with the alarm switch off.
//
// ALARMS
//   They live in the shaker and it rings them by itself, connected or not (seen
//   with the phone's Bluetooth off). There are 20 slots, numbered 0..19; a write
//   to slot 20 or beyond is ignored. ADD and UPDATE do the same thing: either creates the alarm or
//   overwrites it. Deleting a slot does not renumber the others. An alarm that
//   does not repeat disables itself once it has rung. While one rings the shaker
//   reports RINGING; its snooze button gives HANDLED 0 and it rings again after
//   the snooze interval; moving the alarm switch to off gives HANDLED 1.
//   The shaker cannot report what an alarm holds, nor any setting.
//
// TIME
//   The shaker has no time source. SET_TIME carries the local wall-clock time as
//   seconds counted from 1970-01-01 00:00 as if it were UTC. With a DST region
//   set the shaker shifts its clock by itself; this component sets none.
//
// NOT KNOWN
//   What the shaker sends when a ringing alarm stops with nobody touching it.
//   Whether SET_LED_ALERT matters outside phone notifications; LED value 1.
//   Opcodes never seen: 03, 08, 09, 0E, 0F, 11, 12, 14 as commands. Status bit 23.
//   How many VIBRATE commands queue (ten did). The battery cost of a held link.
// =============================================================================

#include <cstddef>
#include <cstdint>

namespace esphome::iluv_smartshaker::protocol {

static const uint16_t SERVICE_UUID = 0xFFD0;
static const uint16_t INPUT_CHARACTERISTIC_UUID = 0xFFD1;   // central -> shaker, write
static const uint16_t OUTPUT_CHARACTERISTIC_UUID = 0xFFD2;  // shaker -> central, notify; its CCCD demands encryption
static const uint16_t CCCD_UUID = 0x2902;

static const uint8_t KIND_COMMAND = 0x01;
static const uint8_t KIND_REPORT = 0x02;

static const size_t HEADER_SIZE = 3;
static const size_t MAX_DATA = 17;  // ATT MTU 23 leaves 20 bytes for a value
static const size_t MAX_FRAME = HEADER_SIZE + MAX_DATA;

// Seen from the app unless noted. The example bytes are frames the app really sent.
enum Command : uint8_t {
  COMMAND_SET_TIME = 0x01,             // 4 bytes, see TIME.              01 01 04 18 26 0f 6b = 19:55:04
  COMMAND_SET_DST = 0x02,              // DstRegion.                      01 02 01 01 = US
  COMMAND_SET_SNOOZE_INTERVAL = 0x04,  // minutes.                        01 04 01 09
  COMMAND_SET_LED_ALERT = 0x05,        // LED_OFF / LED_ON, on the app's "Alert Setting" screen.  01 05 01 02
  COMMAND_SET_ALERT_STRENGTH = 0x06,   // strength - 1, for phone notifications.                  01 06 01 04
  COMMAND_VIBRATE = 0x07,              // strength - 1; one pulse (the app's "Try Vibration").    01 07 01 04
  // The shaker treats the next two alike: either one creates the alarm or overwrites it.
  COMMAND_ADD_ALARM = 0x0A,            // 7 alarm bytes.                  01 0a 07 00 01 02 04 25 06 00 = 06:37
  COMMAND_UPDATE_ALARM = 0x0B,         // 7 alarm bytes.                  01 0b 07 00 01 00 01 0f 15 0a = 21:15 Mon, Wed
  COMMAND_DELETE_ALARM = 0x0C,         // alarm index; an absent one is ignored.  01 0c 01 00
  COMMAND_DELETE_ALL_ALARMS = 0x0D,    // no data. The app sends it at the end of its first sync.  01 0d 00
  // 0x10: which phone notifications make it vibrate: 1 byte calls on/off, 4 bytes one bit per app.
  //       01 10 05 01 ff ff ff 7f. Of no use without an iPhone; never sent here.
  COMMAND_GET_STATUS = 0x13,           // no data; answered with REPORT_STATUS.  01 13 00
  COMMAND_SET_ALERT_DURATION = 0x15,   // seconds / 4 - 1, for phone notifications; VIBRATE ignores it.  01 15 01 00
};

// The example bytes are frames the shaker really sent.
enum Report : uint8_t {
  REPORT_ALARM_SWITCH = 0x03,   // 0 off, 1 on: the alarm switch was moved.              02 03 01 00
  REPORT_ALARM_HANDLED = 0x08,  // 0 snoozed (snooze button), 1 ended (switch to off).   02 08 01 00
  REPORT_ALARM_RINGING = 0x09,  // alarm index, minute, hour.                            02 09 03 00 0e 14 = alarm 0, 20:14
  REPORT_POWER_STATE = 0x12,    // PowerState: USB plugged or pulled, charging finished. 02 12 01 00
  REPORT_STATUS = 0x14,         // 3 bytes, see STATUS_*. The answer to GET_STATUS; also sent unasked
                                // when an alarm starts to ring and when the alarm switch goes off.
                                // 02 14 03 23 00 60 = alarms 0, 1, 5 enabled, switch on, charged
};

enum PowerState : uint8_t {
  POWER_STATE_BATTERY = 0,   // no USB power
  POWER_STATE_CHARGING = 1,
  POWER_STATE_CHARGED = 2,
};

// (DST_NONE and its siblings are macros of sys/time.h, hence the longer names.)
enum DstRegion : uint8_t {
  DST_REGION_NONE = 0,
  DST_REGION_US = 1,
  DST_REGION_UK = 2,
  DST_REGION_EU = 3,
  DST_REGION_AUS = 4,
  DST_REGION_NZ = 5,
};

static const uint8_t LED_OFF = 0;
static const uint8_t LED_ON = 2;

static const uint8_t STRENGTH_MIN = 1;
static const uint8_t STRENGTH_MAX = 5;
static const uint8_t ALARM_SLOTS = 20;  // slot 19 is taken, 20 and beyond are ignored

// Repeat masks: bit 0 Sunday .. bit 6 Saturday.
static const uint8_t REPEAT_ONCE = 0x00;
static const uint8_t REPEAT_EVERY_DAY = 0x7F;
static const uint8_t REPEAT_WEEKDAYS = 0x3E;  // Monday..Friday
static const uint8_t REPEAT_WEEKENDS = 0x41;  // Sunday and Saturday

// One COMMAND_VIBRATE makes one pulse. Commands that arrive during a pulse are
// queued and played one after the other: ten sent at once took 12.3 s.
static const uint32_t VIBRATE_PULSE_MS = 1200;

// The status is a 24-bit little-endian value.
static const uint32_t STATUS_ENABLED_ALARMS_MASK = 0x0FFFFF;  // bits 0..19, one per alarm index
static const uint8_t STATUS_POWER_STATE_SHIFT = 20;           // bits 20..21: PowerState
static const uint32_t STATUS_POWER_STATE_MASK = 0x3;
static const uint32_t STATUS_ALARM_SWITCH_ON = 1UL << 22;

struct Alarm {
  uint8_t index;     // slot; other alarms keep their numbers when one is deleted
  uint8_t hour;      // 0..23
  uint8_t minute;    // 0..59
  uint8_t repeat;    // bit 0 Sunday .. bit 6 Saturday; 0 rings once
  uint8_t strength;  // 1..5
  bool led;
  bool enabled;

  bool is_valid() const {
    return this->index < ALARM_SLOTS && this->hour <= 23 && this->minute <= 59 && this->repeat <= 0x7F &&
           this->strength >= STRENGTH_MIN && this->strength <= STRENGTH_MAX;
  }

  /// Writes the 7 bytes the add and update commands carry.
  void encode(uint8_t *out) const {
    out[0] = this->index;
    out[1] = this->enabled ? 1 : 0;
    out[2] = this->led ? LED_ON : LED_OFF;
    out[3] = this->strength - 1;
    out[4] = this->minute;
    out[5] = this->hour;
    out[6] = this->repeat;
  }
};
static const size_t ALARM_SIZE = 7;

/// Days from 1970-01-01 to the given civil date (proleptic Gregorian).
constexpr int32_t days_from_civil(int32_t year, uint32_t month, uint32_t day) {
  year -= month <= 2 ? 1 : 0;
  const int32_t era = (year >= 0 ? year : year - 399) / 400;
  const uint32_t year_of_era = static_cast<uint32_t>(year - era * 400);
  const uint32_t day_of_year = (153 * (month > 2 ? month - 3 : month + 9) + 2) / 5 + day - 1;
  const uint32_t day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
  return era * 146097 + static_cast<int32_t>(day_of_era) - 719468;
}

/// What COMMAND_SET_TIME carries: the wall-clock time counted as if it were UTC.
constexpr uint32_t wall_clock_seconds(uint16_t year, uint8_t month, uint8_t day, uint8_t hour, uint8_t minute,
                                      uint8_t second) {
  return static_cast<uint32_t>(days_from_civil(year, month, day)) * 86400UL + hour * 3600UL + minute * 60UL + second;
}

// The frame the vendor app sent at 19:55:04 on 2026-12-01 carried 18 26 0f 6b.
static_assert(wall_clock_seconds(2026, 12, 1, 19, 55, 4) == 0x6B0F2618, "SET_TIME encoding");

}  // namespace esphome::iluv_smartshaker::protocol
