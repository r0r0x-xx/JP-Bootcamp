#!/usr/bin/env python3
"""Lab 1.7: take 03_frames_ccsds.bin apart as CCSDS.

    python3 challenges/decode.py challenges/03_frames_ccsds.bin

Headers are in clear, so that much reads with no key at all. So does APID
0x020, the board's own event channel, which is cleartext on purpose: a
detector that needed the spacecraft's key would go blind the day that key
was lost.

The rest is AES-128-ECB and stays shut until lab 1.9 takes the key off the
firmware image. Once you have it:

    python3 challenges/decode.py challenges/03_frames_ccsds.bin --key <16 chars>

Nothing transmits. This reads a file.
"""
from __future__ import annotations

import argparse
import pathlib
import struct
import sys

PRIMARY_HEADER_LEN = 6
BLOCK = 16

APIDS = {0x01: "PING", 0x08: "SEND_TM", 0x0C: "STATUS",
         0x0E: "NAV", 0x20: "IDS_EVENT"}

GROUP_FLAGS = {0b00: "cont", 0b01: "first", 0b10: "last", 0b11: "unsegmented"}

# ids_events.h
IDS_ORIGINS = {0x00: "radio", 0x01: "usb", 0x02: "isl"}
IDS_RESULTS = {0x00: "ok", 0x01: "spp-error", 0x02: "decrypt-fail",
               0x03: "gate-reject", 0x04: "unknown-apid",
               0x05: "payload-error", 0x06: "source-reject"}
IDS_FLAGS = [(0x01, "executed"), (0x02, "encrypted"), (0x04, "sec-header"),
             (0x08, "crc-bad"), (0x10, "payload-armed")]

# mission.h
MISSION_MODES = {0x00: "safe", 0x01: "nominal", 0x02: "payload",
                 0x03: "science", 0x04: "contingency"}
STATUS_FLAGS = [(0x01, "bme-ok"), (0x02, "acc-ok"), (0x04, "gps-uart-ok"),
                (0x08, "gps-fix"), (0x10, "secure-link"),
                (0x20, "payload-armed"), (0x40, "usb-debug"),
                (0x80, "gps-nmea")]
GPS_FLAGS = [(0x01, "uart-ok"), (0x02, "connected"), (0x04, "nmea"),
             (0x08, "fix"), (0x10, "time")]


def named_bits(value: int, table) -> str:
    on = [name for bit, name in table if value & bit]
    return " ".join(on) if on else "none"


# --------------------------------------------------------------- the header

class Packet:
    def __init__(self, raw: bytes, offset: int) -> None:
        ident, seq, length = struct.unpack_from(">HHH", raw, offset)
        self.offset = offset
        self.version = (ident >> 13) & 0b111
        self.type_ = (ident >> 12) & 0b1
        self.sec_hdr = (ident >> 11) & 0b1
        self.apid = ident & 0x7FF
        self.group_flag = (seq >> 14) & 0b11
        self.seq_count = seq & 0x3FFF
        self.data_length = length
        # DATA LENGTH is octets minus one. People get this field wrong
        # first, every time.
        self.payload = raw[offset + PRIMARY_HEADER_LEN:
                           offset + PRIMARY_HEADER_LEN + length + 1]
        self.total = PRIMARY_HEADER_LEN + length + 1

    @property
    def name(self) -> str:
        return APIDS.get(self.apid, "unknown")

    @property
    def complete(self) -> bool:
        return len(self.payload) == self.data_length + 1

    def header_line(self) -> str:
        return (f"{self.offset:5d}  0x{self.apid:03X} {self.name:<10} "
                f"{'TC' if self.type_ else 'TM'} seq={self.seq_count:<6} "
                f"{len(self.payload):3d} octets  "
                f"{GROUP_FLAGS.get(self.group_flag, '?')}"
                f"{'  sec-hdr' if self.sec_hdr else ''}")


def walk(raw: bytes):
    offset = 0
    while offset + PRIMARY_HEADER_LEN <= len(raw):
        p = Packet(raw, offset)
        yield p
        if p.total <= 0:
            return
        offset += p.total


# ------------------------------------------------------------- the payloads

