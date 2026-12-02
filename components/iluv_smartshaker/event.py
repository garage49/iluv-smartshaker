"""Events of the SmartShaker hub.

    event:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        alarm:
          name: Alarm              # ringing, snoozed, ended
"""

import esphome.codegen as cg
from esphome.components import event
import esphome.config_validation as cv
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA

DEPENDENCIES = ["iluv_smartshaker"]

CONF_ALARM = "alarm"

# As iluv_smartshaker.cpp triggers them.
ALARM_EVENT_TYPES = ["ringing", "snoozed", "ended"]

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Required(CONF_ALARM): event.event_schema(icon="mdi:alarm-bell"),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    var = await event.new_event(config[CONF_ALARM], event_types=ALARM_EVENT_TYPES)
    cg.add(hub.set_alarm_event(var))
