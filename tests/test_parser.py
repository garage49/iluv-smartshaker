"""tools/parse_bt_capture.py against synthetic captures. No radio.

The captures are built the way idevicebtlogger writes them: big-endian pcap,
link type 201, every packet led by its direction.
"""

import struct

import parse_bt_capture as PC

FFD1_HANDLE = 0x0010
FFD2_HANDLE = 0x0013
SHAKER = "c0:ff:ee:00:00:01"
WATCH = "aa:bb:cc:00:00:02"
SHAKER_CONN = 0x0040
WATCH_CONN = 0x0041


class Received(bytes):
    """An H4 packet that travels from the controller to the host."""


def h4_l2cap(pdu: bytes, cid: int = PC.L2CAP_CID_ATT, conn: int = SHAKER_CONN) -> bytes:
    l2cap = struct.pack("<HH", len(pdu), cid) + pdu
    return b"\x02" + struct.pack("<HH", (0b10 << 12) | conn, len(l2cap)) + l2cap


def h4_command(opcode: int, params: bytes) -> bytes:
    return b"\x01" + struct.pack("<HB", opcode, len(params)) + params


def h4_event(code: int, params: bytes) -> Received:
    return Received(b"\x04" + bytes([code, len(params)]) + params)


def connected(conn: int, address: str) -> Received:
    """LE Enhanced Connection Complete: the phone, as central, reached `address`."""
    peer = bytes(reversed(bytes.fromhex(address.replace(":", ""))))
    params = (bytes([0x0A, 0x00]) + struct.pack("<H", conn) + bytes([0x00, 0x01]) + peer
              + bytes(12) + struct.pack("<HHH", 24, 0, 500) + b"\x00")
    return h4_event(PC.HCI_EVT_LE_META, params)


def disconnected(conn: int) -> Received:
    return h4_event(PC.HCI_EVT_DISCONNECTION_COMPLETE, bytes([0x00]) + struct.pack("<H", conn) + b"\x13")


def characteristic(value_handle: int, uuid: int, conn: int = SHAKER_CONN) -> bytes:
    """Read By Type Response with one characteristic declaration."""
    entry = struct.pack("<HBHH", value_handle - 1, 0x0C, value_handle, uuid)
    return h4_l2cap(bytes([PC.ATT_READ_BY_TYPE_RSP, 7]) + entry, conn=conn)


def write_command(handle: int, value: bytes, conn: int = SHAKER_CONN) -> bytes:
    return h4_l2cap(bytes([PC.ATT_WRITE_CMD]) + struct.pack("<H", handle) + value, conn=conn)


def notification(handle: int, value: bytes, conn: int = SHAKER_CONN) -> bytes:
    return h4_l2cap(bytes([PC.ATT_HANDLE_VALUE_NOTIFY]) + struct.pack("<H", handle) + value, conn=conn)


def smp_pairing(code: int, io_cap: int, auth_req: int) -> bytes:
    return h4_l2cap(bytes([code, io_cap, 0x00, auth_req, 16, 0x01, 0x01]), cid=PC.L2CAP_CID_SMP)


def pcap(*h4_packets: bytes) -> bytes:
    out = struct.pack(">IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 2048, PC.LINKTYPE_BLUETOOTH_HCI_H4_WITH_PHDR)
    for packet in h4_packets:
        record = struct.pack(">I", isinstance(packet, Received)) + packet
        out += struct.pack(">IIII", 0, 0, len(record), len(record)) + record
    return out


def pcap_plain_h4(*h4_packets: bytes) -> bytes:
    """A little-endian pcap of link type 187: H4 packets without a direction."""
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, PC.LINKTYPE_BLUETOOTH_HCI_H4)
    for packet in h4_packets:
        out += struct.pack("<IIII", 0, 0, len(packet), len(packet)) + packet
    return out


def write_capture(tmp_path, *h4_packets: bytes, name: str = "capture.pcap") -> str:
    path = tmp_path / name
    path.write_bytes(pcap(*h4_packets))
    return str(path)


# What the phone receives when it discovers a shaker, and the traffic that follows.
DISCOVERY = (
    Received(characteristic(FFD1_HANDLE, 0xFFD1)),
    Received(characteristic(FFD2_HANDLE, 0xFFD2)),
)
FFD1_WRITE = write_command(FFD1_HANDLE, bytes([0x30, 0x02, 0xAA, 0xBB]))
FFD2_NOTIFY = Received(notification(FFD2_HANDLE, bytes([0x31, 0x00])))
START_ENCRYPTION = h4_command(PC.HCI_CMD_LE_START_ENCRYPTION, struct.pack("<H", SHAKER_CONN) + bytes(26))
ENCRYPTION_ON = h4_event(0x08, bytes([0x00]) + struct.pack("<H", SHAKER_CONN) + bytes([0x01]))


