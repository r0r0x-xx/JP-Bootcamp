"""Every telemetry packet the firmware builds. From worker.cpp:997..1487.

The octet order matters: the attack kit, the IDS and C3 reach into these
payloads by offset. Move a field and a lab stops teaching.
"""
from __future__ import annotations

import math
import struct
import time

from . import FIRMWARE_MAJOR, FIRMWARE_MINOR, FIRMWARE_PATCH, crypto, spp
from ._image_data import IMAGE_DATA
from .state import (FLASH_READ_MAX_BYTES, FLASH_WINDOW_BLOB, GS_STATION_LAT_E7,
                    GS_STATION_LON_E7, GS_STATION_RADIUS_M, SPACECRAFT_ID, Board)

TM_PING = 0x01
TM_RESETC = 0x02
TM_SEND_FW = 0x03
TM_SET_THRUSTER = 0x04
TM_SET_BEACON_RATE = 0x05
TM_BROADCAST_MSG = 0x06
TM_FLASH = 0x07
TM_SEND_TM = 0x08
TM_ERROR = 0x09
TM_AES_CONFIG = 0x0A
TM_FLASH_READ = 0x0B
TM_STATUS = 0x0C
TM_MISSION_MODE = 0x0D
TM_NAV = 0x0E
TM_PAYLOAD_STATUS = 0x0F
TM_DEBUG_CONFIG = 0x10
TM_GS_MODE = 0x11
TM_GS_ACCESS = 0x12
TM_GS_STATUS = 0x13
TM_GPS_OVERRIDE = 0x14
TM_IDS_EVENT = 0x20


