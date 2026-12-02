"""iLuv SmartShaker 3: the BLE application protocol, bytes only.

No bleak here. docs/protocol.md is the specification and holds the captured
frames this module was written from; where that document says "추정"
(inferred), the comment here says INFERRED.

A frame is

    [kind][opcode][length][data ...]

with kind 01 for a command the central writes to FFD1 and 02 for a report the
shaker notifies on FFD2. There is no checksum. Integers are little-endian.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Iterable

# --------------------------------------------------------------------------
# GATT identifiers
# --------------------------------------------------------------------------

_BASE_UUID_SUFFIX = "-0000-1000-8000-00805f9b34fb"


def uuid16(short: int) -> str:
    """Expand a 16-bit UUID to its 128-bit string."""
    return f"0000{short:04x}{_BASE_UUID_SUFFIX}"


SERVICE_FFD0 = uuid16(0xFFD0)
CHAR_FFD1_INPUT = uuid16(0xFFD1)    # central -> shaker: write, write without response
CHAR_FFD2_OUTPUT = uuid16(0xFFD2)   # shaker -> central: notify; its CCCD demands an encrypted link

SERVICE_BATTERY = uuid16(0x180F)
CHAR_BATTERY_LEVEL = uuid16(0x2A19)
SERVICE_DEVICE_INFO = uuid16(0x180A)
CHAR_SOFTWARE_REVISION = uuid16(0x2A28)

# Nordic buttonless DFU. Writing 01 here reboots the shaker into its bootloader.
CHAR_DFU_BUTTONLESS = "8ec90003-f315-4f60-9fb8-838830daea50"

ADVERTISED_NAME = "SmartShaker3"

# --------------------------------------------------------------------------
# Frames
# --------------------------------------------------------------------------


class Kind(IntEnum):
    COMMAND = 0x01   # central -> shaker, on FFD1
    REPORT = 0x02    # shaker -> central, on FFD2


class Command(IntEnum):
    SET_TIME = 0x01
    SET_DST = 0x02
    SET_SNOOZE_INTERVAL = 0x04
    SET_LED_ALERT = 0x05
    SET_ALERT_STRENGTH = 0x06     # for the phone notifications the shaker reads from an iPhone
    VIBRATE = 0x07                # one pulse of about 1.2 s; pulses queue
    ADD_ALARM = 0x0A              # the shaker treats ADD and UPDATE alike:
    UPDATE_ALARM = 0x0B           # either one creates the alarm or overwrites it
    DELETE_ALARM = 0x0C
    DELETE_ALL_ALARMS = 0x0D
    SET_PHONE_ALERTS = 0x10
    GET_STATUS = 0x13
    SET_ALERT_DURATION = 0x15     # for phone notifications, as 0x06; VIBRATE ignores it


class Report(IntEnum):
    ALARM_SWITCH = 0x03      # the shaker's alarm on/off switch was moved
    ALARM_HANDLED = 0x08     # the ringing alarm was snoozed (0) or ended (1)
    ALARM_RINGING = 0x09     # an alarm started to ring
    POWER_STATE = 0x12       # USB power was plugged or pulled, or charging finished
    STATUS = 0x14            # answer to GET_STATUS, also sent unasked


class FrameError(ValueError):
    """The bytes are not a frame of this protocol."""


@dataclass(frozen=True)
class Frame:
    kind: int
    opcode: int
    data: bytes

    def encode(self) -> bytes:
        if len(self.data) > MAX_DATA:
            raise FrameError(f"{len(self.data)} data bytes do not fit one write (max {MAX_DATA})")
        return bytes([self.kind, self.opcode, len(self.data)]) + self.data


# ATT MTU is 23, so a value holds 20 bytes: 3 of header and 17 of data.
MAX_DATA = 17


def decode(frame: bytes) -> Frame:
    if len(frame) < 3:
        raise FrameError(f"{len(frame)} bytes: shorter than a frame header")
    kind, opcode, length = frame[0], frame[1], frame[2]
    if len(frame) != 3 + length:
        raise FrameError(f"length byte says {length} data bytes, the frame carries {len(frame) - 3}")
    return Frame(kind, opcode, bytes(frame[3:]))


def command(opcode: Command, data: bytes = b"") -> bytes:
    return Frame(Kind.COMMAND, opcode, data).encode()


# --------------------------------------------------------------------------
# Values
# --------------------------------------------------------------------------

STRENGTH_LEVELS = range(1, 6)              # the app's slider: 1..5, sent as level - 1
ALERT_DURATIONS = (4, 8, 12, 16, 20)       # seconds; sent as the index. 4 and 8 observed, the rest INFERRED
VIBRATE_PULSE_SECONDS = 1.2                # ten VIBRATE commands sent at once played for 12.3 s
ALARM_SLOTS = range(20)                    # the shaker takes slot 19 and ignores 20 and beyond
LED_OFF, LED_ON = 0, 2                     # 1 was never seen


class PowerState(IntEnum):
    BATTERY = 0      # no USB power
    CHARGING = 1
    CHARGED = 2


class Dst(IntEnum):
    NONE = 0
    US = 1
    UK = 2
    EU = 3
    AUS = 4
    NZ = 5


class Weekday(IntEnum):
    """Bit positions of the repeat mask."""
    SUN = 0
    MON = 1
    TUE = 2
    WED = 3
    THU = 4
    FRI = 5
    SAT = 6


def weekday_mask(days: Iterable[Weekday]) -> int:
    mask = 0
    for day in days:
        mask |= 1 << day
    return mask


def _strength(level: int) -> int:
    if level not in STRENGTH_LEVELS:
        raise ValueError(f"vibration strength {level} is not 1..5")
    return level - 1


@dataclass(frozen=True)
class Alarm:
    index: int                 # slot; the numbers of the other alarms do not move when one is deleted
    hour: int                  # 0..23
    minute: int
    strength: int = 5          # 1..5
    led: bool = True
    enabled: bool = True
    repeat: int = 0            # weekday mask; 0 rings once

    def encode(self) -> bytes:
        if self.index not in ALARM_SLOTS:
            raise ValueError(f"alarm index {self.index} is not 0..{ALARM_SLOTS[-1]}")
        if not (0 <= self.hour <= 23 and 0 <= self.minute <= 59):
            raise ValueError(f"{self.hour}:{self.minute} is not a time of day")
        if not 0 <= self.repeat <= 0x7F:
            raise ValueError(f"repeat mask 0x{self.repeat:x} has bits beyond Saturday")
        return bytes([self.index, int(self.enabled), LED_ON if self.led else LED_OFF,
                      _strength(self.strength), self.minute, self.hour, self.repeat])

    @classmethod
    def decode(cls, data: bytes) -> "Alarm":
        if len(data) != 7:
            raise FrameError(f"an alarm is 7 bytes, not {len(data)}")
        index, enabled, led, strength, minute, hour, repeat = data
        return cls(index=index, hour=hour, minute=minute, strength=strength + 1,
                   led=led != LED_OFF, enabled=bool(enabled), repeat=repeat)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1)


def set_time(local: datetime) -> bytes:
    """`local` is the wall-clock time where the shaker is, without a timezone."""
    if local.tzinfo is not None:
        raise ValueError("pass the local wall-clock time as a naive datetime")
    seconds = int((local - _EPOCH).total_seconds())
    return command(Command.SET_TIME, seconds.to_bytes(4, "little"))


def set_dst(region: Dst) -> bytes:
    return command(Command.SET_DST, bytes([region]))


def set_snooze_interval(minutes: int) -> bytes:
    if not 1 <= minutes <= 255:
        raise ValueError(f"snooze interval {minutes} does not fit one byte")
    return command(Command.SET_SNOOZE_INTERVAL, bytes([minutes]))


def set_led_alert(on: bool) -> bytes:
    return command(Command.SET_LED_ALERT, bytes([LED_ON if on else LED_OFF]))


def set_alert_strength(level: int) -> bytes:
    """Strength of the vibration for a phone notification."""
    return command(Command.SET_ALERT_STRENGTH, bytes([_strength(level)]))


def vibrate(level: int) -> bytes:
    """One pulse of about VIBRATE_PULSE_SECONDS. The shaker queues the commands it
    gets during a pulse and plays them one after the other."""
    return command(Command.VIBRATE, bytes([_strength(level)]))


def set_alert_duration(seconds: int) -> bytes:
    """Length of the vibration for a phone notification. VIBRATE ignores it."""
    if seconds not in ALERT_DURATIONS:
        raise ValueError(f"alert duration {seconds} is not one of {ALERT_DURATIONS}")
    return command(Command.SET_ALERT_DURATION, bytes([ALERT_DURATIONS.index(seconds)]))


def add_alarm(alarm: Alarm) -> bytes:
    return command(Command.ADD_ALARM, alarm.encode())


def update_alarm(alarm: Alarm) -> bytes:
    return command(Command.UPDATE_ALARM, alarm.encode())


def delete_alarm(index: int) -> bytes:
    if index not in ALARM_SLOTS:
        raise ValueError(f"alarm index {index} is not 0..{ALARM_SLOTS[-1]}")
    return command(Command.DELETE_ALARM, bytes([index]))


def delete_all_alarms() -> bytes:
    return command(Command.DELETE_ALL_ALARMS)


def set_phone_alerts(calls: bool, apps: int) -> bytes:
    """Which phone notifications make the shaker vibrate. It reads them from an
    iPhone's notification service, so this does nothing with another central."""
    if not 0 <= apps < 1 << 32:
        raise ValueError("the app mask is 32 bits")
    return command(Command.SET_PHONE_ALERTS, bytes([int(calls)]) + apps.to_bytes(4, "little"))


