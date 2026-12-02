"""Numbers of the SmartShaker hub. The hub keeps them and restores them after a restart.

    number:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        vibration_strength:
          name: Vibration strength       # 1..5, of the Pulse and Vibrate buttons
        vibration_duration:
          name: Vibration duration       # 1..60 s, of the Vibrate button
        snooze_interval:
          name: Snooze interval          # minutes; lives in the shaker, written at every connection
        alarm_strengths:                 # one per alarm slot, in slot order
          - name: Alarm 1 strength
          - name: Alarm 2 strength
"""

from functools import partial

import esphome.codegen as cg
from esphome.components import number
import esphome.config_validation as cv
from esphome.const import ENTITY_CATEGORY_CONFIG, UNIT_MINUTE, UNIT_SECOND
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA, alarm_slots

DEPENDENCIES = ["iluv_smartshaker"]

CONF_VIBRATION_STRENGTH = "vibration_strength"
CONF_VIBRATION_DURATION = "vibration_duration"
CONF_SNOOZE_INTERVAL = "snooze_interval"
CONF_ALARM_STRENGTHS = "alarm_strengths"

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Optional(CONF_VIBRATION_STRENGTH): number.number_schema(
            number.ApplyNumber,
            entity_category=ENTITY_CATEGORY_CONFIG,
            icon="mdi:vibrate",
        ),
        cv.Optional(CONF_VIBRATION_DURATION): number.number_schema(
            number.ApplyNumber,
            unit_of_measurement=UNIT_SECOND,
            entity_category=ENTITY_CATEGORY_CONFIG,
            icon="mdi:timer-outline",
        ),
        cv.Optional(CONF_SNOOZE_INTERVAL): number.number_schema(
            number.ApplyNumber,
            unit_of_measurement=UNIT_MINUTE,
            entity_category=ENTITY_CATEGORY_CONFIG,
            icon="mdi:alarm-snooze",
        ),
        cv.Optional(CONF_ALARM_STRENGTHS): alarm_slots(
            number.number_schema(number.ApplyNumber, icon="mdi:vibrate")
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    numbers = number.sub_numbers(config, parent=hub)
    # The hub publishes the value it accepted, so an out-of-range value never shows.
    await numbers(
        CONF_VIBRATION_STRENGTH,
        hub.set_vibration_strength_number,
        min_value=1,
        max_value=5,
        step=1,
        apply="set_vibration_strength(value)",
    )
    await numbers(
        CONF_VIBRATION_DURATION,
        hub.set_vibration_duration_number,
        min_value=1,
        max_value=60,
        step=1,
        apply="set_vibration_duration(value)",
    )
    await numbers(
        CONF_SNOOZE_INTERVAL,
        hub.set_snooze_interval_number,
        min_value=1,
        max_value=60,
        step=1,
        apply="set_snooze_interval(value)",
    )
    for slot, conf in enumerate(config.get(CONF_ALARM_STRENGTHS, [])):
        await numbers.create(
            conf,
            partial(hub.set_alarm_strength_number, slot),
            min_value=1,
            max_value=5,
            step=1,
            apply=f"set_alarm_strength({slot}, value)",
        )
