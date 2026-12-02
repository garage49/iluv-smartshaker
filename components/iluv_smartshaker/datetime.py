"""Time entities of the SmartShaker hub: when each alarm rings.

    datetime:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        alarm_times:               # one per alarm slot, in slot order
          - name: Alarm 1 time
          - name: Alarm 2 time
"""

import esphome.codegen as cg
from esphome.components import datetime
import esphome.config_validation as cv
from esphome.types import ConfigType

from . import (
    CONF_ILUV_SMARTSHAKER_ID,
    SMARTSHAKER_CLIENT_SCHEMA,
    alarm_slots,
    iluv_smartshaker_ns,
)

DEPENDENCIES = ["iluv_smartshaker"]

CONF_ALARM_TIMES = "alarm_times"

AlarmTime = iluv_smartshaker_ns.class_("AlarmTime", datetime.TimeEntity)

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Required(CONF_ALARM_TIMES): alarm_slots(
            datetime.time_schema(AlarmTime).extend(
                {cv.Optional("icon", default="mdi:clock-outline"): cv.icon}
            )
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    for slot, conf in enumerate(config[CONF_ALARM_TIMES]):
        var = await datetime.new_datetime(conf)
        await cg.register_parented(var, hub)
        cg.add(var.set_slot(slot))
        cg.add(hub.set_alarm_time_entity(slot, var))