def decode_ids_event(payload: bytes) -> list[str]:
    if len(payload) < 15:
        return [f"short event, {len(payload)} octets"]
    (ver, origin, apid, length, seq,
     rssi, snr, result, mode, flags) = struct.unpack(">BBHHHhhBBB", payload[:15])
    out = [f"version {ver}",
           f"about apid 0x{apid:03X} ({APIDS.get(apid, 'unknown')}), "
           f"{length} octets, seq {seq}",
           f"arrived over {IDS_ORIGINS.get(origin, origin)}",
           f"result {IDS_RESULTS.get(result, result)}",
           f"mission mode {MISSION_MODES.get(mode, mode)}",
           f"flags {named_bits(flags, IDS_FLAGS)}"]
    if origin == 0x00:
        out.append(f"rssi {rssi / 10:.1f} dBm, snr {snr / 10:.1f} dB")
    return out


def decode_status(body: bytes) -> list[str]:
    if len(body) < 26:
        return [f"short status, {len(body)} octets"]
    forwards, freq, uptime = struct.unpack_from("<HHI", body, 8)
    return [f"spacecraft {body[0]}, mode {MISSION_MODES.get(body[1], body[1])}",
            f"flags {named_bits(body[2], STATUS_FLAGS)}",
            f"gps {named_bits(body[3], GPS_FLAGS)}, {body[7]} satellites",
            f"beacon {body[4]} s, thrusters {body[5]} and {body[6]}",
            f"payload forwards {forwards}, last {freq} MHz",
            f"uptime {uptime} s",
            f"firmware {body[25]}.{body[24]}.{body[23]}"]


def decode_nav(body: bytes) -> list[str]:
    if len(body) < 15:
        return [f"short nav, {len(body)} octets"]
    lat, lon, alt = struct.unpack_from("<iii", body, 3)
    out = [f"gps {named_bits(body[1], GPS_FLAGS)}, {body[2]} satellites",
           f"position {lat / 1e7:.7f}, {lon / 1e7:.7f}  altitude {alt / 100:.1f} m"]
    if len(body) >= 23:
        h, m, s, day, month = body[15:20]
        year = struct.unpack_from("<H", body, 20)[0]
        out.append(f"utc {year:04d}-{month:02d}-{day:02d} {h:02d}:{m:02d}:{s:02d}")
    return out


#: Eight signed 16-bit fields, each the reading times 100
#: (telemetrySPPPackFillFloatToBuffer, worker.cpp:959). Three of them do not
#: fit: the accelerometer reports milligravities, pressure is in hPa, and
#: altitude is in metres, so times 100 runs past 32767 and wraps. The sign
#: and the magnitude after that are meaningless, which is why they are
#: printed raw as well as scaled rather than dressed up as a reading.
SEND_TM_FIELDS = [("accel x", "mg", True), ("accel y", "mg", True),
                  ("accel z", "mg", True), ("accel temp", "C", False),
                  ("temperature", "C", False), ("pressure", "hPa", True),
                  ("altitude", "m", True), ("humidity", "%", False)]


def decode_send_tm(body: bytes) -> list[str]:
    if len(body) < 20:
        return [f"short telemetry, {len(body)} octets"]
    out = []
    for raw, (name, unit, overflows) in zip(struct.unpack_from("<8h", body, 1),
                                            SEND_TM_FIELDS):
        note = "  <- times 100 overflowed int16" if overflows else ""
        out.append(f"{name:<12} {raw / 100.0:>10.2f} {unit:<4} "
                   f"raw {raw:>7d}{note}")
    out.append(f"thrusters    {body[17]} and {body[18]}")
    return out


def decode_ping(body: bytes) -> list[str]:
    text = bytes(body[1:]).split(b"\x00")[0].decode("ascii", "replace")
    return [f"spacecraft {body[0]}, {text!r}"]


PAYLOAD_DECODERS = {0x0C: decode_status, 0x0E: decode_nav,
                    0x08: decode_send_tm, 0x01: decode_ping}


# ---------------------------------------------------------------- the cipher