def run(capsys, *argv: str) -> str:
    assert PC.main(list(argv)) == 0
    return capsys.readouterr().out


# -- reading the container --------------------------------------------------

def test_ffd1_writes_are_extracted_with_their_direction(tmp_path, capsys):
    path = write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY, FFD1_WRITE, FFD2_NOTIFY)
    assert PC.build_handle_map(path) == {(SHAKER, PC.PEER): {FFD1_HANDLE: 0xFFD1, FFD2_HANDLE: 0xFFD2}}

    assert run(capsys, path, "--ffd1-only") == "30 02 aa bb\n"

    write_line, notify_line = run(capsys, path).splitlines()
    assert "-> WriteCmd" in write_line and "FFD1(input)" in write_line       # host to controller
    assert "<- Notify" in notify_line and "FFD2(output)" in notify_line      # controller to host


def test_a_capture_without_direction_headers_is_read_too(tmp_path, capsys):
    path = tmp_path / "plain.pcap"
    path.write_bytes(pcap_plain_h4(bytes(DISCOVERY[0]), bytes(DISCOVERY[1]), FFD1_WRITE, bytes(FFD2_NOTIFY)))
    assert run(capsys, str(path), "--ffd1-only") == "30 02 aa bb\n"
    assert all(event.direction is None for event in PC.iter_att(PC.read_capture(str(path))))


def test_a_connection_that_predates_the_capture_is_named_by_its_handle(tmp_path):
    path = write_capture(tmp_path, *DISCOVERY, FFD1_WRITE)
    assert list(PC.build_handle_map(path)) == [("conn-0x0040", PC.PEER)]