def get_status() -> bytes:
    return command(Command.GET_STATUS)


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Status:
    raw: int                 # the 24-bit value

    @property
    def enabled_alarms(self) -> int:
        """Bits 0..19: bit n is set while alarm n exists and is enabled."""
        return self.raw & 0x0FFFFF

    @property
    def power_state(self) -> PowerState:
        return PowerState((self.raw >> 20) & 0x3)

    @property
    def alarm_switch_on(self) -> bool:
        return bool(self.raw & (1 << 22))

    @classmethod
    def decode(cls, data: bytes) -> "Status":
        if len(data) != 3:
            raise FrameError(f"a status is 3 bytes, not {len(data)}")
        return cls(int.from_bytes(data, "little"))


def describe(frame: bytes) -> str:
    """One line of plain words for a frame of either direction."""
    try:
        f = decode(frame)
    except FrameError as exc:
        return f"not a frame: {exc}"
    d = f.data
    try:
        if f.kind == Kind.COMMAND:
            if f.opcode == Command.SET_TIME:
                local = _EPOCH + timedelta(seconds=int.from_bytes(d, "little"))
                return f"set time {local:%Y-%m-%d %H:%M:%S} (local)"
            if f.opcode == Command.SET_DST:
                return f"set DST {Dst(d[0]).name}"
            if f.opcode == Command.SET_SNOOZE_INTERVAL:
                return f"set snooze interval {d[0]} min"
            if f.opcode == Command.SET_LED_ALERT:
                return f"set LED alert {'off' if d[0] == LED_OFF else 'on'} ({d[0]})"
            if f.opcode == Command.SET_ALERT_STRENGTH:
                return f"set alert strength {d[0] + 1}"
            if f.opcode == Command.VIBRATE:
                return f"vibrate at strength {d[0] + 1}"
            if f.opcode == Command.SET_ALERT_DURATION:
                return f"set alert duration {ALERT_DURATIONS[d[0]]} s"
            if f.opcode in (Command.ADD_ALARM, Command.UPDATE_ALARM):
                verb = "add" if f.opcode == Command.ADD_ALARM else "update"
                return f"{verb} {_alarm_words(Alarm.decode(d))}"
            if f.opcode == Command.DELETE_ALARM:
                return f"delete alarm {d[0]}"
            if f.opcode == Command.DELETE_ALL_ALARMS:
                return "delete all alarms"
            if f.opcode == Command.SET_PHONE_ALERTS:
                return f"set phone alerts: calls {'on' if d[0] else 'off'}, apps 0x{int.from_bytes(d[1:5], 'little'):08x}"
            if f.opcode == Command.GET_STATUS:
                return "get status"
            return f"command 0x{f.opcode:02x} (unknown) {hexdump(d)}"
        if f.kind == Kind.REPORT:
            if f.opcode == Report.ALARM_SWITCH:
                return f"alarm switch {'on' if d[0] else 'off'}"
            if f.opcode == Report.ALARM_HANDLED:
                return f"ringing alarm {'ended' if d[0] else 'snoozed'} ({d[0]})"
            if f.opcode == Report.ALARM_RINGING:
                return f"alarm {d[0]} ({d[2]:02d}:{d[1]:02d}) is ringing"
            if f.opcode == Report.POWER_STATE:
                return f"power state {PowerState(d[0]).name.lower()}"
            if f.opcode == Report.STATUS:
                status = Status.decode(d)
                return (f"status: enabled alarms 0x{status.enabled_alarms:05x}, "
                        f"alarm switch {'on' if status.alarm_switch_on else 'off'}, "
                        f"power {status.power_state.name.lower()}")
            return f"report 0x{f.opcode:02x} (unknown) {hexdump(d)}"
        return f"kind 0x{f.kind:02x} (unknown) opcode 0x{f.opcode:02x} {hexdump(d)}"
    except (IndexError, ValueError) as exc:
        return f"opcode 0x{f.opcode:02x} with unexpected data {hexdump(d)}: {exc}"


def _alarm_words(alarm: Alarm) -> str:
    days = ",".join(day.name.capitalize() for day in Weekday if alarm.repeat & (1 << day)) or "once"
    return (f"alarm {alarm.index}: {alarm.hour:02d}:{alarm.minute:02d} {days}, strength {alarm.strength}, "
            f"LED {'on' if alarm.led else 'off'}, {'enabled' if alarm.enabled else 'disabled'}")


def hexdump(data: Iterable[int], sep: str = " ") -> str:
    return sep.join(f"{b:02x}" for b in bytes(data))
