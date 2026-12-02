#include "iluv_smartshaker.h"

#ifdef USE_ESP32

#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace esphome::iluv_smartshaker {

static const char *const TAG = "iluv_smartshaker";

// Types of the alarm event entity.
static const char *const ALARM_EVENT_RINGING = "ringing";
static const char *const ALARM_EVENT_SNOOZED = "snoozed";
static const char *const ALARM_EVENT_ENDED = "ended";

// The repeat mask the shaker gets for each AlarmDays value.
static const uint8_t REPEAT_OF_DAYS[ALARM_DAYS_COUNT] = {protocol::REPEAT_EVERY_DAY, protocol::REPEAT_WEEKDAYS,
                                                         protocol::REPEAT_WEEKENDS, protocol::REPEAT_ONCE};

// The shaker asks for security by itself. If it has not within this time, the hub asks.
static const uint32_t SECURITY_REQUEST_TIMEOUT_MS = 5000;
static const char *const SECURITY_TIMEOUT_NAME = "security";
// The shaker has no network time; local time changes (DST) reach it at the next write.
static const uint32_t TIME_SYNC_INTERVAL_MS = 60 * 60 * 1000;
static const char *const TIME_SYNC_INTERVAL_NAME = "time";
static const char *const VIBRATE_INTERVAL_NAME = "vibrate";
static const uint8_t VIBRATION_DURATION_MAX_S = 60;
// The alarms are written once the shaker has said which ones it has. Asked again until it answers.
static const uint32_t STATUS_RETRY_INTERVAL_MS = 10000;
static const char *const STATUS_RETRY_INTERVAL_NAME = "status";

void SmartShakerHub::setup() {
  // The hash carries the layout: a stored blob of another shape must not be read as this one.
  this->settings_pref_ = global_preferences->make_preference<Settings>(
      fnv1_hash_extend(fnv1_hash("iluv_smartshaker settings v3"), this->parent()->get_address()));
  Settings stored;
  if (this->settings_pref_.load(&stored))
    this->settings_ = stored;
  this->publish_settings_();
  for (uint8_t slot = 0; slot < protocol::ALARM_SLOTS; slot++)
    this->publish_alarm_(slot);
  this->set_connected_(false);
  this->set_interval(TIME_SYNC_INTERVAL_NAME, TIME_SYNC_INTERVAL_MS, [this]() { this->sync_time_(); });
}

void SmartShakerHub::dump_config() {
  ESP_LOGCONFIG(TAG,
                "iLuv SmartShaker:\n"
                "  Address: %s\n"
                "  Vibration strength: %u\n"
                "  Vibration duration: %u s\n"
                "  Snooze interval: %u min",
                this->parent()->address_str(), this->settings_.vibration_strength,
                this->settings_.vibration_duration, this->settings_.snooze_interval);
  for (uint8_t slot = 0; slot < protocol::ALARM_SLOTS; slot++) {
    if (!this->is_configured_(slot))
      continue;
    const AlarmSetting &alarm = this->settings_.alarms[slot];
    ESP_LOGCONFIG(TAG, "  Alarm slot %u: %02u:%02u, days %u, strength %u, %s", slot, alarm.hour, alarm.minute,
                  alarm.days, alarm.strength, ONOFF(alarm.enabled));
  }
#ifdef USE_BINARY_SENSOR
  LOG_BINARY_SENSOR("  ", "Connected", this->connected_binary_sensor_);
  LOG_BINARY_SENSOR("  ", "Alarms silenced", this->alarms_silenced_binary_sensor_);
  LOG_BINARY_SENSOR("  ", "Power", this->power_binary_sensor_);
  LOG_BINARY_SENSOR("  ", "Charging", this->charging_binary_sensor_);
#endif
}

// ---------------------------------------------------------------------------
// Connection: discovered AND encrypted -> subscribe -> ready
// ---------------------------------------------------------------------------

