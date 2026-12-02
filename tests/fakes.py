"""A stand-in for ``bleak.BleakClient`` that behaves like a SmartShaker."""

from collections.abc import Callable

from smartshaker_ble import protocol as P


class FakeClient:
    """Records FFD1 writes and lets a test play the shaker's FFD2 side.

    ``reply`` maps each written frame to the report the shaker answers with,
    or ``None`` for silence, which is how the shaker treats most commands.
    """

    def __init__(
        self,
        *,
        reply: Callable[[bytes], bytes | None] | None = None,
        battery: int = 100,
        software_revision: str = "3.7",
    ) -> None:
        self.writes: list[tuple[bytes, bool]] = []  # (frame, response)
        self.subscribed: set[str] = set()
        self._reply = reply
        self._callbacks: dict[str, Callable] = {}
        self._values = {
            P.CHAR_BATTERY_LEVEL: bytes([battery]),
            P.CHAR_SOFTWARE_REVISION: software_revision.encode(),
        }

    def notify(self, data: bytes) -> None:
        """The shaker sends a report on FFD2."""
        self._callbacks[P.CHAR_FFD2_OUTPUT](None, bytearray(data))

    async def start_notify(self, uuid: str, callback: Callable) -> None:
        self.subscribed.add(uuid)
        self._callbacks[uuid] = callback

    async def stop_notify(self, uuid: str) -> None:
        self.subscribed.discard(uuid)
        self._callbacks.pop(uuid, None)

    async def read_gatt_char(self, uuid: str) -> bytearray:
        return bytearray(self._values[uuid])

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
        assert uuid == P.CHAR_FFD1_INPUT
        self.writes.append((bytes(data), response))
        if self._reply is not None and (answer := self._reply(bytes(data))) is not None:
            self.notify(answer)
