"""The protocol against the frames captured from the vendor app. No radio.

Every expected byte string below was written by the app to a real shaker, or
sent by the shaker (docs/protocol.md lists them with what was done).
"""

from datetime import datetime

import pytest

from smartshaker_ble import protocol as P


def frame(text: str) -> bytes:
    return bytes.fromhex(text)


def test_uuid16_expands_to_the_bluetooth_base_uuid():
    assert P.SERVICE_FFD0 == "0000ffd0-0000-1000-8000-00805f9b34fb"
    assert P.CHAR_FFD1_INPUT == "0000ffd1-0000-1000-8000-00805f9b34fb"


# -- frames -----------------------------------------------------------------

def test_decode_splits_kind_opcode_and_data():
    assert P.decode(frame("02 14 03 00 00 50")) == P.Frame(P.Kind.REPORT, P.Report.STATUS, frame("00 00 50"))
    assert P.decode(frame("01 13 00")) == P.Frame(P.Kind.COMMAND, P.Command.GET_STATUS, b"")


@pytest.mark.parametrize("text", ["", "01 13", "01 07 01", "01 07 01 04 00"])
def test_decode_rejects_bytes_whose_length_does_not_fit(text):
    with pytest.raises(P.FrameError):
        P.decode(frame(text))


def test_a_frame_must_fit_one_write():
    assert len(P.command(P.Command.SET_PHONE_ALERTS, bytes(P.MAX_DATA))) == 20
    with pytest.raises(P.FrameError):
        P.command(P.Command.SET_PHONE_ALERTS, bytes(P.MAX_DATA + 1))


# -- commands, as the app sent them -------------------------------------------

def test_set_time_sends_the_local_wall_clock_time():
    assert P.set_time(datetime(2026, 12, 1, 19, 55, 4)) == frame("01 01 04 18 26 0f 6b")
    assert P.set_time(datetime(2026, 12, 1, 20, 14, 17)) == frame("01 01 04 99 2a 0f 6b")


def test_set_time_refuses_a_time_with_a_timezone():
    from datetime import timezone
    with pytest.raises(ValueError):
        P.set_time(datetime(2026, 12, 1, 19, 55, 4, tzinfo=timezone.utc))


@pytest.mark.parametrize("region, text", [
    (P.Dst.NONE, "01 02 01 00"), (P.Dst.US, "01 02 01 01"), (P.Dst.UK, "01 02 01 02"),
    (P.Dst.EU, "01 02 01 03"), (P.Dst.AUS, "01 02 01 04"), (P.Dst.NZ, "01 02 01 05"),
])
def test_set_dst(region, text):
    assert P.set_dst(region) == frame(text)


def test_settings():
    assert P.set_snooze_interval(9) == frame("01 04 01 09")
    assert P.set_snooze_interval(7) == frame("01 04 01 07")
    assert P.set_led_alert(False) == frame("01 05 01 00")
    assert P.set_led_alert(True) == frame("01 05 01 02")
    assert P.set_alert_strength(5) == frame("01 06 01 04")
    assert P.set_alert_strength(3) == frame("01 06 01 02")
    assert P.set_alert_duration(4) == frame("01 15 01 00")
    assert P.set_alert_duration(8) == frame("01 15 01 01")
    assert P.get_status() == frame("01 13 00")


def test_vibrate():
    assert P.vibrate(5) == frame("01 07 01 04")
    assert P.vibrate(3) == frame("01 07 01 02")


@pytest.mark.parametrize("build, value", [
    (P.vibrate, 0), (P.vibrate, 6), (P.set_alert_strength, 6),
    (P.set_alert_duration, 5), (P.set_snooze_interval, 0), (P.delete_alarm, 20),
])
def test_values_out_of_range_are_refused(build, value):
    with pytest.raises(ValueError):
        build(value)


def test_set_phone_alerts():
    assert P.set_phone_alerts(calls=True, apps=0x7FFFFFFF) == frame("01 10 05 01 ff ff ff 7f")
    assert P.set_phone_alerts(calls=False, apps=0x7FFFFFFF) == frame("01 10 05 00 ff ff ff 7f")
    assert P.set_phone_alerts(calls=True, apps=0x79C38000) == frame("01 10 05 01 00 80 c3 79")


