"""Switches of the SmartShaker hub: whether each alarm is on.

    switch:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        alarms:                    # one per alarm slot, in slot order
          - name: Alarm 1
          - name: Alarm 2
"""

from functools import partial

import esphome.codegen as cg
from esphome.components import switch
import esphome.config_validation as cv
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA, alarm_slots

DEPENDENCIES = ["iluv_smartshaker"]

CONF_ALARMS = "alarms"

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Required(CONF_ALARMS): alarm_slots(
            switch.switch_schema(switch.ApplySwitch, icon="mdi:alarm")
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    switches = switch.sub_switches(config, parent=hub)
    for slot, conf in enumerate(config[CONF_ALARMS]):
        await switches.create(
            conf,
            partial(hub.set_alarm_switch, slot),
            apply=f"set_alarm_enabled({slot}, state)",
        )