void SmartShakerHub::reset_link_() {
  this->cancel_timeout(SECURITY_TIMEOUT_NAME);
  this->cancel_interval(STATUS_RETRY_INTERVAL_NAME);
  this->stop_vibration();
  this->alarms_synced_ = false;
  // What was not confirmed on this link never will be.
  this->unconfirmed_head_ = 0;
  this->unconfirmed_count_ = 0;
  std::fill(std::begin(this->unconfirmed_of_slot_), std::end(this->unconfirmed_of_slot_), 0);
  this->input_handle_ = 0;
  this->output_handle_ = 0;
  this->output_cccd_handle_ = 0;
  this->discovered_ = false;
  this->encrypted_ = false;
  this->subscribing_ = false;
  this->set_connected_(false);
}

void SmartShakerHub::gattc_event_handler(esp_gattc_cb_event_t event, esp_gatt_if_t gattc_if,
                                         esp_ble_gattc_cb_param_t *param) {
  switch (event) {
    case ESP_GATTC_DISCONNECT_EVT:
    case ESP_GATTC_CLOSE_EVT: {
      this->reset_link_();
      break;
    }
    case ESP_GATTC_SEARCH_CMPL_EVT: {
      auto *input =
          this->parent()->get_characteristic(protocol::SERVICE_UUID, protocol::INPUT_CHARACTERISTIC_UUID);
      auto *output =
          this->parent()->get_characteristic(protocol::SERVICE_UUID, protocol::OUTPUT_CHARACTERISTIC_UUID);
      auto *cccd = this->parent()->get_descriptor(protocol::SERVICE_UUID, protocol::OUTPUT_CHARACTERISTIC_UUID,
                                                  protocol::CCCD_UUID);
      if (input == nullptr || output == nullptr || cccd == nullptr) {
        ESP_LOGW(TAG, "[%s] Service FFD0 with FFD1 and FFD2 not found; is this a SmartShaker?",
                 this->parent()->address_str());
        this->status_set_warning();
        break;
      }
      this->input_handle_ = input->handle;
      this->output_handle_ = output->handle;
      this->output_cccd_handle_ = cccd->handle;
      this->discovered_ = true;
      if (!this->encrypted_) {
        this->set_timeout(SECURITY_TIMEOUT_NAME, SECURITY_REQUEST_TIMEOUT_MS, [this]() {
          if (this->discovered_ && !this->encrypted_) {
            ESP_LOGD(TAG, "[%s] The shaker did not ask for security; asking for it", this->parent()->address_str());
            this->parent()->pair();
          }
        });
      }
      this->subscribe_when_secured_();
      break;
    }
    case ESP_GATTC_WRITE_DESCR_EVT: {
      if (!this->subscribing_ || param->write.handle != this->output_cccd_handle_)
        break;
      this->subscribing_ = false;
      if (param->write.status != ESP_GATT_OK) {
        ESP_LOGW(TAG, "[%s] Subscribing to FFD2 failed, status=%d; disconnecting", this->parent()->address_str(),
                 param->write.status);
        this->status_set_warning();
        this->parent()->disconnect();
        break;
      }
      this->node_state = espbt::ClientState::ESTABLISHED;
      this->status_clear_warning();
      this->set_connected_(true);
      this->on_ready_();
      break;
    }
    case ESP_GATTC_WRITE_CHAR_EVT: {
      if (param->write.handle != this->input_handle_)
        break;
      if (param->write.status != ESP_GATT_OK) {
        ESP_LOGW(TAG, "[%s] Write to FFD1 failed, status=%d", this->parent()->address_str(), param->write.status);
      }
      this->write_confirmed_(param->write.status == ESP_GATT_OK);
      break;
    }
    case ESP_GATTC_NOTIFY_EVT: {
      if (this->output_handle_ != 0 && param->notify.handle == this->output_handle_)
        this->handle_report_(param->notify.value, param->notify.value_len);
      break;
    }
    default:
      break;
  }
}

