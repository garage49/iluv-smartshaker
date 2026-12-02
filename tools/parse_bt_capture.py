#!/usr/bin/env python3
"""Extract SmartShaker FFD1 writes / FFD2 notifications from an iPhone HCI capture.

Dependency-free. Reads the two formats an iPhone capture comes in and decodes
HCI -> L2CAP -> ATT and SMP:

    * .pcap   from tools/capture_ios.sh (`idevicebtlogger -f pcap`: big-endian,
              link type 201, each packet led by its direction)
    * .pklg   from PacketLogger, the fallback when idevicebtlogger gets nothing

The capture is taken ABOVE the link-layer encryption, so ATT values are
plaintext regardless of bonding.

A phone talks to many devices at once and is itself a GATT server for some of
them, and handle numbers repeat across devices. So every ATT PDU is filed
under the peer it was exchanged with (its Bluetooth address, taken from the
connection events) and under whose attribute table its handle belongs to.

Usage:
    parse_bt_capture.py CAPTURE                    # FFD1/FFD2 traffic of SmartShakers
    parse_bt_capture.py CAPTURE --all              # every ATT PDU of every device
    parse_bt_capture.py CAPTURE --ffd1-only        # one FFD1 frame per line
    parse_bt_capture.py CAPTURE --map              # handle -> UUID, per device
    parse_bt_capture.py CAPTURE --security         # paired? bonded? encrypted? per device
    parse_bt_capture.py CAPTURE --summary          # counts only, no contents
    ... --device AA:BB:CC:DD:EE:FF                 # one device only
    ... --handles-from OTHER_CAPTURE               # discovery seen in another capture
    ... --connection 0x005c=AA:BB:CC:DD:EE:FF      # name a connection older than the capture

iOS remembers the attributes of a bonded device and does not discover them
again, so a later capture may hold writes but no discovery. `--handles-from`
takes the handle map of a capture that has it (the first pairing).

The phone keeps a bonded shaker connected, so a later capture usually starts
with the connection already up and never sees its address. Such a connection
is shown as `conn-0x005c`; `--connection` says which device it is.

Feed a line from --ffd1-only straight into the CLI:
    shaker_cli.py decode <frame>
    shaker_cli.py send <addr> <frame>
"""

import argparse
import struct
import sys
from dataclasses import dataclass, field
from typing import Iterator, Optional, Union

# ATT opcodes we care about
ATT_ERROR_RSP = 0x01
ATT_FIND_INFO_RSP = 0x05
ATT_READ_BY_TYPE_RSP = 0x09
ATT_WRITE_REQ = 0x12
ATT_WRITE_CMD = 0x52
ATT_PREPARE_WRITE_REQ = 0x16
ATT_HANDLE_VALUE_NOTIFY = 0x1B
ATT_HANDLE_VALUE_INDICATE = 0x1D

ATT_OPCODE_NAME = {
    0x01: "ErrorRsp", 0x02: "MtuReq", 0x03: "MtuRsp", 0x04: "FindInfoReq", 0x05: "FindInfoRsp",
    0x06: "FindByTypeReq", 0x07: "FindByTypeRsp", 0x08: "ReadByTypeReq", 0x09: "ReadByTypeRsp",
    0x0A: "ReadReq", 0x0B: "ReadRsp", 0x0C: "ReadBlobReq", 0x0D: "ReadBlobRsp",
    0x10: "ReadByGroupReq", 0x11: "ReadByGroupRsp", 0x13: "WriteRsp", 0x1E: "Confirm",
}

# PDUs laid out as  opcode(1) + attribute handle(2) + value
ATT_NAME = {
    ATT_WRITE_REQ: "WriteReq",
    ATT_WRITE_CMD: "WriteCmd",
    ATT_PREPARE_WRITE_REQ: "PrepWrite",
    ATT_HANDLE_VALUE_NOTIFY: "Notify",
    ATT_HANDLE_VALUE_INDICATE: "Indicate",
}

L2CAP_CID_ATT = 0x0004
L2CAP_CID_SMP = 0x0006