def test_a_connection_that_predates_the_capture_can_be_told_which_device_it_is(tmp_path, capsys):
    first = write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY, name="first-pairing.pcap")
    # the phone kept the bonded shaker connected: no connection event, no discovery
    later = write_capture(tmp_path, write_command(FFD1_HANDLE, b"\x01\x07\x01\x04", conn=0x005C),
                          name="commands.pcap")
    assert PC.main([later, "--handles-from", first]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and "conn-0x005c (1 ATT PDUs)" in captured.err

    assert run(capsys, later, "--handles-from", first, "--ffd1-only",
               "--connection", f"0x005c={SHAKER.upper()}") == "01 07 01 04\n"
    assert PC.summary(later, {})["unnamed_connections"] == 1
    assert PC.summary(later, {}, {0x005C: SHAKER})["unnamed_connections"] == 0


def test_a_connection_event_in_the_capture_overrides_the_given_name(tmp_path):
    path = write_capture(tmp_path, connected(SHAKER_CONN, WATCH), FFD1_WRITE)
    assert {event.peer for event in PC.iter_att(PC.read_capture(path), {SHAKER_CONN: SHAKER})} == {WATCH}


def test_a_128_bit_uuid_is_mapped_and_a_bluetooth_base_uuid_is_shortened(tmp_path, capsys):
    buttonless = PC.DFU_BUTTONLESS.to_bytes(16, "little")
    declaration = struct.pack("<HBH", 0x0023, 0x28, 0x0024) + buttonless
    long_ffd1 = ((0xFFD1 << 96) | PC.BLUETOOTH_BASE_UUID).to_bytes(16, "little")
    find_info = struct.pack("<H", FFD1_HANDLE) + long_ffd1
    path = write_capture(
        tmp_path, connected(SHAKER_CONN, SHAKER),
        Received(h4_l2cap(bytes([PC.ATT_READ_BY_TYPE_RSP, 21]) + declaration)),
        Received(h4_l2cap(bytes([PC.ATT_FIND_INFO_RSP, 2]) + find_info)),
    )
    assert PC.build_handle_map(path) == {(SHAKER, PC.PEER): {0x0024: PC.DFU_BUTTONLESS, FFD1_HANDLE: 0xFFD1}}
    out = run(capsys, path, "--map")
    assert "handle 0x0024 -> UUID 8ec90003-f315-4f60-9fb8-838830daea50  DFU(reboots!)" in out
    assert "handle 0x0010 -> UUID 0xffd1  FFD1(input)" in out


def test_all_names_every_pdu_and_shows_its_bytes(tmp_path, capsys):
    path = write_capture(tmp_path, connected(SHAKER_CONN, SHAKER),
                         h4_l2cap(bytes([0x02, 0x25, 0x01])), Received(h4_l2cap(bytes([0x03, 0x17, 0x00]))))
    out = run(capsys, path, "--all")
    assert "-> MtuReq         25 01" in out and "<- MtuRsp         17 00" in out


def test_an_l2cap_pdu_split_over_two_acl_packets_is_reassembled(tmp_path):
    whole = FFD1_WRITE[5:]                      # L2CAP header + ATT PDU
    first, rest = whole[:6], whole[6:]
    start = b"\x02" + struct.pack("<HH", (0b10 << 12) | SHAKER_CONN, len(first)) + first
    cont = b"\x02" + struct.pack("<HH", (0b01 << 12) | SHAKER_CONN, len(rest)) + rest
    # a packet in the other direction arrives between the two fragments
    path = write_capture(tmp_path, start, FFD2_NOTIFY, cont)
    events = list(PC.iter_att(PC.read_capture(path)))
    assert [e.opcode for e in events] == [PC.ATT_HANDLE_VALUE_NOTIFY, PC.ATT_WRITE_CMD]
    assert events[1].value == bytes([0x30, 0x02, 0xAA, 0xBB])


# -- several devices at once --------------------------------------------------

def test_the_same_handle_on_another_device_is_not_taken_for_ffd1(tmp_path, capsys):
    path = write_capture(
        tmp_path,
        connected(SHAKER_CONN, SHAKER), connected(WATCH_CONN, WATCH),
        *DISCOVERY,
        Received(characteristic(FFD1_HANDLE, 0x2A37, conn=WATCH_CONN)),     # the watch's own 0x0010
        write_command(FFD1_HANDLE, b"\x99\x99", conn=WATCH_CONN),            # a write to the watch
        FFD1_WRITE,
    )
    assert PC.smartshakers(PC.build_handle_map(path)) == [SHAKER]
    assert run(capsys, path, "--ffd1-only") == "30 02 aa bb\n"
    assert run(capsys, path, "--ffd1-only", "--device", WATCH) == ""


def test_the_phones_own_attributes_do_not_shadow_the_shakers(tmp_path, capsys):
    path = write_capture(
        tmp_path,
        connected(SHAKER_CONN, SHAKER),
        *DISCOVERY,
        characteristic(FFD1_HANDLE, 0x2A2B),                 # sent by the phone: its own 0x0010
        Received(write_command(FFD1_HANDLE, b"\x77")),       # the peer writes to the phone
        FFD1_WRITE,
    )
    hmap = PC.build_handle_map(path)
    assert hmap[(SHAKER, PC.PEER)][FFD1_HANDLE] == 0xFFD1
    assert hmap[(SHAKER, PC.PHONE)][FFD1_HANDLE] == 0x2A2B
    assert run(capsys, path, "--ffd1-only") == "30 02 aa bb\n"


def test_a_reused_connection_handle_belongs_to_the_new_device(tmp_path, capsys):
    path = write_capture(
        tmp_path,
        connected(SHAKER_CONN, SHAKER), *DISCOVERY, FFD1_WRITE, disconnected(SHAKER_CONN),
        connected(SHAKER_CONN, WATCH),
        write_command(FFD1_HANDLE, b"\x99\x99"),             # same numbers, another device
    )
    assert run(capsys, path, "--ffd1-only") == "30 02 aa bb\n"


def test_handles_can_come_from_the_capture_of_the_first_pairing(tmp_path, capsys):
    first = write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY, name="first-pairing.pcap")
    # iOS remembers the attributes: the later capture reconnects and writes, with no discovery
    later = write_capture(tmp_path, connected(0x0048, SHAKER),
                          write_command(FFD1_HANDLE, b"\x30\x00\x30", conn=0x0048), name="commands.pcap")
    assert run(capsys, later, "--ffd1-only") == ""
    assert run(capsys, later, "--ffd1-only", "--handles-from", first) == "30 00 30\n"


# -- link security ------------------------------------------------------------

def report(path: str, peer: str = SHAKER) -> PC.SecurityReport:
    return PC.security_reports(path)[peer]


