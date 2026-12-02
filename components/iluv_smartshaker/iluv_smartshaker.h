#pragma once
#ifdef USE_ESP32

#include "esphome/components/ble_client/ble_client.h"
#include "esphome/components/esp32_ble_tracker/esp32_ble_tracker.h"
#include "esphome/components/time/real_time_clock.h"
#include "esphome/core/component.h"
#include "esphome/core/defines.h"
#include "esphome/core/helpers.h"
#include "esphome/core/preferences.h"

#ifdef USE_BINARY_SENSOR
#include "esphome/components/binary_sensor/binary_sensor.h"
#endif
#ifdef USE_DATETIME_TIME
#include "esphome/components/datetime/time_entity.h"
#endif
#ifdef USE_EVENT
#include "esphome/components/event/event.h"
#endif
#ifdef USE_NUMBER
#include "esphome/components/number/number.h"
#endif
#ifdef USE_SELECT
#include "esphome/components/select/select.h"
#endif
#ifdef USE_SWITCH
#include "esphome/components/switch/switch.h"
#endif

#include <esp_gap_ble_api.h>
#include <esp_gattc_api.h>

#include <initializer_list>

#include "protocol.h"

namespace esphome::iluv_smartshaker {

namespace espbt = esphome::esp32_ble_tracker;

/// On which days an alarm rings. The values are the option indexes of the days select.
enum AlarmDays : uint8_t {
  ALARM_DAYS_EVERY_DAY = 0,
  ALARM_DAYS_WEEKDAYS = 1,
  ALARM_DAYS_WEEKENDS = 2,
  ALARM_DAYS_ONCE = 3,
};
static const uint8_t ALARM_DAYS_COUNT = 4;

struct AlarmSetting {
  uint8_t hour{7};
  uint8_t minute{0};
  uint8_t days{ALARM_DAYS_WEEKDAYS};
  uint8_t strength{5};  // 1..5
  bool enabled{false};
  /// The shaker has confirmed a write of exactly this content. Cleared by every change.
  bool written{false};
} __attribute__((packed));

/// What Home Assistant sets and no report of the shaker carries. Kept here across
/// restarts. The snooze interval and the alarms live in the shaker and are written to
/// it at every connection, so that the shaker always has what Home Assistant shows.
struct Settings {
  uint8_t vibration_strength{5};  // 1..5, of the Pulse and Vibrate buttons
  uint8_t vibration_duration{4};  // seconds, of the Vibrate button
  uint8_t snooze_interval{9};     // minutes
  AlarmSetting alarms[protocol::ALARM_SLOTS];
} __attribute__((packed));

class SmartShakerHub;

#ifdef USE_DATETIME_TIME
/// The time of one alarm slot.
class AlarmTime final : public datetime::TimeEntity, public Parented<SmartShakerHub> {
 public:
  void set_slot(uint8_t slot) { this->slot_ = slot; }
  void publish(uint8_t hour, uint8_t minute);

 protected:
  void control(const datetime::TimeCall &call) override;

  uint8_t slot_{0};
};
#endif

/**
 * The connection to one SmartShaker 3 through a ble_client, and its protocol.
 *
 * The shaker asks for a secured link as soon as it is connected, and refuses
 * the subscription to its reports until the link is encrypted. So the order
 * is: services discovered AND link encrypted -> subscribe to FFD2 -> ready.
 *
 * Alarms live in the shaker, which rings them on its own; it cannot report
 * what an alarm holds. So the hub keeps the alarm table and, at every
 * connection, writes every configured slot to the shaker and deletes any
 * other alarm the shaker has enabled.
 *
 * It assumes nothing about its host: not when scanning runs, not how many
 * connection slots exist.
 */
class SmartShakerHub final : public Component, public ble_client::BLEClientNode {
 public:
  void setup() override;
  void dump_config() override;
  void gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if,
                           esp_ble_gattc_cb_param_t *param) override;
  void gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) override;

  void set_time(time::RealTimeClock *time) { this->time_ = time; }

  /// One pulse (about 1.2 s) at the stored strength.
  void pulse();
  /// Pulses, one after the other, for the stored duration at the stored strength.
  void vibrate();
  /// The same for a given duration (1..60 s) and strength (1..5); the stored values stay as they are.
  void vibrate(uint16_t seconds, uint8_t strength);
  /// Sends no more pulses; the one that is playing ends by itself.
  void stop_vibration();

  void set_vibration_strength(float strength);
  void set_vibration_duration(float seconds);
  void set_snooze_interval(float minutes);

  void set_alarm_enabled(uint8_t slot, bool enabled);
  void set_alarm_time(uint8_t slot, uint8_t hour, uint8_t minute);
  void set_alarm_days(uint8_t slot, size_t days);
  void set_alarm_strength(uint8_t slot, float strength);

  /// Writes any bytes to FFD1. For exploring the protocol on a bench; not for automations.
  void write_frame(const uint8_t *data, size_t length);