HCI_EVT_DISCONNECTION_COMPLETE = 0x05
HCI_EVT_ENCRYPTION_CHANGE = (0x08, 0x59)
HCI_EVT_LE_META = 0x3E
LE_CONNECTION_COMPLETE_SUBEVENTS = (0x01, 0x0A, 0x29)   # plain, enhanced, enhanced v2
HCI_CMD_LE_START_ENCRYPTION = 0x2019

# A UUID is an int: below 0x10000 a Bluetooth SIG 16-bit UUID, otherwise all 128 bits.
BLUETOOTH_BASE_UUID = 0x0000000000001000800000805F9B34FB
FFD1 = 0xFFD1
FFD2 = 0xFFD2
DFU_BUTTONLESS = 0x8EC90003F3154F609FB8838830DAEA50
UUID_LABEL = {0xFFD0: "FFD0", FFD1: "FFD1(input)", FFD2: "FFD2(output)",
              0x2A19: "battery", 0x2A28: "sw_rev", 0x2902: "CCCD",
              # Nordic buttonless DFU: writing 01 here reboots the device into its bootloader
              DFU_BUTTONLESS: "DFU(reboots!)"}


def uuid_from_le(raw: bytes) -> int:
    """A UUID as it travels in ATT (little-endian, 2 or 16 bytes)."""
    value = int.from_bytes(raw, "little")
    if len(raw) == 16 and value & ((1 << 96) - 1) == BLUETOOTH_BASE_UUID and value >> 96 < 0x10000:
        return value >> 96
    return value


def uuid_text(uuid: int) -> str:
    if uuid < 0x10000:
        return f"0x{uuid:04x}"
    h = f"{uuid:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


@dataclass
class HciRecord:
    t: float                  # seconds, relative to the first record
    direction: Optional[int]  # 0 sent (host->ctrl), 1 recv (ctrl->host), None unknown
    kind: str                 # 'cmd' | 'event' | 'acl' | 'sco' | '?'
    data: bytes               # HCI payload (for 'acl': the ACL packet)


# --------------------------------------------------------------------------
# Container readers -> stream of HciRecord
# --------------------------------------------------------------------------

def _h4_kind(type_byte: int) -> str:
    return {0x01: "cmd", 0x02: "acl", 0x03: "sco", 0x04: "event"}.get(type_byte, "?")


_PCAP_MAGIC = {
    b"\xa1\xb2\xc3\xd4": (">", 1e6), b"\xd4\xc3\xb2\xa1": ("<", 1e6),  # microsecond
    b"\xa1\xb2\x3c\x4d": (">", 1e9), b"\x4d\x3c\xb2\xa1": ("<", 1e9),  # nanosecond
}

# pcap link types (pcap/dlt.h). idevicebtlogger writes the second one.
LINKTYPE_BLUETOOTH_HCI_H4 = 187             # H4 type byte, HCI packet
LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR = 201   # 4-byte direction, H4 type byte, HCI packet


def read_pcap(buf: bytes) -> Iterator[HciRecord]:
    en, sub_div = _PCAP_MAGIC[buf[:4]]
    linktype = struct.unpack_from(en + "I", buf, 20)[0]
    if linktype not in (LINKTYPE_BLUETOOTH_HCI_H4, LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR):
        raise ValueError(f"unsupported pcap linktype {linktype} (need 187 or 201, Bluetooth HCI H4)")
    off = 24
    t0 = None
    while off + 16 <= len(buf):
        ts_sec, ts_sub, incl, _orig = struct.unpack_from(en + "IIII", buf, off)
        off += 16
        data = buf[off:off + incl]
        off += incl
        ts = ts_sec + ts_sub / sub_div
        if t0 is None:
            t0 = ts
        direction = None
        if linktype == LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR:
            if len(data) < 5:
                continue
            # network byte order; the low bit is set for controller -> host
            direction = struct.unpack_from(">I", data, 0)[0] & 1
            data = data[4:]
        if len(data) < 1:
            continue
        yield HciRecord(ts - t0, direction, _h4_kind(data[0]), data[1:])


