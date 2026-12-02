"""Binary sensors of the SmartShaker hub.

    binary_sensor:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        connected:
          name: Connected
        alarms_silenced:
          name: Alarms silenced
        power:
          name: Power
        charging:
          name: Charging
"""

import esphome.codegen as cg
from esphome.components import binary_sensor
import esphome.config_validation as cv
from esphome.const import (
    DEVICE_CLASS_BATTERY_CHARGING,
    DEVICE_CLASS_CONNECTIVITY,
    DEVICE_CLASS_PLUG,
    ENTITY_CATEGORY_DIAGNOSTIC,
)
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA

DEPENDENCIES = ["iluv_smartshaker"]

CONF_CONNECTED = "connected"
CONF_ALARMS_SILENCED = "alarms_silenced"
CONF_POWER = "power"
CONF_CHARGING = "charging"

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        # The link is up, secured, and the shaker's reports are subscribed.
        cv.Optional(CONF_CONNECTED): binary_sensor.binary_sensor_schema(
            device_class=DEVICE_CLASS_CONNECTIVITY,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
        # On while the slide switch on the shaker keeps every alarm from ringing.
        cv.Optional(CONF_ALARMS_SILENCED): binary_sensor.binary_sensor_schema(
            icon="mdi:alarm-off",
        ),
        # On while the shaker is on USB power.
        cv.Optional(CONF_POWER): binary_sensor.binary_sensor_schema(
            device_class=DEVICE_CLASS_PLUG,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
        cv.Optional(CONF_CHARGING): binary_sensor.binary_sensor_schema(
            device_class=DEVICE_CLASS_BATTERY_CHARGING,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    binary_sensors = binary_sensor.sub_binary_sensors(config)
    await binary_sensors(CONF_CONNECTED, hub.set_connected_binary_sensor)
    await binary_sensors(CONF_ALARMS_SILENCED, hub.set_alarms_silenced_binary_sensor)
    await binary_sensors(CONF_POWER, hub.set_power_binary_sensor)
    await binary_sensors(CONF_CHARGING, hub.set_charging_binary_sensor)
