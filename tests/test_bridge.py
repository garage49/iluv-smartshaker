"""The bridge against a fake shaker. No radio."""

import asyncio

import pytest

from fakes import FakeClient
from smartshaker_ble import bridge as B, protocol as P

STATUS_REPORT = bytes.fromhex("021403010050")


async def started(client: FakeClient, **kwargs) -> B.SmartShakerBridge:
    bridge = B.SmartShakerBridge(client, **kwargs)
    await bridge.start()
    return bridge


async def test_start_subscribes_to_the_reports_and_reads_battery_and_revision():
    client = FakeClient(battery=100, software_revision="3.7")
    bridge = await started(client)
    assert P.CHAR_FFD2_OUTPUT in client.subscribed
    assert (bridge.battery_level, bridge.software_revision) == (100, "3.7")
    assert client.writes == []


async def test_send_writes_the_frame_with_response_unless_told_otherwise():
    client = FakeClient()
    bridge = await started(client)
    await bridge.send(P.vibrate(5))
    await bridge.send(P.vibrate(3), response=False)
    assert client.writes == [(bytes.fromhex("01070104"), True), (bytes.fromhex("01070102"), False)]


async def test_status_returns_the_report_that_answers_the_query():
    client = FakeClient(reply=lambda frame: STATUS_REPORT if frame == P.get_status() else None)
    bridge = await started(client)
    status = await bridge.status()
    assert status.enabled_alarms == 0x01 and status.alarm_switch_on


async def test_status_ignores_other_reports_while_it_waits():
    client = FakeClient()
    bridge = await started(client)
    query = asyncio.ensure_future(bridge.status())
    await asyncio.sleep(0)
    client.notify(bytes.fromhex("02030101"))        # the alarm switch was moved meanwhile
    assert not query.done()
    client.notify(STATUS_REPORT)
    assert (await query).raw == 0x500001


async def test_status_times_out_when_the_shaker_stays_silent(monkeypatch):
    monkeypatch.setattr(B, "STATUS_TIMEOUT", 0.01)
    bridge = await started(FakeClient())
    with pytest.raises(asyncio.TimeoutError):
        await bridge.status()


async def test_every_report_reaches_the_listener():
    seen = []
    client = FakeClient()
    await started(client, on_report=seen.append)
    client.notify(bytes.fromhex("020903000e14"))
    client.notify(bytes.fromhex("02080100"))
    assert seen == [bytes.fromhex("020903000e14"), bytes.fromhex("02080100")]


async def test_stop_unsubscribes():
    client = FakeClient()
    bridge = await started(client)
    await bridge.stop()
    assert client.subscribed == set()