def read_pklg(buf: bytes) -> Iterator[HciRecord]:
    # Apple PacketLogger entry: len(4 BE) secs(4 BE) usecs(4 BE) type(1) data
    # where len counts everything after the len field.
    kinds = {0x00: ("cmd", 0), 0x01: ("event", 1), 0x02: ("acl", 0), 0x03: ("acl", 1)}
    off = 0
    t0 = None
    while off + 13 <= len(buf):
        (length,) = struct.unpack_from(">I", buf, off)
        if length < 9 or off + 4 + length > len(buf):
            break
        secs, usecs = struct.unpack_from(">II", buf, off + 4)
        typ = buf[off + 12]
        data = buf[off + 13:off + 4 + length]
        off += 4 + length
        ts = secs + usecs / 1e6
        if t0 is None:
            t0 = ts
        if typ in kinds:
            kind, direction = kinds[typ]
            yield HciRecord(ts - t0, direction, kind, data)


def read_capture(path: str) -> Iterator[HciRecord]:
    with open(path, "rb") as f:
        buf = f.read()
    if buf[:4] in _PCAP_MAGIC:
        return read_pcap(buf)
    return read_pklg(buf)  # pklg has no magic


# --------------------------------------------------------------------------
# HCI -> items filed under their peer   (the ONE pass; all else builds on it)
# --------------------------------------------------------------------------

@dataclass
class L2capPdu:
    t: float
    direction: Optional[int]
    peer: str        # peer address, or "conn-0x0040" when the connection predates the capture
    cid: int
    data: bytes


@dataclass
class LinkEvent:
    t: float
    peer: str
    kind: str        # 'start_encryption' | 'encryption_change'
    status: int = 0
    enabled: int = 0


@dataclass
class _Reasm:
    expected: int
    cid: int
    buf: bytearray = field(default_factory=bytearray)


Connections = dict[int, str]   # connection handle -> address, for connections older than the capture
UNNAMED = "conn-"              # how a peer is named when its connection event is not in the capture


def iter_items(records: Iterator[HciRecord],
               connections: Optional[Connections] = None) -> Iterator[Union[L2capPdu, LinkEvent]]:
    """Walk the capture once: follow connections, reassemble ACL fragments, and
    yield L2CAP PDUs and encryption events, each with the peer it concerns.

    `connections` names the connections that were already up when the capture
    began; a connection event inside the capture overrides it."""
    peers: dict[int, str] = dict(connections or {})
    pending: dict[tuple[int, Optional[int]], _Reasm] = {}   # per connection AND direction

    def peer_of(conn: int) -> str:
        return peers.get(conn, f"{UNNAMED}0x{conn:04x}")

    for rec in records:
        d = rec.data
        if rec.kind == "event" and len(d) >= 2:
            code = d[0]
            if (code == HCI_EVT_LE_META and len(d) >= 14
                    and d[2] in LE_CONNECTION_COMPLETE_SUBEVENTS and d[3] == 0):
                conn = struct.unpack_from("<H", d, 4)[0] & 0x0FFF
                peers[conn] = ":".join(f"{b:02x}" for b in reversed(d[8:14]))
            elif code == HCI_EVT_DISCONNECTION_COMPLETE and len(d) >= 5 and d[2] == 0:
                conn = struct.unpack_from("<H", d, 3)[0] & 0x0FFF
                peers.pop(conn, None)
                for key in [k for k in pending if k[0] == conn]:
                    del pending[key]
            elif code in HCI_EVT_ENCRYPTION_CHANGE and len(d) >= 6:
                conn = struct.unpack_from("<H", d, 3)[0] & 0x0FFF
                yield LinkEvent(rec.t, peer_of(conn), "encryption_change", status=d[2], enabled=d[5])
        elif rec.kind == "cmd" and len(d) >= 5:
            if struct.unpack_from("<H", d, 0)[0] == HCI_CMD_LE_START_ENCRYPTION:
                conn = struct.unpack_from("<H", d, 3)[0] & 0x0FFF
                yield LinkEvent(rec.t, peer_of(conn), "start_encryption")
        elif rec.kind == "acl" and len(d) >= 4:
            hdr, total = struct.unpack_from("<HH", d, 0)
            conn = hdr & 0x0FFF
            pb = (hdr >> 12) & 0x3
            frag = d[4:4 + total]
            key = (conn, rec.direction)
            if pb in (0b10, 0b00):      # first fragment of an L2CAP PDU
                if len(frag) < 4:
                    continue
                l2len, cid = struct.unpack_from("<HH", frag, 0)
                pending[key] = _Reasm(l2len, cid, bytearray(frag[4:]))
            elif pb == 0b01:            # continuation
                if key not in pending:
                    continue
                pending[key].buf += frag
            else:
                continue
            r = pending[key]
            if len(r.buf) >= r.expected:
                del pending[key]
                pdu = bytes(r.buf[:r.expected])
                if pdu:
                    yield L2capPdu(rec.t, rec.direction, peer_of(conn), r.cid, pdu)