def crc8(data: bytes) -> int:
    """Polynomial 0x07, zero seed, no reflection."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _fixed(value: float) -> bytes:
    """float_to_fixed(v, 100), little endian."""
    return struct.pack("<h", max(-32768, min(32767, int(value * 100.0))))


class Sensors:
    """The parts that are not fitted, answering as if they were. Values
    drift rather than jump, so a nominal capture raises no alerts."""

    def __init__(self, board: Board) -> None:
        self._board = board

    def accelerometer(self) -> tuple[float, float, float, float]:
        t = self._board.millis() / 1000.0
        return (0.02 * math.sin(t / 11.0),
                0.02 * math.cos(t / 13.0),
                1.0 + 0.01 * math.sin(t / 7.0),
                24.0 + 0.5 * math.sin(t / 60.0))

    def bme(self) -> tuple[float, float, float, float]:
        t = self._board.millis() / 1000.0
        press = 1008.0 + 0.6 * math.sin(t / 120.0)
        return (23.5 + 0.4 * math.sin(t / 90.0),
                press,
                44330.0 * (1.0 - (press / 1013.25) ** 0.1903),
                46.0 + 2.0 * math.sin(t / 150.0))


class Telemetry:
    def __init__(self, board: Board, counters: spp.Counters, emit) -> None:
        self.board = board
        self.counters = counters
        self._emit = emit
        self.sensors = Sensors(board)
        # worker.cpp:1113. Set by every refusal inside a handler, read once
        # per frame by the IDS event.
        self.handler_refused = False

    def _send(self, apid: int, data: bytes, *, force_cleartext: bool = False,
              sec_hdr_counter: int | None = None,
              group_flag: int = spp.GROUP_UNSEGMENTED) -> None:
        """telemetrySPPBuildPacketEx() then dispatchTelemetryPacket().

        The bypass is worker.cpp:707: with USB debug on the downlink is
        cleartext whatever the secure link says, so a before and after
        hexdump shows nothing while the exploit works. The STATUS flag is
        what to read, not the readability.
        """
        payload = data
        if self.board.secure_link_enabled and not (
                self.board.usb_debug_enabled or force_cleartext):
            enc = crypto.encode(data)
            if enc is None:
                return
            payload = enc
        rc, raw = spp.build_tm(self.counters, apid, payload,
                               sec_hdr_counter=sec_hdr_counter, flag=group_flag)
        if rc == spp.ERROR_NONE:
            self._emit(raw)

    def ping_ack(self) -> None:
        self._send(TM_PING, bytes([SPACECRAFT_ID, 0x41, 0x43, 0x4B, 0x00]))

    def ping_ack_secured(self, counter: int) -> None:
        """Always cleartext: the secondary-header pilot is structure only,
        with no crypto semantics."""
        self._send(TM_PING, bytes([SPACECRAFT_ID, 0x41, 0x43, 0x4B, 0x00]),
                   force_cleartext=True, sec_hdr_counter=counter)

    def ping_sync(self) -> None:
        self._send(TM_PING, bytes([SPACECRAFT_ID, 0x50, 0x77, 0x6E, 0x73,
                                   0x61, 0x74, 0x00]))

    def beacon(self) -> None:
        self._send(TM_PING, bytes([SPACECRAFT_ID, 0x42, 0x65, 0x61, 0x63,
                                   0x6F, 0x6E, 0x00]))

    def idle(self) -> None:
        self._send(spp.APID_IDLE,
                   bytes([0x48, 0x61, 0x63, 0x6B, 0x54, 0x68, 0x65,
                          0x57, 0x6F, 0x72, 0x6C, 0x64, 0x21, 0x00]))

    def version(self) -> None:
        self._send(TM_SEND_FW, bytes([SPACECRAFT_ID, FIRMWARE_PATCH,
                                      FIRMWARE_MINOR, FIRMWARE_MAJOR, 0x00]))

    def error(self, message: str) -> None:
        self.handler_refused = True
        self._send(TM_ERROR, message.encode("ascii", "replace")[:199] + b"\x00")

    def aes_status(self) -> None:
        self._send(TM_AES_CONFIG,
                   bytes([SPACECRAFT_ID, int(self.board.secure_link_enabled), 0]))

    def debug_status(self) -> None:
        """Cleartext, worker.cpp:1154: a reply about the link state that
        needs the link state to read would be useless."""
        b = self.board
        self._send(TM_DEBUG_CONFIG,
                   bytes([SPACECRAFT_ID, int(b.usb_debug_enabled),
                          int(b.secure_link_enabled), 0x01]),
                   force_cleartext=True)

    def sensor_frame(self) -> None:
        b = self.board
        x, y, z, t = self.sensors.accelerometer()
        tm, p, alt, hum = self.sensors.bme()
        body = bytes([SPACECRAFT_ID])
        for v in (x, y, z, t, tm, p, alt, hum):
            body += _fixed(v)
        self._send(TM_SEND_TM, body + bytes([b.thruster0, b.thruster1, 0x00]))

    def mission_status(self) -> None:
        """26 octets. Octet 2 is the flag byte lab 2.6 reads."""
        b = self.board
        nav = b.gps_read()
        body = bytes([SPACECRAFT_ID, b.mode, b.mission_status_flags(),
                      nav.status_byte(), (b.beacon_interval_ms // 1000) & 0xFF,
                      b.thruster0, b.thruster1, nav.satellites])
        body += struct.pack("<HHI", b.payload_forward_count & 0xFFFF,
                            b.last_payload_frequency & 0xFFFF,
                            b.uptime_s() & 0xFFFFFFFF)
        body += bytes([nav.utc_hour, nav.utc_minute, nav.utc_second,
                       nav.utc_day, nav.utc_month])
        body += struct.pack("<H", nav.utc_year)
        self._send(TM_STATUS, body + bytes([FIRMWARE_PATCH, FIRMWARE_MINOR,
                                            FIRMWARE_MAJOR]))

    def mission_mode(self) -> None:
        b = self.board
        self._send(TM_MISSION_MODE,
                   bytes([SPACECRAFT_ID, b.mode, int(b.payload_armed),
                          b.mission_status_flags()]))

    def payload_status(self) -> None:
        b = self.board
        body = bytes([SPACECRAFT_ID, b.mode, int(b.payload_armed),
                      int(b.secure_link_enabled)])
        body += struct.pack("<HH", b.last_payload_frequency & 0xFFFF,
                            b.payload_forward_count & 0xFFFF)
        self._send(TM_PAYLOAD_STATUS,
                   body + bytes([b.last_payload_length & 0xFF, 0x00]))

    def nav_snapshot(self) -> None:
        """Latitude at octet 3, longitude at 7, scaled 1e7, little endian.
        The IDS position-jump rule reads those offsets."""
        b = self.board
        nav = b.gps_read()
        x, y, z, t = self.sensors.accelerometer()
        body = bytes([SPACECRAFT_ID, nav.status_byte(), nav.satellites])
        body += struct.pack("<iii", nav.latitude_e7, nav.longitude_e7,
                            nav.altitude_cm)
        body += bytes([nav.utc_hour, nav.utc_minute, nav.utc_second,
                       nav.utc_day, nav.utc_month])
        body += struct.pack("<H", nav.utc_year)
        for v in (x, y, z, t):
            body += _fixed(v)
        self._send(TM_NAV, body)

    def gs_mode_status(self, requested_mode: int) -> None:
        b = self.board
        nav = b.gps_read()
        body = bytes([SPACECRAFT_ID, requested_mode, int(b.gs_mode_enabled),
                      b.gs_status_byte(nav), nav.status_byte()])
        body += struct.pack("<HH", b.gs_session_remaining_s() & 0xFFFF,
                            b.gs_handshake_remaining_s() & 0xFFFF)
        self._send(TM_GS_MODE, body)

    def gs_access_status(self, phase: int, auth_state: int) -> None:
        """The challenge sits at octet 5, little endian, behind the
        spacecraft id, phase, auth state and two status octets."""
        b = self.board
        nav = b.gps_read()
        body = bytes([SPACECRAFT_ID, phase & 0xFF, auth_state & 0xFF,
                      b.gs_status_byte(nav), nav.status_byte()])
        body += struct.pack("<IHH", b.gs_challenge & 0xFFFFFFFF,
                            b.gs_session_remaining_s() & 0xFFFF,
                            b.gs_handshake_remaining_s() & 0xFFFF)
        self._send(TM_GS_ACCESS, body)

    def gs_status(self) -> None:
        b = self.board
        nav = b.gps_read()
        body = bytes([SPACECRAFT_ID, b.gs_status_byte(nav), nav.status_byte()])
        body += struct.pack("<HH", b.gs_distance_report(nav),
                            b.gs_session_remaining_s() & 0xFFFF)
        body += struct.pack("<IH", b.gs_challenge & 0xFFFFFFFF,
                            b.gs_handshake_remaining_s() & 0xFFFF)
        body += struct.pack("<iiH", GS_STATION_LAT_E7, GS_STATION_LON_E7,
                            GS_STATION_RADIUS_M)
        self._send(TM_GS_STATUS, body)

    def flash_read(self, offset: int, read_len: int) -> None:
        """Four octets of header, the data, then a CRC-8 over the data.

        A request over the cap is answered with fewer octets and the real
        count, so a reader stepping by what it asked for leaves gaps.
        """
        blob_len = len(FLASH_WINDOW_BLOB)
        if read_len == 0:
            self.error("FLASH READ SIZE ZERO")
            return
        if offset >= blob_len:
            self.error("FLASH READ OOB")
            return
        copy_len = min(read_len, FLASH_READ_MAX_BYTES, blob_len - offset)
        chunk = FLASH_WINDOW_BLOB[offset:offset + copy_len]
        self._send(TM_FLASH_READ,
                   bytes([SPACECRAFT_ID, offset & 0xFF, (offset >> 8) & 0xFF,
                          copy_len]) + chunk + bytes([crc8(chunk)]))

    def flash_image(self) -> None:
        """The stock image walk, 16 octets at a time. The 100 ms delay is the
        firmware's, and it shifts every window after it."""
        total = len(IMAGE_DATA)
        chunks = (total + 15) // 16
        for i in range(chunks):
            off = i * 16
            remaining = total - off
            chunk = IMAGE_DATA[off:off + min(16, remaining)]
            body = bytes([SPACECRAFT_ID]) + struct.pack("<HHH", i, off, remaining)
            flag = (spp.GROUP_START if i == 0
                    else spp.GROUP_END if i == chunks - 1
                    else spp.GROUP_CONT)
            self._send(TM_FLASH, body + chunk + bytes([crc8(chunk)]),
                       group_flag=flag)
            time.sleep(0.1)