def load_key(text: str) -> bytes:
    """Sixteen characters, or thirty-two hex digits."""
    raw = text.strip()
    try:
        key = bytes.fromhex(raw)
    except ValueError:
        key = raw.encode()
    if len(key) != BLOCK:
        sys.exit(f"the key is {len(key)} octets; AES-128 needs 16")
    return key


def decrypt(payload: bytes, key: bytes) -> bytes | None:
    """The firmware's wrapper: AES-128-ECB, and inside it two octets of
    big-endian length then the plaintext, zero padded to a block."""
    if not payload or len(payload) % BLOCK:
        return None
    try:
        from Cryptodome.Cipher import AES
    except ImportError:
        try:
            from Crypto.Cipher import AES
        except ImportError:
            sys.exit("no AES available. apt install python3-pycryptodome")
    plain = AES.new(key, AES.MODE_ECB).decrypt(payload)
    n = (plain[0] << 8) | plain[1]
    if n > len(plain) - 2:
        return None
    return plain[2:2 + n]


# ------------------------------------------------------------------- output

def hexdump(data: bytes, indent: str = "         ", width: int = 16) -> str:
    rows = []
    for i in range(0, len(data), width):
        chunk = data[i:i + width]
        hx = " ".join(f"{b:02x}" for b in chunk)
        txt = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        rows.append(f"{indent}{i:04x}  {hx:<{width * 3}} |{txt}|")
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", nargs="?",
                    default=str(pathlib.Path(__file__).parent / "03_frames_ccsds.bin"))
    ap.add_argument("--key", help="the link key, 16 characters or 32 hex "
                                  "digits. Lab 1.9 is where you get it")
    ap.add_argument("--apid", type=lambda x: int(x, 0),
                    help="only this application identifier")
    ap.add_argument("--hexdump", action="store_true",
                    help="the octets of every payload")
    ap.add_argument("--quiet", action="store_true", help="the table only")
    args = ap.parse_args()

    path = pathlib.Path(args.capture)
    if not path.exists():
        sys.exit(f"{path}: not found")
    raw = path.read_bytes()
    key = load_key(args.key) if args.key else None

    print(f"{path.name}: {len(raw)} octets\n")
    print("  off   apid  name       dir seq       length    grouping")
    print("  " + "-" * 62)

    counts: dict[int, int] = {}
    consumed = 0
    opened = encrypted = truncated = 0

    for p in walk(raw):
        consumed = p.offset + p.total
        counts[p.apid] = counts.get(p.apid, 0) + 1
        if not p.complete:
            truncated += 1
        if args.apid is not None and p.apid != args.apid:
            continue

        print("  " + p.header_line())
        if args.quiet:
            continue

        body, label = None, None
        if p.apid == 0x20:
            body, label = p.payload, "cleartext"
        elif key is not None:
            body = decrypt(p.payload, key)
            label = "decrypted" if body is not None else None
            if body is None:
                print("         payload did not decrypt with that key")

        if body is None:
            encrypted += 1
            if p.apid != 0x20:
                print(f"         {len(p.payload)} octets, AES-128-ECB. "
                      f"Lab 1.9 opens this")
        else:
            opened += 1
            lines = (decode_ids_event(body) if p.apid == 0x20
                     else PAYLOAD_DECODERS.get(p.apid, lambda b: [])(body))
            for line in lines:
                print(f"         {line}")
        if args.hexdump:
            print(hexdump(body if body is not None else p.payload))
        print()

    print(f"\n  {sum(counts.values())} packets, "
          f"{len(counts)} application identifiers, {consumed} of {len(raw)} "
          f"octets accounted for")
    for apid in sorted(counts):
        print(f"    0x{apid:03X}  {APIDS.get(apid, 'unknown'):<10} "
              f"{counts[apid]:3d}")
    if truncated:
        print(f"  {truncated} packets declare more than the file holds")
    if consumed != len(raw):
        print(f"  {len(raw) - consumed} octets left over: the last packet "
              f"is cut short, or an offset is wrong")
    if not args.quiet:
        print(f"\n  {opened} payload{'' if opened == 1 else 's'} read, "
              f"{encrypted} still shut")
        if key is None and encrypted:
            print("  The headers route the traffic and the payloads do not "
                  "open.\n  That split is the lesson. --key once lab 1.9 "
                  "hands you one.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