def test_security_unencrypted_link(tmp_path):
    rep = report(write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY, FFD1_WRITE))
    assert not rep.paired and rep.att_writes == 1
    assert "UNENCRYPTED" in " ".join(rep.verdict())


def test_security_just_works_pairing_that_stores_a_bond(tmp_path, capsys):
    path = write_capture(
        tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY,
        smp_pairing(PC.SMP_PAIRING_REQ, io_cap=4, auth_req=0x0D),             # phone: KeyboardDisplay, bonding+MITM+SC
        Received(smp_pairing(PC.SMP_PAIRING_RSP, io_cap=3, auth_req=0x01)),   # device: NoInputNoOutput, bonding
        Received(h4_l2cap(bytes([PC.SMP_ENCRYPTION_INFO]) + bytes(16), cid=PC.L2CAP_CID_SMP)),
        START_ENCRYPTION, ENCRYPTION_ON, FFD1_WRITE,
    )
    rep = report(path)
    assert rep.paired and rep.keys_distributed and rep.start_encryption == 1 and rep.encryption_enabled == 1
    verdict = " ".join(rep.verdict())
    assert "Just Works" in verdict and "a bond is stored" in verdict

    out = run(capsys, path, "--security")
    assert out.startswith(f"device {SHAKER}\n")
    order = [out.index(text) for text in ("Pairing Request", "Pairing Response", "LTK handed over",
                                          "LE Start Encryption", "Encryption Change")]
    assert order == sorted(order)                                              # in capture order


def test_security_passkey_pairing(tmp_path):
    rep = report(write_capture(
        tmp_path, connected(SHAKER_CONN, SHAKER),
        smp_pairing(PC.SMP_PAIRING_REQ, io_cap=4, auth_req=0x05),
        Received(smp_pairing(PC.SMP_PAIRING_RSP, io_cap=0, auth_req=0x05)),   # device: DisplayOnly, MITM
    ))
    assert "a user must act" in " ".join(rep.verdict())


def test_security_existing_bond(tmp_path):
    rep = report(write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), START_ENCRYPTION, ENCRYPTION_ON, FFD1_WRITE))
    assert not rep.paired
    assert "EXISTING bond" in " ".join(rep.verdict())


def test_security_error_on_a_protected_attribute(tmp_path):
    error = Received(h4_l2cap(bytes([PC.ATT_ERROR_RSP, PC.ATT_WRITE_REQ]) + struct.pack("<H", FFD1_HANDLE) + bytes([0x0F])))
    rep = report(write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), error))
    assert rep.att_security_errors == 1
    assert "Insufficient Encryption" in rep.events[0]


def test_security_of_one_device_ignores_the_others(tmp_path, capsys):
    path = write_capture(
        tmp_path, connected(SHAKER_CONN, SHAKER), connected(WATCH_CONN, WATCH), *DISCOVERY, FFD1_WRITE,
        h4_command(PC.HCI_CMD_LE_START_ENCRYPTION, struct.pack("<H", WATCH_CONN) + bytes(26)),   # the watch encrypts
    )
    assert "UNENCRYPTED" in " ".join(report(path).verdict())
    assert "EXISTING bond" in " ".join(report(path, WATCH).verdict())
    out = run(capsys, path, "--security")                  # by default: the SmartShakers only
    assert SHAKER in out and WATCH not in out


# -- summary ------------------------------------------------------------------

def test_summary_counts_without_contents(tmp_path, capsys):
    path = write_capture(tmp_path, connected(SHAKER_CONN, SHAKER), *DISCOVERY, FFD1_WRITE, FFD2_NOTIFY,
                         START_ENCRYPTION, ENCRYPTION_ON,
                         smp_pairing(PC.SMP_PAIRING_REQ, io_cap=4, auth_req=0x01))
    counts = PC.summary(path, PC.build_handle_map(path))
    assert counts["records"] == 8 and counts["acl"] == 5 and counts["cmd"] == 1 and counts["event"] == 2
    assert counts["att_pdus"] == 4 and counts["smp_pdus"] == 1
    assert counts["att_writes"] == 1 and counts["att_notifications"] == 1
    assert counts["devices"] == 1 and counts["handles_mapped"] == 2 and counts["smartshakers"] == 1

    out = run(capsys, path, "--summary")
    assert "read down to ATT" in out
    assert "aa bb" not in out and SHAKER not in out          # no contents, no addresses


def test_summary_of_an_empty_capture(tmp_path, capsys):
    assert "empty capture" in run(capsys, write_capture(tmp_path), "--summary")