@dataclass
class AttEvent:
    t: float
    direction: Optional[int]
    peer: str
    opcode: int
    att_handle: Optional[int]   # meaningful only for opcodes in ATT_NAME
    value: bytes
    pdu: bytes                  # the whole PDU, opcode first


def iter_att(records: Iterator[HciRecord],
             connections: Optional[Connections] = None) -> Iterator[AttEvent]:
    for item in iter_items(records, connections):
        if isinstance(item, L2capPdu) and item.cid == L2CAP_CID_ATT:
            pdu = item.data
            handle = struct.unpack_from("<H", pdu, 1)[0] if len(pdu) >= 3 else None
            yield AttEvent(item.t, item.direction, item.peer, pdu[0], handle, pdu[3:], pdu)


# --------------------------------------------------------------------------
# Whose attributes?  handle -> UUID per (peer, owner of the attribute table)
# --------------------------------------------------------------------------

PEER, PHONE = "peer", "phone"
HandleMap = dict[tuple[str, str], dict[int, int]]


def attribute_owner(direction: Optional[int], opcode: int) -> str:
    """Whose attribute table the handles in this PDU belong to.

    In ATT every PDU a server sends has an odd opcode (responses, notifications,
    indications) and every PDU a client sends an even one. A PDU the phone sent
    as a server, or received as a server, concerns the phone's own attributes;
    otherwise the peer's. Without direction information the peer is assumed.
    """
    if direction is None:
        return PEER
    phone_sent = direction == 0
    sent_by_server = bool(opcode & 1)
    return PHONE if phone_sent == sent_by_server else PEER


def build_handle_map(path: str, connections: Optional[Connections] = None) -> HandleMap:
    """Map attribute handle -> UUID from GATT discovery responses."""
    hmap: HandleMap = {}
    for ev in iter_att(read_capture(path), connections):
        pdu = ev.pdu
        found: dict[int, int] = {}
        if ev.opcode == ATT_READ_BY_TYPE_RSP and len(pdu) >= 2 and pdu[1] in (7, 21):
            # characteristic declarations: handle(2) props(1) value_handle(2) uuid(2 or 16).
            # (A Read By Type Response to another request has entries of other lengths
            # or, rarely, of these: a device name of 5 or 19 bytes would be misread.)
            size = pdu[1]
            for i in range(2, len(pdu) - size + 1, size):
                value_handle = struct.unpack_from("<H", pdu, i + 3)[0]
                found[value_handle] = uuid_from_le(pdu[i + 5:i + size])
        elif ev.opcode == ATT_FIND_INFO_RSP and len(pdu) >= 2 and pdu[1] in (1, 2):
            # format 1: handle(2) uuid16(2); format 2: handle(2) uuid128(16)
            size = 4 if pdu[1] == 1 else 18
            for i in range(2, len(pdu) - size + 1, size):
                handle = struct.unpack_from("<H", pdu, i)[0]
                found[handle] = uuid_from_le(pdu[i + 2:i + size])
        if found:
            hmap.setdefault((ev.peer, attribute_owner(ev.direction, ev.opcode)), {}).update(found)
    return hmap


def uuid_of(hmap: HandleMap, ev: AttEvent) -> Optional[int]:
    return hmap.get((ev.peer, attribute_owner(ev.direction, ev.opcode)), {}).get(ev.att_handle)


def smartshakers(hmap: HandleMap) -> list[str]:
    """Peers whose own attributes include FFD1: the SmartShakers in the capture."""
    return sorted(peer for (peer, owner), handles in hmap.items()
                  if owner == PEER and FFD1 in handles.values())


# --------------------------------------------------------------------------
# Link security: was the link paired, bonded, encrypted?
# This tells whether the radio that holds the connection must pair.
# --------------------------------------------------------------------------