void SmartShakerHub::gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param) {
  if (event != ESP_GAP_BLE_AUTH_CMPL_EVT)
    return;
  const auto &result = param->ble_security.auth_cmpl;
  if (memcmp(result.bd_addr, this->parent()->get_remote_bda(), sizeof(esp_bd_addr_t)) != 0)
    return;
  if (!result.success) {
    // Keys that the shaker no longer accepts would fail the same way at every connection.
    ESP_LOGW(TAG, "[%s] Securing the link failed, reason=0x%02x; forgetting the bond and disconnecting",
             this->parent()->address_str(), result.fail_reason);
    esp_ble_remove_bond_device(this->parent()->get_remote_bda());
    this->status_set_warning();
    this->parent()->disconnect();
    return;
  }
  this->cancel_timeout(SECURITY_TIMEOUT_NAME);
  this->encrypted_ = true;
  this->subscribe_when_secured_();
}

void SmartShakerHub::subscribe_when_secured_() {
  if (!this->discovered_ || !this->encrypted_ || this->subscribing_ || this->is_ready_())
    return;
  // The base class answers the registration by writing the CCCD.
  esp_err_t status = this->parent()->register_for_notify(this->output_handle_);
  if (status != ESP_OK) {
    ESP_LOGW(TAG, "[%s] register_for_notify on FFD2 failed, status=%d", this->parent()->address_str(), status);
    this->status_set_warning();
    return;
  }
  this->subscribing_ = true;
}

void SmartShakerHub::on_ready_() {
  ESP_LOGI(TAG, "[%s] Ready", this->parent()->address_str());
  // The hub writes wall-clock time, so the shaker must not shift it for DST on its own.
  this->send_(protocol::COMMAND_SET_DST, {protocol::DST_REGION_NONE});
  this->sync_time_();
  this->send_(protocol::COMMAND_SET_SNOOZE_INTERVAL, {this->settings_.snooze_interval});
  // The alarms follow the status report: it says which alarms the shaker has enabled.
  this->send_(protocol::COMMAND_GET_STATUS, {});
  this->set_interval(STATUS_RETRY_INTERVAL_NAME, STATUS_RETRY_INTERVAL_MS, [this]() {
    if (this->is_ready_() && !this->alarms_synced_)
      this->send_(protocol::COMMAND_GET_STATUS, {});
  });
}

// ---------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------

void SmartShakerHub::send_(protocol::Command opcode, std::initializer_list<uint8_t> data) {
  uint8_t frame[protocol::MAX_FRAME];
  frame[0] = protocol::KIND_COMMAND;
  frame[1] = opcode;
  frame[2] = static_cast<uint8_t>(data.size());
  std::copy(data.begin(), data.end(), frame + protocol::HEADER_SIZE);
  this->write_(frame, protocol::HEADER_SIZE + data.size(), NO_SLOT);
}

void SmartShakerHub::write_frame(const uint8_t *data, size_t length) { this->write_(data, length, NO_SLOT); }

bool SmartShakerHub::write_(const uint8_t *data, size_t length, uint8_t alarm_slot) {
  if (!this->is_ready_()) {
    ESP_LOGW(TAG, "[%s] Not connected; frame not sent", this->parent()->address_str());
    return false;
  }
  if (length > protocol::MAX_FRAME) {
    ESP_LOGW(TAG, "[%s] A frame of %u bytes does not fit one write", this->parent()->address_str(),
             static_cast<unsigned>(length));
    return false;
  }
  if (this->unconfirmed_count_ == MAX_UNCONFIRMED_WRITES) {
    ESP_LOGW(TAG, "[%s] %u writes wait for the shaker; frame not sent", this->parent()->address_str(),
             MAX_UNCONFIRMED_WRITES);
    return false;
  }
  char hex[format_hex_pretty_size(protocol::MAX_FRAME)];
  ESP_LOGD(TAG, "FFD1 -> %s", format_hex_pretty_to(hex, data, length, ' '));
  esp_err_t status =
      esp_ble_gattc_write_char(this->parent()->get_gattc_if(), this->parent()->get_conn_id(), this->input_handle_,
                               length, const_cast<uint8_t *>(data), ESP_GATT_WRITE_TYPE_RSP, ESP_GATT_AUTH_REQ_NONE);
  if (status != ESP_OK) {
    ESP_LOGW(TAG, "[%s] esp_ble_gattc_write_char failed, status=%d", this->parent()->address_str(), status);
    return false;
  }
  this->unconfirmed_writes_[(this->unconfirmed_head_ + this->unconfirmed_count_) % MAX_UNCONFIRMED_WRITES] =
      alarm_slot;
  this->unconfirmed_count_++;
  if (alarm_slot != NO_SLOT)
    this->unconfirmed_of_slot_[alarm_slot]++;
  return true;
}

