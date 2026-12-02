"""iLuv SmartShaker 3: a hub on a ble_client, with platform entities under it.

    ble_client:
      - mac_address: ...
        id: shaker_client

    iluv_smartshaker:
      - id: shaker
        ble_client_id: shaker_client
        time_id: some_time          # the shaker's clock is set from it

Alarms are entities (switch, datetime, select and number platforms): the hub
keeps what they hold and writes it to the shaker at every connection. Use the
entities' own actions (switch.turn_on, datetime.time.set, ...) to change one.

Actions, all taking the hub's id:

    - iluv_smartshaker.pulse: shaker            # one pulse of about 1.2 s, at the vibration strength
    - iluv_smartshaker.vibrate:                 # pulses for this long, leaving the numbers alone
        id: shaker
        duration: 10s                           # 1..60 s
        strength: 3                             # 1..5
    - iluv_smartshaker.stop_vibration: shaker
    - iluv_smartshaker.write_frame:             # raw bytes to FFD1; for exploring the protocol on a bench
        id: shaker
        data: [0x01, 0x13, 0x00]
"""

from esphome import automation
import esphome.codegen as cg
from esphome.components import ble_client, time
import esphome.config_validation as cv
from esphome.const import CONF_DATA, CONF_DURATION, CONF_TIME_ID
from esphome.types import ConfigType

DEPENDENCIES = ["ble_client", "time"]
MULTI_CONF = True

CONF_ILUV_SMARTSHAKER_ID = "iluv_smartshaker_id"
CONF_STRENGTH = "strength"

# The shaker's alarm slots. The position of an entity in a platform's list is its slot.
ALARM_SLOTS = 20

iluv_smartshaker_ns = cg.esphome_ns.namespace("iluv_smartshaker")
SmartShakerHub = iluv_smartshaker_ns.class_(
    "SmartShakerHub", ble_client.BLEClientNode, cg.Component
)

CONFIG_SCHEMA = cv.COMPONENT_SCHEMA.extend(
    {
        cv.GenerateID(): cv.declare_id(SmartShakerHub),
        cv.Required(CONF_TIME_ID): cv.use_id(time.RealTimeClock),
    }
).extend(ble_client.BLE_CLIENT_SCHEMA)

# What every platform entity of this component extends to name its hub.
SMARTSHAKER_CLIENT_SCHEMA = cv.Schema(
    {
        cv.GenerateID(CONF_ILUV_SMARTSHAKER_ID): cv.use_id(SmartShakerHub),
    }
)


def alarm_slots(entity_schema: cv.Schema) -> cv.Schema:
    """A list with one entity per alarm slot, in slot order."""
    return cv.All(cv.ensure_list(entity_schema), cv.Length(min=1, max=ALARM_SLOTS))


async def to_code(config: ConfigType) -> None:
    var = await ble_client.new_ble_node_component(config)
    await cg.add_variable(var.set_time, config[CONF_TIME_ID])


HUB_ACTION_SCHEMA = cv.Schema({cv.GenerateID(): cv.use_id(SmartShakerHub)})

for _name, _call in (
    ("iluv_smartshaker.pulse", "pulse()"),
    ("iluv_smartshaker.stop_vibration", "stop_vibration()"),
):
    automation.register_apply_action(
        _name,
        automation.maybe_simple_id(HUB_ACTION_SCHEMA),
        automation.ApplyCall(_call),
    )

# The Vibrate button uses the two numbers; this action takes its own values.
automation.register_apply_action(
    "iluv_smartshaker.vibrate",
    HUB_ACTION_SCHEMA.extend(
        {
            cv.Required(CONF_DURATION): cv.templatable(
                cv.All(
                    cv.positive_time_period_seconds,
                    cv.Range(
                        min=cv.TimePeriod(seconds=1), max=cv.TimePeriod(seconds=60)
                    ),
                )
            ),
            cv.Required(CONF_STRENGTH): cv.templatable(cv.int_range(min=1, max=5)),
        }
    ),
    automation.ApplyCall(
        "vibrate({}, {})", ((CONF_DURATION, cg.uint16), (CONF_STRENGTH, cg.uint8))
    ),
)

automation.register_apply_action(
    "iluv_smartshaker.write_frame",
    HUB_ACTION_SCHEMA.extend(
        {
            cv.Required(CONF_DATA): cv.templatable(
                cv.All(cv.ensure_list(cv.hex_uint8_t), cv.Length(min=1, max=20))
            )
        }
    ),
    automation.ApplyBytes(CONF_DATA, "write_frame({})"),
)