#ifdef USE_BINARY_SENSOR
  SUB_BINARY_SENSOR(connected)
  SUB_BINARY_SENSOR(alarms_silenced)
  SUB_BINARY_SENSOR(power)
  SUB_BINARY_SENSOR(charging)
#endif
#ifdef USE_NUMBER
  SUB_NUMBER(vibration_strength)
  SUB_NUMBER(vibration_duration)
  SUB_NUMBER(snooze_interval)
  void set_alarm_strength_number(uint8_t slot, number::Number *number) {
    this->alarm_strength_numbers_[slot] = number;
    this->configured_slots_ |= 1UL << slot;
  }
#endif
#ifdef USE_SWITCH
  void set_alarm_switch(uint8_t slot, switch_::Switch *alarm_switch) {
    this->alarm_switches_[slot] = alarm_switch;
    this->configured_slots_ |= 1UL << slot;
  }
#endif
#ifdef USE_SELECT
  void set_alarm_days_select(uint8_t slot, select::Select *select) {
    this->alarm_days_selects_[slot] = select;
    this->configured_slots_ |= 1UL << slot;
  }
#endif
#ifdef USE_DATETIME_TIME
  void set_alarm_time_entity(uint8_t slot, AlarmTime *time) {
    this->alarm_times_[slot] = time;
    this->configured_slots_ |= 1UL << slot;
  }
#endif
#ifdef USE_EVENT
  void set_alarm_event(event::Event *event) { this->alarm_event_ = event; }
#endif

 protected:
  bool is_ready_() const { return this->node_state == espbt::ClientState::ESTABLISHED; }
  bool is_configured_(uint8_t slot) const {
    return slot < protocol::ALARM_SLOTS && (this->configured_slots_ & (1UL << slot)) != 0;
  }
  void reset_link_();
  void subscribe_when_secured_();
  void on_ready_();
  void sync_time_();
  void sync_alarms_(uint32_t enabled_in_shaker);
  void write_alarm_(uint8_t slot);
  void alarm_changed_(uint8_t slot);
  void next_pulse_();
  void save_settings_();
  void publish_settings_();
  void publish_alarm_(uint8_t slot);
  void publish_alarms_silenced_(bool silenced);
  void publish_power_state_(uint8_t power_state);
  void trigger_alarm_event_(const char *type);
  void set_connected_(bool connected);
  void send_(protocol::Command opcode, std::initializer_list<uint8_t> data);
  bool write_(const uint8_t *data, size_t length, uint8_t alarm_slot);
  void write_confirmed_(bool ok);
  void handle_report_(const uint8_t *frame, uint16_t length);

  time::RealTimeClock *time_{nullptr};
  ESPPreferenceObject settings_pref_;
  Settings settings_;
  uint32_t configured_slots_{0};  // bit n: slot n has an entity, so the hub owns that alarm

  uint16_t input_handle_{0};
  uint16_t output_handle_{0};
  uint16_t output_cccd_handle_{0};
  bool discovered_{false};
  bool encrypted_{false};
  bool subscribing_{false};
  bool alarms_synced_{false};  // in this connection
  uint8_t ringing_slot_{protocol::ALARM_SLOTS};  // the alarm that rang last; ALARM_SLOTS means none
  uint8_t pulses_left_{0};
  uint8_t pulse_strength_{0};

  // Writes to FFD1 are confirmed in the order they were sent. Each entry says which alarm slot
  // the write carried (NO_SLOT for any other frame), so that a confirmation can mark that slot
  // as written. A slot counts as written when its last write is confirmed.
  static const uint8_t NO_SLOT = protocol::ALARM_SLOTS;
  static const uint8_t MAX_UNCONFIRMED_WRITES = 96;
  uint8_t unconfirmed_writes_[MAX_UNCONFIRMED_WRITES];
  uint8_t unconfirmed_head_{0};
  uint8_t unconfirmed_count_{0};
  uint8_t unconfirmed_of_slot_[protocol::ALARM_SLOTS]{};

#ifdef USE_NUMBER
  number::Number *alarm_strength_numbers_[protocol::ALARM_SLOTS]{};
#endif
#ifdef USE_SWITCH
  switch_::Switch *alarm_switches_[protocol::ALARM_SLOTS]{};
#endif
#ifdef USE_SELECT
  select::Select *alarm_days_selects_[protocol::ALARM_SLOTS]{};
#endif
#ifdef USE_DATETIME_TIME
  AlarmTime *alarm_times_[protocol::ALARM_SLOTS]{};
#endif
#ifdef USE_EVENT
  event::Event *alarm_event_{nullptr};
#endif
};

}  // namespace esphome::iluv_smartshaker

#endif  // USE_ESP32