void SmartShakerHub::write_confirmed_(bool ok) {
  if (this->unconfirmed_count_ == 0)
    return;
  const uint8_t slot = this->unconfirmed_writes_[this->unconfirmed_head_];
  this->unconfirmed_head_ = (this->unconfirmed_head_ + 1) % MAX_UNCONFIRMED_WRITES;
  this->unconfirmed_count_--;
  if (slot == NO_SLOT)
    return;
  this->unconfirmed_of_slot_[slot]--;
  // Every change of a slot sends the whole slot, so the last write carries what the table holds.
  if (ok && this->unconfirmed_of_slot_[slot] == 0 && !this->settings_.alarms[slot].written) {
    this->settings_.alarms[slot].written = true;
    this->settings_pref_.save(&this->settings_);
  }
}

void SmartShakerHub::sync_time_() {
  if (!this->is_ready_())
    return;
  ESPTime now = this->time_->now();
  if (!now.is_valid()) {
    ESP_LOGW(TAG, "[%s] The clock is not set yet; the shaker's time was not written", this->parent()->address_str());
    return;
  }
  uint32_t seconds =
      protocol::wall_clock_seconds(now.year, now.month, now.day_of_month, now.hour, now.minute, now.second);
  this->send_(protocol::COMMAND_SET_TIME, {static_cast<uint8_t>(seconds), static_cast<uint8_t>(seconds >> 8),
                                           static_cast<uint8_t>(seconds >> 16), static_cast<uint8_t>(seconds >> 24)});
}

// -- vibration ---------------------------------------------------------------

void SmartShakerHub::pulse() {
  this->send_(protocol::COMMAND_VIBRATE, {static_cast<uint8_t>(this->settings_.vibration_strength - 1)});
}

void SmartShakerHub::vibrate() {
  this->vibrate(this->settings_.vibration_duration, this->settings_.vibration_strength);
}

void SmartShakerHub::vibrate(uint16_t seconds, uint8_t strength) {
  if (!this->is_ready_()) {
    ESP_LOGW(TAG, "[%s] Not connected; not vibrating", this->parent()->address_str());
    return;
  }
  if (seconds == 0 || seconds > VIBRATION_DURATION_MAX_S || strength < protocol::STRENGTH_MIN ||
      strength > protocol::STRENGTH_MAX) {
    ESP_LOGW(TAG, "Vibration of %u s at strength %u is out of range (1..%u s, 1..%u)", seconds, strength,
             VIBRATION_DURATION_MAX_S, protocol::STRENGTH_MAX);
    return;
  }
  // The shaker queues what it gets, so the pulses are sent at the pace it plays them:
  // stopping then takes one pulse at most.
  this->pulses_left_ = (seconds * 1000UL + protocol::VIBRATE_PULSE_MS - 1) / protocol::VIBRATE_PULSE_MS;
  this->pulse_strength_ = strength;
  this->next_pulse_();
  this->set_interval(VIBRATE_INTERVAL_NAME, protocol::VIBRATE_PULSE_MS, [this]() { this->next_pulse_(); });
}

void SmartShakerHub::next_pulse_() {
  if (this->pulses_left_ == 0) {
    this->cancel_interval(VIBRATE_INTERVAL_NAME);
    return;
  }
  this->pulses_left_--;
  this->send_(protocol::COMMAND_VIBRATE, {static_cast<uint8_t>(this->pulse_strength_ - 1)});
}

void SmartShakerHub::stop_vibration() {
  this->pulses_left_ = 0;
  this->cancel_interval(VIBRATE_INTERVAL_NAME);
}

void SmartShakerHub::set_vibration_strength(float strength) {
  auto value = static_cast<uint8_t>(lroundf(strength));
  if (value < protocol::STRENGTH_MIN || value > protocol::STRENGTH_MAX) {
    ESP_LOGW(TAG, "Vibration strength %u is not %u..%u", value, protocol::STRENGTH_MIN, protocol::STRENGTH_MAX);
    return;
  }
  this->settings_.vibration_strength = value;
  this->save_settings_();
}

