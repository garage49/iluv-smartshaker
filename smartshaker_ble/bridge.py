"""The shaker's FFD0 service over an already connected ``BleakClient``.

tools/shaker_cli.py makes the connection; this class neither scans nor owns
the connection.

FFD2's CCCD demands an encrypted link, so subscribing is where the operating
system pairs with the shaker the first time (Just Works, bonded).
"""

import asyncio
import logging
from typing import Callable, Optional

from bleak import BleakClient

from . import protocol as P

_LOGGER = logging.getLogger(__name__)

# The shaker asks for a connection interval of up to 500 ms with a latency of
# 2, so an answer can take well over a second.
STATUS_TIMEOUT = 5.0


class SmartShakerBridge:
    def __init__(
        self,
        client: BleakClient,
        on_report: Optional[Callable[[bytes], None]] = None,
        logger: logging.Logger = _LOGGER,
    ):
        self._client = client
        self._on_report = on_report
        self._log = logger
        self._status: Optional[asyncio.Future] = None
        self.battery_level: Optional[int] = None
        self.software_revision: Optional[str] = None

    async def start(self) -> None:
        """Subscribe to the shaker's reports and read battery and software revision."""
        await self._client.start_notify(P.CHAR_FFD2_OUTPUT, self._handle_report)
        self.battery_level = bytes(await self._client.read_gatt_char(P.CHAR_BATTERY_LEVEL))[0]
        revision = bytes(await self._client.read_gatt_char(P.CHAR_SOFTWARE_REVISION))
        self.software_revision = revision.decode("utf-8", "replace").strip("\x00 ")

    async def stop(self) -> None:
        await self._client.stop_notify(P.CHAR_FFD2_OUTPUT)

    async def send(self, frame: bytes, *, response: bool = True) -> None:
        """Write one frame to FFD1. The shaker answers no command but GET_STATUS."""
        self._log.debug("FFD1 -> %s  %s", P.hexdump(frame), P.describe(frame))
        await self._client.write_gatt_char(P.CHAR_FFD1_INPUT, frame, response=response)

    async def status(self) -> P.Status:
        """Ask for the status and wait for the report that answers."""
        self._status = asyncio.get_running_loop().create_future()
        try:
            await self.send(P.get_status())
            return await asyncio.wait_for(self._status, STATUS_TIMEOUT)
        finally:
            self._status = None

    def _handle_report(self, _characteristic, data: bytearray) -> None:
        frame = bytes(data)
        self._log.debug("FFD2 <- %s  %s", P.hexdump(frame), P.describe(frame))
        if self._status is not None and not self._status.done():
            try:
                decoded = P.decode(frame)
            except P.FrameError:
                decoded = None
            if decoded is not None and decoded.kind == P.Kind.REPORT and decoded.opcode == P.Report.STATUS:
                self._status.set_result(P.Status.decode(decoded.data))
        if self._on_report:
            self._on_report(frame)