SMP_PAIRING_REQ = 0x01
SMP_PAIRING_RSP = 0x02
SMP_PAIRING_FAILED = 0x05
SMP_ENCRYPTION_INFO = 0x06      # an LTK is handed over: a bond is being stored
SMP_SECURITY_REQ = 0x0B         # the peripheral asks the central to secure the link
ATT_SECURITY_ERROR = {0x05: "Insufficient Authentication", 0x08: "Insufficient Authorization",
                      0x0C: "Insufficient Encryption Key Size", 0x0F: "Insufficient Encryption"}
IO_CAPABILITY = {0: "DisplayOnly", 1: "DisplayYesNo", 2: "KeyboardOnly",
                 3: "NoInputNoOutput", 4: "KeyboardDisplay"}
IO_NONE = 3


@dataclass
class SecurityReport:
    events: list[str] = field(default_factory=list)   # what was seen, in capture order
    io_caps: list[int] = field(default_factory=list)  # of pairing request, then response
    mitm: list[bool] = field(default_factory=list)
    bonding: list[bool] = field(default_factory=list)
    security_request: bool = False
    pairing_failed: bool = False
    keys_distributed: bool = False
    start_encryption: int = 0
    encryption_enabled: int = 0
    att_security_errors: int = 0
    att_writes: int = 0

    @property
    def paired(self) -> bool:
        return len(self.io_caps) == 2 and not self.pairing_failed

    def verdict(self) -> list[str]:
        if self.paired:
            just_works = not any(self.mitm) or IO_NONE in self.io_caps
            method = ("Just Works (no user action)" if just_works
                      else "passkey or numeric comparison (a user must act)")
            bond = "a bond is stored" if all(self.bonding) and self.keys_distributed else (
                "bonding requested" if all(self.bonding) else "no bonding requested")
            return [f"pairing happened in this capture: {method}; {bond}."]
        if self.pairing_failed:
            return ["pairing was attempted and FAILED in this capture."]
        if self.start_encryption or self.encryption_enabled:
            return ["the link was encrypted with an EXISTING bond (no pairing in this capture).",
                    "to see the pairing method, forget the device on the phone and capture "
                    "the first pairing."]
        if self.att_writes == 0:
            return ["no pairing, no encryption and no ATT writes: this capture cannot answer "
                    "the question. Capture a session in which the app controls the device."]
        return ["no pairing and no encryption, yet ATT writes went through:",
                "the link ran UNENCRYPTED, so writes need no bond."]


def _auth_flags(auth_req: int) -> str:
    flags = [name for bit, name in ((0x01, "bonding"), (0x04, "MITM"), (0x08, "SC")) if auth_req & bit]
    return ",".join(flags) or "none"


def security_reports(path: str, connections: Optional[Connections] = None) -> dict[str, SecurityReport]:
    """One report per peer that showed pairing, encryption or ATT traffic."""
    reports: dict[str, SecurityReport] = {}
    for item in iter_items(read_capture(path), connections):
        rep = reports.setdefault(item.peer, SecurityReport())
        stamp = f"t={item.t:8.3f}"
        if isinstance(item, LinkEvent):
            if item.kind == "start_encryption":
                rep.start_encryption += 1
                rep.events.append(f"{stamp} HCI LE Start Encryption")
            else:
                if item.status == 0 and item.enabled:
                    rep.encryption_enabled += 1
                rep.events.append(f"{stamp} HCI Encryption Change status=0x{item.status:02x} "
                                  f"enabled={item.enabled}")
            continue
        pdu, code = item.data, item.data[0]
        if item.cid == L2CAP_CID_SMP:
            if code in (SMP_PAIRING_REQ, SMP_PAIRING_RSP) and len(pdu) >= 4:
                io_cap, auth_req = pdu[1], pdu[3]
                rep.io_caps.append(io_cap)
                rep.mitm.append(bool(auth_req & 0x04))
                rep.bonding.append(bool(auth_req & 0x01))
                name = "Request " if code == SMP_PAIRING_REQ else "Response"
                rep.events.append(f"{stamp} SMP Pairing {name} "
                                  f"io={IO_CAPABILITY.get(io_cap, io_cap)} auth={_auth_flags(auth_req)}")
            elif code == SMP_PAIRING_FAILED and len(pdu) >= 2:
                rep.pairing_failed = True
                rep.events.append(f"{stamp} SMP Pairing Failed reason=0x{pdu[1]:02x}")
            elif code == SMP_SECURITY_REQ and len(pdu) >= 2:
                rep.security_request = True
                rep.events.append(f"{stamp} SMP Security Request auth={_auth_flags(pdu[1])} "
                                  "(the device demands a secured link)")
            elif code == SMP_ENCRYPTION_INFO:
                rep.keys_distributed = True
                rep.events.append(f"{stamp} SMP Encryption Information (LTK handed over)")
        elif item.cid == L2CAP_CID_ATT:
            if code in (ATT_WRITE_REQ, ATT_WRITE_CMD):
                rep.att_writes += 1
            elif code == ATT_ERROR_RSP and len(pdu) >= 5 and pdu[4] in ATT_SECURITY_ERROR:
                rep.att_security_errors += 1
                rep.events.append(f"{stamp} ATT Error on handle "
                                  f"0x{struct.unpack_from('<H', pdu, 2)[0]:04x}: "
                                  f"{ATT_SECURITY_ERROR[pdu[4]]} (this attribute demands security)")
    return reports