void SmartShakerHub::set_vibration_duration(float seconds) {
  auto value = static_cast<uint8_t>(lroundf(seconds));
  if (value == 0 || value > VIBRATION_DURATION_MAX_S) {
    ESP_LOGW(TAG, "Vibration duration %u s is not 1..%u", value, VIBRATION_DURATION_MAX_S);
    return;
  }
  this->settings_.vibration_duration = value;
  this->save_settings_();
}

void SmartShakerHub::set_snooze_interval(float minutes) {
  auto value = static_cast<uint8_t>(lroundf(minutes));
  if (value == 0) {
    ESP_LOGW(TAG, "Snooze interval must be at least 1 minute");
    return;
  }
  this->settings_.snooze_interval = value;
  this->save_settings_();
  if (this->is_ready_())
    this->send_(protocol::COMMAND_SET_SNOOZE_INTERVAL, {value});
}

// -- alarms --------------------------------------------------------------------

void SmartShakerHub::set_alarm_enabled(uint8_t slot, bool enabled) {
  if (!this->is_configured_(slot))
    return;
  this->settings_.alarms[slot].enabled = enabled;
  this->alarm_changed_(slot);
}

void SmartShakerHub::set_alarm_time(uint8_t slot, uint8_t hour, uint8_t minute) {
  if (!this->is_configured_(slot) || hour > 23 || minute > 59)
    return;
  this->settings_.alarms[slot].hour = hour;
  this->settings_.alarms[slot].minute = minute;
  this->alarm_changed_(slot);
}

void SmartShakerHub::set_alarm_days(uint8_t slot, size_t days) {
  if (!this->is_configured_(slot) || days >= ALARM_DAYS_COUNT)
    return;
  this->settings_.alarms[slot].days = static_cast<uint8_t>(days);
  this->alarm_changed_(slot);
}

void SmartShakerHub::set_alarm_strength(uint8_t slot, float strength) {
  auto value = static_cast<uint8_t>(lroundf(strength));
  if (!this->is_configured_(slot) || value < protocol::STRENGTH_MIN || value > protocol::STRENGTH_MAX)
    return;
  this->settings_.alarms[slot].strength = value;
  this->alarm_changed_(slot);
}

void SmartShakerHub::alarm_changed_(uint8_t slot) {
  this->settings_.alarms[slot].written = false;
  this->settings_pref_.save(&this->settings_);
  this->publish_alarm_(slot);
  if (this->is_ready_())
    this->write_alarm_(slot);
}

void SmartShakerHub::write_alarm_(uint8_t slot) {
  const AlarmSetting &setting = this->settings_.alarms[slot];
  // The LED is left off: nobody has asked for a light at the bed.
  const protocol::Alarm alarm{slot,  setting.hour,     setting.minute, REPEAT_OF_DAYS[setting.days],
                              setting.strength, false, setting.enabled};
  uint8_t data[protocol::ALARM_SIZE];
  alarm.encode(data);
  // The update command also creates an alarm that is not there (seen on the bench: it rang on time).
  const uint8_t frame[protocol::HEADER_SIZE + protocol::ALARM_SIZE] = {
      protocol::KIND_COMMAND, protocol::COMMAND_UPDATE_ALARM, protocol::ALARM_SIZE, data[0], data[1],
      data[2],                data[3],                        data[4],              data[5], data[6]};
  this->write_(frame, sizeof(frame), slot);
}

