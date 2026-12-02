"""Selects of the SmartShaker hub: on which days each alarm rings.

    select:
      - platform: iluv_smartshaker
        iluv_smartshaker_id: shaker
        alarm_days:                # one per alarm slot, in slot order
          - name: Alarm 1 days
          - name: Alarm 2 days

"Once" rings at the next time of day the alarm is set for, then the alarm turns off.
"""

from functools import partial

import esphome.codegen as cg
from esphome.components import select
import esphome.config_validation as cv
from esphome.types import ConfigType

from . import CONF_ILUV_SMARTSHAKER_ID, SMARTSHAKER_CLIENT_SCHEMA, alarm_slots

DEPENDENCIES = ["iluv_smartshaker"]

CONF_ALARM_DAYS = "alarm_days"

# In the order of the AlarmDays enum of iluv_smartshaker.h.
ALARM_DAYS_OPTIONS = ["Every day", "Weekdays", "Weekends", "Once"]

CONFIG_SCHEMA = SMARTSHAKER_CLIENT_SCHEMA.extend(
    {
        cv.Required(CONF_ALARM_DAYS): alarm_slots(
            select.select_schema(select.ApplySelect, icon="mdi:calendar-week")
        ),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_ILUV_SMARTSHAKER_ID])
    selects = select.sub_selects(config, parent=hub)
    for slot, conf in enumerate(config[CONF_ALARM_DAYS]):
        await selects.create(
            conf,
            partial(hub.set_alarm_days_select, slot),
            options=ALARM_DAYS_OPTIONS,
            apply=f"set_alarm_days({slot}, index)",
        )