def print_security(peer: str, rep: SecurityReport) -> None:
    print(f"device {peer}")
    for line in rep.events:
        print(f"  {line}")
    print(f"  ATT writes: {rep.att_writes}   LE Start Encryption: {rep.start_encryption}   "
          f"encryption enabled: {rep.encryption_enabled}   "
          f"ATT security errors: {rep.att_security_errors}")
    for line in rep.verdict():
        print(f"  verdict: {line}")


def summary(path: str, hmap: HandleMap, connections: Optional[Connections] = None) -> dict[str, int]:
    """Counts that show a capture was read, without revealing what it carried."""
    records = list(read_capture(path))
    counts = {"records": len(records)}
    for kind in ("cmd", "event", "acl"):
        counts[kind] = sum(1 for rec in records if rec.kind == kind)
    counts["unrecognized"] = sum(1 for rec in records if rec.kind == "?")
    pdus = [item for item in iter_items(iter(records), connections) if isinstance(item, L2capPdu)]
    att = [p for p in pdus if p.cid == L2CAP_CID_ATT]
    counts["l2cap_pdus"] = len(pdus)
    counts["att_pdus"] = len(att)
    counts["smp_pdus"] = sum(1 for p in pdus if p.cid == L2CAP_CID_SMP)
    counts["att_writes"] = sum(1 for p in att if p.data[0] in (ATT_WRITE_REQ, ATT_WRITE_CMD))
    counts["att_notifications"] = sum(1 for p in att if p.data[0] == ATT_HANDLE_VALUE_NOTIFY)
    counts["devices"] = len({p.peer for p in pdus})
    counts["unnamed_connections"] = len({p.peer for p in pdus if p.peer.startswith(UNNAMED)})
    counts["devices_discovered"] = len({peer for peer, _ in hmap})
    counts["handles_mapped"] = sum(len(handles) for handles in hmap.values())
    counts["smartshakers"] = len(smartshakers(hmap))
    return counts