void SmartShakerHub::sync_alarms_(uint32_t enabled_in_shaker) {
  this->alarms_synced_ = true;
  this->cancel_interval(STATUS_RETRY_INTERVAL_NAME);
  bool changed = false;
  for (uint8_t slot = 0; slot < protocol::ALARM_SLOTS; slot++) {
    const bool in_shaker = (enabled_in_shaker & (1UL << slot)) != 0;
    if (!this->is_configured_(slot)) {
      // Nothing but this hub may set the shaker's alarms.
      if (in_shaker) {
        ESP_LOGI(TAG, "[%s] Deleting alarm %u, which this hub did not set", this->parent()->address_str(), slot);
        this->send_(protocol::COMMAND_DELETE_ALARM, {slot});
      }
      continue;
    }
    AlarmSetting &setting = this->settings_.alarms[slot];
    // A one-shot alarm disables itself after ringing; writing it again would make it ring once
    // more. But only a slot the shaker really had can have rung: one that was set while the
    // shaker was out of reach is simply written now.
    if (setting.written && setting.enabled && setting.days == ALARM_DAYS_ONCE && !in_shaker) {
      ESP_LOGI(TAG, "[%s] Alarm %u rang while the hub was not listening; turning it off",
               this->parent()->address_str(), slot);
      setting.enabled = false;
      changed = true;
      this->publish_alarm_(slot);
    }
    this->write_alarm_(slot);
  }
  if (changed)
    this->settings_pref_.save(&this->settings_);
}

// ---------------------------------------------------------------------------
// Reports
// ---------------------------------------------------------------------------

void SmartShakerHub::handle_report_(const uint8_t *frame, uint16_t length) {
  char hex[format_hex_pretty_size(protocol::MAX_FRAME)];
  ESP_LOGD(TAG, "FFD2 <- %s", format_hex_pretty_to(hex, frame, std::min<size_t>(length, protocol::MAX_FRAME), ' '));
  if (length < protocol::HEADER_SIZE || frame[0] != protocol::KIND_REPORT ||
      frame[2] != length - protocol::HEADER_SIZE) {
    ESP_LOGW(TAG, "[%s] Not a report frame (%u bytes)", this->parent()->address_str(), length);
    return;
  }
  const uint8_t *data = frame + protocol::HEADER_SIZE;
  const uint8_t data_length = frame[2];
  switch (frame[1]) {
    case protocol::REPORT_ALARM_SWITCH: {
      if (data_length != 1)
        break;
      this->publish_alarms_silenced_(data[0] == 0);
      return;
    }
    case protocol::REPORT_POWER_STATE: {
      if (data_length != 1)
        break;
      this->publish_power_state_(data[0]);
      return;
    }
    case protocol::REPORT_ALARM_RINGING: {
      if (data_length != 3)
        break;
      ESP_LOGI(TAG, "[%s] Alarm %u (%02u:%02u) is ringing", this->parent()->address_str(), data[0], data[2],
               data[1]);
      this->ringing_slot_ = data[0];
      this->trigger_alarm_event_(ALARM_EVENT_RINGING);
      return;
    }
    case protocol::REPORT_ALARM_HANDLED: {
      if (data_length != 1)
        break;
      if (data[0] == 0) {
        this->trigger_alarm_event_(ALARM_EVENT_SNOOZED);
        return;
      }
      this->trigger_alarm_event_(ALARM_EVENT_ENDED);
      // A one-shot alarm has disabled itself in the shaker; the table follows.
      if (this->is_configured_(this->ringing_slot_)) {
        AlarmSetting &setting = this->settings_.alarms[this->ringing_slot_];
        if (setting.enabled && setting.days == ALARM_DAYS_ONCE) {
          setting.enabled = false;
          this->settings_pref_.save(&this->settings_);
          this->publish_alarm_(this->ringing_slot_);
        }
      }
      this->ringing_slot_ = protocol::ALARM_SLOTS;
      return;
    }
    case protocol::REPORT_STATUS: {
      if (data_length != 3)
        break;
      uint32_t status = encode_uint24(data[2], data[1], data[0]);
      ESP_LOGD(TAG, "[%s] Status 0x%06" PRIx32 ": enabled alarms 0x%05" PRIx32 ", alarm switch %s",
               this->parent()->address_str(), status, status & protocol::STATUS_ENABLED_ALARMS_MASK,
               ONOFF((status & protocol::STATUS_ALARM_SWITCH_ON) != 0));
      this->publish_alarms_silenced_((status & protocol::STATUS_ALARM_SWITCH_ON) == 0);
      this->publish_power_state_((status >> protocol::STATUS_POWER_STATE_SHIFT) & protocol::STATUS_POWER_STATE_MASK);
      if (!this->alarms_synced_)
        this->sync_alarms_(status & protocol::STATUS_ENABLED_ALARMS_MASK);
      return;
    }
    default:
      ESP_LOGD(TAG, "[%s] Report 0x%02x is not known", this->parent()->address_str(), frame[1]);
      return;
  }
  ESP_LOGW(TAG, "[%s] Report 0x%02x with %u data bytes is not what was captured", this->parent()->address_str(),
           frame[1], data_length);
}

