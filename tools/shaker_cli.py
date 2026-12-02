#!/usr/bin/env python3
"""iLuv SmartShaker 3: exploration from this computer's Bluetooth radio.

    .venv/bin/python tools/shaker_cli.py scan
    .venv/bin/python tools/shaker_cli.py dump    <ADDRESS>
    .venv/bin/python tools/shaker_cli.py monitor <ADDRESS>
    .venv/bin/python tools/shaker_cli.py status  <ADDRESS>
    .venv/bin/python tools/shaker_cli.py vibrate <ADDRESS> 3
    .venv/bin/python tools/shaker_cli.py send    <ADDRESS> 01 13 00     # any frame, as hex
    .venv/bin/python tools/shaker_cli.py decode  02 14 03 00 00 50      # offline: a frame in words

The shaker takes one central at a time and does not advertise while a phone
holds it, so switch the phone's Bluetooth off first. The first `monitor`,
`status`, `vibrate` or `send` pairs this computer with the shaker.

On macOS an address is a Core Bluetooth UUID, not a MAC address; use what
`scan` prints.
"""

import argparse
import asyncio
import inspect
import sys
from pathlib import Path

from bleak import BleakClient, BleakScanner

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # the repository root

from smartshaker_ble import bridge as B, protocol as P  # noqa: E402

LABELS = {
    P.SERVICE_FFD0: "the shaker's service",
    P.CHAR_FFD1_INPUT: "FFD1, commands",
    P.CHAR_FFD2_OUTPUT: "FFD2, reports",
    P.CHAR_BATTERY_LEVEL: "battery level",
    P.CHAR_SOFTWARE_REVISION: "software revision",
    P.CHAR_DFU_BUTTONLESS: "firmware update: writing here reboots the shaker into its bootloader",
}


def print_report(frame: bytes) -> None:
    print(f"FFD2 <- {P.hexdump(frame)}  {P.describe(frame)}")


async def cmd_scan(args) -> int:
    print(f"scanning for {args.timeout:.0f}s…")
    devices = await BleakScanner.discover(timeout=args.timeout, return_adv=True)
    rows = []
    for address, (device, adv) in devices.items():
        name = adv.local_name or device.name
        mark = "★" if name == P.ADVERTISED_NAME else " "
        rows.append((mark, adv.rssi if adv.rssi is not None else -999, address, name or "?"))
    rows.sort(key=lambda row: (row[0] != "★", -row[1]))
    print(f"{'':2} {'rssi':>5}  {'address':38}  name")
    for mark, rssi, address, name in rows:
        print(f"{mark:2} {rssi:5d}  {address:38}  {name}")
    print(f"\n★ = advertises the name {P.ADVERTISED_NAME}")
    return 0


async def cmd_dump(args) -> int:
    async with BleakClient(args.address, timeout=args.timeout) as client:
        print(f"connected to {args.address}\n")
        for service in client.services:
            print(f"service {service.uuid}  {LABELS.get(service.uuid.lower(), '')}")
            for char in service.characteristics:
                print(f"    char {char.uuid}  [{','.join(char.properties)}]  {LABELS.get(char.uuid.lower(), '')}")
                for descriptor in char.descriptors:
                    print(f"        desc {descriptor.uuid}")
    return 0


async def cmd_monitor(args) -> int:
    async with BleakClient(args.address, timeout=args.timeout) as client:
        bridge = B.SmartShakerBridge(client, on_report=print_report)
        await bridge.start()
        print(f"connected; battery {bridge.battery_level}%, software revision {bridge.software_revision}")
        await bridge.status()        # its answer is printed like every other report
        print("printing the shaker's reports; Ctrl-C to stop")
        try:
            await asyncio.Event().wait()
        finally:
            await bridge.stop()
    return 0


async def cmd_status(args) -> int:
    async with BleakClient(args.address, timeout=args.timeout) as client:
        bridge = B.SmartShakerBridge(client, on_report=print_report)
        await bridge.start()
        print(f"battery {bridge.battery_level}%, software revision {bridge.software_revision}")
        await bridge.status()
        await bridge.stop()
    return 0


async def send_frame(args, frame: bytes) -> int:
    async with BleakClient(args.address, timeout=args.timeout) as client:
        bridge = B.SmartShakerBridge(client, on_report=print_report)
        await bridge.start()
        print(f"FFD1 -> {P.hexdump(frame)}  {P.describe(frame)}")
        await bridge.send(frame)
        await asyncio.sleep(args.linger)
        await bridge.stop()
    return 0


async def cmd_vibrate(args) -> int:
    return await send_frame(args, P.vibrate(args.strength))


async def cmd_send(args) -> int:
    return await send_frame(args, bytes.fromhex("".join(args.hex)))


def cmd_decode(args) -> int:
    frame = bytes.fromhex("".join(args.hex))
    print(f"{P.hexdump(frame)}  {P.describe(frame)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    scan = sub.add_parser("scan", help="find the shaker")
    scan.add_argument("--timeout", type=float, default=8.0, help="seconds to scan")
    scan.set_defaults(func=cmd_scan)

    def connecting(name: str, func, help_: str) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=help_)
        command.add_argument("address", help="the shaker's address, from `scan`")
        command.add_argument("--timeout", type=float, default=15.0, help="seconds to wait for the connection")
        command.set_defaults(func=func)
        return command

    connecting("dump", cmd_dump, "list the shaker's services and characteristics")
    connecting("monitor", cmd_monitor, "print the shaker's reports as they come")
    connecting("status", cmd_status, "ask for the status once")
    for name, func, help_ in (("vibrate", cmd_vibrate, "vibrate now"), ("send", cmd_send, "write one frame to FFD1")):
        command = connecting(name, func, help_)
        if name == "vibrate":
            command.add_argument("strength", type=int, choices=list(P.STRENGTH_LEVELS))
        else:
            command.add_argument("hex", nargs="+", help="the frame as hex bytes, e.g. 01 13 00")
        command.add_argument("--linger", type=float, default=3.0, help="seconds to keep listening afterwards")

    decode = sub.add_parser("decode", help="offline: put a frame into words")
    decode.add_argument("hex", nargs="+", help="the frame as hex bytes")
    decode.set_defaults(func=cmd_decode)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if inspect.iscoroutinefunction(args.func):
        try:
            return asyncio.run(args.func(args))
        except KeyboardInterrupt:
            return 130
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
