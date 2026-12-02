"""Buttons of the SmartShaker hub.

    button:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        pulse:
          name: Pulse              # one pulse of about 1.2 s, at the vibration strength
        vibrate:
          name: Vibrate            # pulses for the vibration duration
        stop_vibration:
          name: Stop vibration
"""

import esphome.codegen as cg
from esphome.components import button
import esphome.config_validation as cv
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA

DEPENDENCIES = ["iluv_smartshaker"]

CONF_PULSE = "pulse"
CONF_VIBRATE = "vibrate"
CONF_STOP_VIBRATION = "stop_vibration"

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Optional(CONF_PULSE): button.button_schema(
            button.ApplyButton,
            icon="mdi:vibrate",
        ),
        cv.Optional(CONF_VIBRATE): button.button_schema(
            button.ApplyButton,
            icon="mdi:vibrate",
        ),
        cv.Optional(CONF_STOP_VIBRATION): button.button_schema(
            button.ApplyButton,
            icon="mdi:vibrate-off",
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    buttons = button.sub_buttons(config, parent=hub)
    await buttons(CONF_PULSE, None, apply="pulse()")
    await buttons(CONF_VIBRATE, None, apply="vibrate()")
    await buttons(CONF_STOP_VIBRATION, None, apply="stop_vibration()")
