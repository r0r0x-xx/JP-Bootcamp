"""CCSDS Space Packet Protocol, spacecraft side. From spp.cpp.

The USB framing is asymmetric:

    ground -> satellite   0xAA 0x55 <len:2> <SPP>
    satellite -> ground   0xAA <SPP>

The downlink has no length prefix, so a receiver has to trust the header.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

PRIMARY_HEADER_LEN = 6
SECONDARY_HEADER_LEN = 4
MAX_PAYLOAD_CHUNK = 200
CCSDS_VERSION = 0

SYNC = 0xAA
TC_PREFIX = b"\xAA\x55"

PTYPE_TM = 0
PTYPE_TC = 1

SECHEAD_NOPRESENT = 0
SECHEAD_PRESENT = 1

GROUP_CONT = 0b00
GROUP_START = 0b01
GROUP_END = 0b10
GROUP_UNSEGMENTED = 0b11

APID_IDLE = 0b1111111111

ERROR_NONE = 0
ERROR_PAYLOAD_LEN = -1
ERROR_PACKET_LEN = -2
ERROR_VERSION = -4


@dataclass
class SpacePacket:
    identification: int = 0
    sequence: int = 0
    length: int = 0
    data: bytearray = field(default_factory=lambda: bytearray(MAX_PAYLOAD_CHUNK))

    @property
    def apid(self) -> int:
        return self.identification & 0x7FF

    @property
    def sec_hdr(self) -> int:
        return (self.identification >> 11) & 0x01

    @property
    def type_(self) -> int:
        return (self.identification >> 12) & 0x01

    @property
    def seq_count(self) -> int:
        return self.sequence & 0x3FFF

    @property
    def data_len(self) -> int:
        """length + 1, the way every handler in worker.cpp computes it."""
        return self.length + 1


def unpack(buffer: bytes) -> tuple[int, SpacePacket | None]:
    """spp_unpack_packet(), including the copy it does not bound.

    The firmware reads length + 1 octets whether the buffer holds them or
    not. On the board the surplus is adjacent RAM; here it is zeros.
    """
    if len(buffer) < PRIMARY_HEADER_LEN:
        return ERROR_PACKET_LEN, None

    p = SpacePacket()
    p.identification = (buffer[0] << 8) | buffer[1]
    p.sequence = (buffer[2] << 8) | buffer[3]
    p.length = (buffer[4] << 8) | buffer[5]

    if ((p.identification >> 13) & 0x07) != CCSDS_VERSION:
        return ERROR_VERSION, None
    if p.length > MAX_PAYLOAD_CHUNK:
        return ERROR_PAYLOAD_LEN, None

    if p.length > 0:
        want = p.length + 1
        body = buffer[PRIMARY_HEADER_LEN:PRIMARY_HEADER_LEN + want]
        p.data[:want] = body.ljust(want, b"\x00")
    return ERROR_NONE, p


class Counters:
    """packet_counter in spp.cpp: one 14-bit count per direction, shared by
    every APID. The replay lab reads it."""

    def __init__(self) -> None:
        self.tm = 0
        self.tc = 0

    def next_tm(self) -> int:
        self.tm = (self.tm + 1) & 0x3FFF
        return self.tm


def build_tm(counters: Counters, apid: int, data: bytes,
             *, sec_hdr_counter: int | None = None,
             flag: int = GROUP_UNSEGMENTED) -> tuple[int, bytes]:
    """spp_tm_build_packet(), or its _secured variant when given a counter."""
    sechdr = b""
    sec_flag = SECHEAD_NOPRESENT
    if sec_hdr_counter is not None:
        sechdr = struct.pack(">I", sec_hdr_counter & 0xFFFFFFFF)
        sec_flag = SECHEAD_PRESENT

    body = sechdr + data
    if not body or len(body) > MAX_PAYLOAD_CHUNK:
        return ERROR_PAYLOAD_LEN, b""

    ident = (CCSDS_VERSION << 13) | (PTYPE_TM << 12) | (sec_flag << 11) | (apid & 0x7FF)
    seq = (flag << 14) | counters.next_tm()
    return ERROR_NONE, struct.pack(">HHH", ident, seq, len(body) - 1) + body


def frame_tm(raw_spp: bytes) -> bytes:
    return bytes([SYNC]) + raw_spp


def deframe_tc(stream: bytes) -> tuple[list[bytes], bytes]:
    """Frames found, and the tail that cannot be decided yet."""
    out: list[bytes] = []
    off = 0
    while off < len(stream):
        if stream[off:off + 2] != TC_PREFIX:
            off += 1
            continue
        if len(stream) - off < 4:
            break
        n = int.from_bytes(stream[off + 2:off + 4], "big")
        if len(stream) - off < 4 + n:
            break
        out.append(stream[off + 4:off + 4 + n])
        off += 4 + n
    return out, stream[off:]