def test_alarms():
    morning = P.Alarm(index=0, hour=6, minute=37)
    assert P.add_alarm(morning) == frame("01 0a 07 00 01 02 04 25 06 00")

    monday = P.weekday_mask([P.Weekday.MON])
    both = P.weekday_mask([P.Weekday.MON, P.Weekday.WED])
    assert P.update_alarm(P.Alarm(0, 6, 37, repeat=monday)) == frame("01 0b 07 00 01 02 04 25 06 02")
    assert P.update_alarm(P.Alarm(0, 6, 37, repeat=both)) == frame("01 0b 07 00 01 02 04 25 06 0a")
    assert P.update_alarm(P.Alarm(0, 6, 37, strength=2, repeat=both)) == frame("01 0b 07 00 01 02 01 25 06 0a")
    assert (P.update_alarm(P.Alarm(0, 6, 37, strength=2, led=False, repeat=both))
            == frame("01 0b 07 00 01 00 01 25 06 0a"))
    evening = P.Alarm(0, 21, 15, strength=2, led=False, repeat=both)
    assert P.update_alarm(evening) == frame("01 0b 07 00 01 00 01 0f 15 0a")
    assert (P.update_alarm(P.Alarm(0, 21, 15, strength=2, led=False, enabled=False, repeat=both))
            == frame("01 0b 07 00 00 00 01 0f 15 0a"))

    assert P.add_alarm(P.Alarm(index=1, hour=7, minute=5)) == frame("01 0a 07 01 01 02 04 05 07 00")
    assert P.delete_alarm(0) == frame("01 0c 01 00")
    assert P.delete_alarm(1) == frame("01 0c 01 01")
    assert P.delete_all_alarms() == frame("01 0d 00")


def test_an_alarm_survives_encoding_and_decoding():
    alarm = P.Alarm(index=3, hour=21, minute=15, strength=2, led=False, enabled=False, repeat=0x0A)
    assert P.Alarm.decode(alarm.encode()) == alarm


@pytest.mark.parametrize("fields", [
    dict(index=20, hour=6, minute=0), dict(index=0, hour=24, minute=0),
    dict(index=0, hour=6, minute=60), dict(index=0, hour=6, minute=0, strength=0),
    dict(index=0, hour=6, minute=0, repeat=0x80),
])
def test_an_alarm_out_of_range_is_refused(fields):
    with pytest.raises(ValueError):
        P.Alarm(**fields).encode()


# -- reports, as the shaker sent them ------------------------------------------

@pytest.mark.parametrize("text, enabled_alarms, switch_on, power", [
    ("00 00 50", 0x00, True, P.PowerState.CHARGING),     # no alarm
    ("01 00 50", 0x01, True, P.PowerState.CHARGING),     # alarm 0 snoozing
    ("00 00 10", 0x00, False, P.PowerState.CHARGING),    # the switch was moved to off
    ("02 00 60", 0x02, True, P.PowerState.CHARGED),      # alarm 1 waiting
    ("23 00 60", 0x23, True, P.PowerState.CHARGED),      # alarms 0, 1 and 5
    ("a1 00 40", 0xA1, True, P.PowerState.BATTERY),      # alarms 0, 5 and 7, USB pulled
    ("00 00 00", 0x00, False, P.PowerState.BATTERY),
])
def test_status(text, enabled_alarms, switch_on, power):
    status = P.Status.decode(frame(text))
    assert (status.enabled_alarms, status.alarm_switch_on, status.power_state) == (
        enabled_alarms, switch_on, power)


@pytest.mark.parametrize("text, words", [
    ("01 07 01 04", "vibrate at strength 5"),
    ("01 01 04 18 26 0f 6b", "set time 2026-12-01 19:55:04 (local)"),
    ("01 02 01 05", "set DST NZ"),
    ("01 15 01 01", "set alert duration 8 s"),
    ("01 06 01 02", "set alert strength 3"),
    ("01 0b 07 00 01 00 01 0f 15 0a",
     "update alarm 0: 21:15 Mon,Wed, strength 2, LED off, enabled"),
    ("01 0a 07 01 01 02 04 05 07 00", "add alarm 1: 07:05 once, strength 5, LED on, enabled"),
    ("01 0c 01 01", "delete alarm 1"),
    ("01 0d 00", "delete all alarms"),
    ("01 0e 00", "command 0x0e (unknown) "),
    ("02 09 03 00 0e 14", "alarm 0 (20:14) is ringing"),
    ("02 08 01 00", "ringing alarm snoozed (0)"),
    ("02 08 01 01", "ringing alarm ended (1)"),
    ("02 03 01 00", "alarm switch off"),
    ("02 12 01 00", "power state battery"),
    ("02 12 01 02", "power state charged"),
    ("02 11 01 02", "report 0x11 (unknown) 02"),
    ("02 14 03 02 00 60", "status: enabled alarms 0x00002, alarm switch on, power charged"),
    ("02 14", "not a frame: 2 bytes: shorter than a frame header"),
])
def test_describe_puts_a_captured_frame_into_words(text, words):
    assert P.describe(frame(text)) == words


def test_describe_reports_data_it_cannot_read():
    assert P.describe(frame("01 02 01 09")).startswith("opcode 0x02 with unexpected data 09")