// ---------------------------------------------------------------------------
// Entities
// ---------------------------------------------------------------------------

void SmartShakerHub::save_settings_() {
  this->settings_pref_.save(&this->settings_);
  this->publish_settings_();
}

void SmartShakerHub::publish_settings_() {
#ifdef USE_NUMBER
  if (this->vibration_strength_number_ != nullptr)
    this->vibration_strength_number_->publish_state(this->settings_.vibration_strength);
  if (this->vibration_duration_number_ != nullptr)
    this->vibration_duration_number_->publish_state(this->settings_.vibration_duration);
  if (this->snooze_interval_number_ != nullptr)
    this->snooze_interval_number_->publish_state(this->settings_.snooze_interval);
#endif
}

void SmartShakerHub::publish_alarm_(uint8_t slot) {
  const AlarmSetting &setting = this->settings_.alarms[slot];
#ifdef USE_SWITCH
  if (this->alarm_switches_[slot] != nullptr)
    this->alarm_switches_[slot]->publish_state(setting.enabled);
#endif
#ifdef USE_NUMBER
  if (this->alarm_strength_numbers_[slot] != nullptr)
    this->alarm_strength_numbers_[slot]->publish_state(setting.strength);
#endif
#ifdef USE_SELECT
  if (this->alarm_days_selects_[slot] != nullptr)
    this->alarm_days_selects_[slot]->publish_state(static_cast<size_t>(setting.days));
#endif
#ifdef USE_DATETIME_TIME
  if (this->alarm_times_[slot] != nullptr)
    this->alarm_times_[slot]->publish(setting.hour, setting.minute);
#endif
}

void SmartShakerHub::publish_alarms_silenced_(bool silenced) {
#ifdef USE_BINARY_SENSOR
  if (this->alarms_silenced_binary_sensor_ != nullptr)
    this->alarms_silenced_binary_sensor_->publish_state(silenced);
#endif
}

void SmartShakerHub::publish_power_state_(uint8_t power_state) {
  if (power_state > protocol::POWER_STATE_CHARGED) {
    ESP_LOGW(TAG, "[%s] Power state %u is not known", this->parent()->address_str(), power_state);
    return;
  }
#ifdef USE_BINARY_SENSOR
  if (this->power_binary_sensor_ != nullptr)
    this->power_binary_sensor_->publish_state(power_state != protocol::POWER_STATE_BATTERY);
  if (this->charging_binary_sensor_ != nullptr)
    this->charging_binary_sensor_->publish_state(power_state == protocol::POWER_STATE_CHARGING);
#endif
}

void SmartShakerHub::trigger_alarm_event_(const char *type) {
#ifdef USE_EVENT
  if (this->alarm_event_ != nullptr)
    this->alarm_event_->trigger(type);
#endif
}

void SmartShakerHub::set_connected_(bool connected) {
#ifdef USE_BINARY_SENSOR
  if (this->connected_binary_sensor_ != nullptr)
    this->connected_binary_sensor_->publish_state(connected);
#endif
}

#ifdef USE_DATETIME_TIME
void AlarmTime::publish(uint8_t hour, uint8_t minute) {
  this->hour_ = hour;
  this->minute_ = minute;
  this->second_ = 0;
  this->publish_state();
}

void AlarmTime::control(const datetime::TimeCall &call) {
  this->parent_->set_alarm_time(this->slot_, call.get_hour().value_or(this->hour_),
                                call.get_minute().value_or(this->minute_));
}
#endif

}  // namespace esphome::iluv_smartshaker

#endif  // USE_ESP32