def hx(b: bytes) -> str:
    return " ".join(f"{x:02x}" for x in b)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="pcap or pklg file")
    ap.add_argument("--all", action="store_true", help="every ATT PDU of every device, not just FFD1/FFD2")
    ap.add_argument("--ffd1-only", action="store_true",
                    help="print only FFD1 write values, one hex frame per line")
    ap.add_argument("--map", action="store_true", help="print the handle->UUID map per device and exit")
    ap.add_argument("--security", action="store_true",
                    help="report pairing, bonding and encryption per device and exit")
    ap.add_argument("--summary", action="store_true",
                    help="print counts only, never contents, and exit (for a dry run)")
    ap.add_argument("--device", metavar="ADDRESS", help="look at this device only")
    ap.add_argument("--handles-from", metavar="CAPTURE",
                    help="also use the discovery seen in this other capture")
    ap.add_argument("--connection", metavar="HANDLE=ADDRESS", action="append", default=[],
                    help="a connection that was up before the capture began is this device, "
                         "e.g. 0x005c=aa:bb:cc:dd:ee:ff (repeatable)")
    args = ap.parse_args(argv)
    only = args.device.lower() if args.device else None
    connections: Connections = {}
    for spec in args.connection:
        handle, _, address = spec.partition("=")
        try:
            connections[int(handle, 0)] = address.lower()
        except ValueError:
            ap.error(f"--connection takes HANDLE=ADDRESS, not {spec!r}")

    try:
        hmap = build_handle_map(args.capture, connections)
        if args.handles_from:
            for key, handles in build_handle_map(args.handles_from).items():
                for handle, uuid in handles.items():
                    hmap.setdefault(key, {}).setdefault(handle, uuid)

        if args.summary:
            counts = summary(args.capture, hmap, connections)
            for key, value in counts.items():
                print(f"{key:18} {value}")
            if counts["records"] == 0:
                print("verdict: empty capture. Is the Bluetooth logging profile installed?")
            elif counts["att_pdus"] == 0:
                print("verdict: HCI records were read but no ATT traffic. Use a BLE device during the capture.")
            else:
                print("verdict: the capture was read down to ATT. The tools work on this file.")
            return 0

        if args.security:
            reports = security_reports(args.capture, connections)
            shown = [only] if only else (smartshakers(hmap) or sorted(reports))
            shown = [peer for peer in shown if peer in reports]
            for peer in shown:
                print_security(peer, reports[peer])
            if not shown:
                print("no pairing, encryption or ATT traffic for that device in this capture.")
            return 0
    except (OSError, ValueError, struct.error) as exc:
        print(f"error reading {args.capture}: {exc}", file=sys.stderr)
        return 2

    if args.map:
        shown = [key for key in sorted(hmap)
                 if (only is None or key[0] == only)
                 and (args.all or only or (key[1] == PEER and FFD1 in hmap[key].values()))]
        if not shown:
            print("no SmartShaker discovery in this capture: it started after the connection was "
                  "set up, or iOS used what it remembered. Capture the first pairing, or pass "
                  "--handles-from a capture that has it. --all lists every device.")
        for peer, owner in shown:
            whose = "its attributes" if owner == PEER else "the phone's attributes, as this device sees them"
            print(f"device {peer} ({whose})")
            for handle, uuid in sorted(hmap[(peer, owner)].items()):
                print(f"  handle 0x{handle:04x} -> UUID {uuid_text(uuid)}  {UUID_LABEL.get(uuid, '')}")
        return 0

    rows = 0
    unnamed: dict[str, int] = {}     # connections older than the capture -> their ATT PDUs
    for ev in iter_att(read_capture(args.capture), connections):
        if ev.peer.startswith(UNNAMED):
            unnamed[ev.peer] = unnamed.get(ev.peer, 0) + 1
        if only is not None and ev.peer != only:
            continue
        named = ev.opcode in ATT_NAME
        uuid = uuid_of(hmap, ev) if named else None
        if args.ffd1_only:
            if ev.opcode in (ATT_WRITE_REQ, ATT_WRITE_CMD) and uuid == FFD1:
                print(hx(ev.value))
                rows += 1
            continue
        if not args.all and not (named and uuid in (FFD1, FFD2)):
            continue
        arrow = {0: "->", 1: "<-", None: "··"}[ev.direction]
        who = f" {ev.peer}" if args.all else ""
        if named:
            label = UUID_LABEL.get(uuid, uuid_text(uuid) if uuid else "?")
            print(f"t={ev.t:8.3f}{who} {arrow} {ATT_NAME[ev.opcode]:9} h0x{ev.att_handle:04x} "
                  f"{label:12} {hx(ev.value)}")
        else:
            name = ATT_OPCODE_NAME.get(ev.opcode, f"op0x{ev.opcode:02x}")
            print(f"t={ev.t:8.3f}{who} {arrow} {name:14} {hx(ev.pdu[1:])}")
        rows += 1

    if rows == 0:
        print("no matching ATT traffic. Try --map (is the device's discovery known?) and --all.",
              file=sys.stderr)
        if unnamed and not args.all:
            listed = ", ".join(f"{peer} ({count} ATT PDUs)" for peer, count in sorted(unnamed.items()))
            print(f"connections that were up before the capture began: {listed}.\n"
                  "look at one with --device conn-0x.... --all; if it is the SmartShaker, "
                  "name it with --connection 0x....=ADDRESS.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
