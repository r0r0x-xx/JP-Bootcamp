"""setup(), loop(), and the reboot in between.

The firmware runs this on two cores, with core 1 doing nothing but reading
USB. One select loop is the same thing from outside.
"""
from __future__ import annotations

import select
import time

from . import FIRMWARE_MAJOR, FIRMWARE_MINOR, FIRMWARE_PATCH, crypto, spp
from .commands import BoardReset, CommandHandler, SOURCE_USB
from .link import SerialLink, SocketLink
from .state import (BEACON_INTERVAL_MS, IDLE_INTERVAL_MS, NAV_INTERVAL_MS,
                    SYNC_INTERVAL_MS, TM_INTERVAL_MS, Board)
from .telemetry import TM_IDS_EVENT, Telemetry

RADIO_STATE_STR = "disabled (held in reset, course build)"
RESET_SECONDS = 2.0


class Timer:
    """timeout_worker_t: fires when millis() - previous > interval, so the
    first tick lands one interval after boot."""

    def __init__(self, interval_ms: int) -> None:
        self.interval = interval_ms
        self.previous = 0

    def due(self, now_ms: int) -> bool:
        if now_ms - self.previous > self.interval:
            self.previous = now_ms
            return True
        return False


class FlatSatSim:
    def __init__(self, *, symlink: str | None = None, quiet: bool = False,
                 reset_seconds: float = RESET_SECONDS,
                 state: Board | None = None,
                 serial_link: bool = True,
                 listen: tuple[str, int] | None = None) -> None:
        self.link = SerialLink(symlink) if serial_link else None
        self.socket_link = SocketLink(*listen) if listen else None
        self.quiet = quiet
        self.reset_seconds = reset_seconds
        self.frames_in = 0
        self.frames_out = 0
        self._build(state)

    @property
    def _links(self) -> list:
        return [l for l in (self.link, self.socket_link) if l is not None]

    def _build(self, state: Board | None = None) -> None:
        self.board = state or Board()
        self.counters = spp.Counters()
        self.tm = Telemetry(self.board, self.counters, self._emit)
        self.handler = CommandHandler(self.board, self.tm, self.log)
        self.timers = {
            "tm": Timer(TM_INTERVAL_MS),
            "nav": Timer(NAV_INTERVAL_MS),
            "sync": Timer(SYNC_INTERVAL_MS),
            "idle": Timer(IDLE_INTERVAL_MS),
            "beacon": Timer(BEACON_INTERVAL_MS),
        }

    def log(self, message: str) -> None:
        if not self.quiet:
            print(f"[{self.board.uptime_s():6d}s] {message}", flush=True)

    def _emit(self, raw_spp: bytes) -> None:
        self.frames_out += 1
        framed = spp.frame_tm(raw_spp)
        for link in self._links:
            link.write(framed)

    def _emit_ids_event(self, payload: bytes) -> None:
        """Cleartext: an IDS must not need the spacecraft's key to see that a
        frame arrived."""
        rc, raw = spp.build_tm(self.counters, TM_IDS_EVENT, payload)
        if rc == spp.ERROR_NONE:
            self._emit(raw)

    def banner(self, port: str | None, endpoint: str | None) -> None:
        b = self.board
        nav = b.gps_read()
        out = ["",
               "  FlatSat, simulated. No board, no USB, no radio.",
               f"  firmware        {FIRMWARE_MAJOR}.{FIRMWARE_MINOR}."
               f"{FIRMWARE_PATCH}, ported from firmware/Firmware",
               f"  [INFO] Radio: {RADIO_STATE_STR}"]
        if port:
            out.append(f"  serial port     {port}")
            if self.link and self.link.symlink:
                out.append(f"  stable path     {self.link.symlink}")
        if endpoint:
            out.append(f"  socket          {endpoint}")
        out += [f"  secure link     {'on' if b.secure_link_enabled else 'off'}",
                f"  gs mode         {'on' if b.gs_mode_enabled else 'off'}",
                f"  position        {nav.latitude_e7 / 1e7:.4f}, "
                f"{nav.longitude_e7 / 1e7:.4f}  "
                f"({b.gs_distance_report(nav)} m from the station)",
                f"  cipher          "
                f"{'library' if crypto.HAVE_LIBRARY else 'pure python'}",
                "", "  Point the attacks at it:"]
        if endpoint:
            out.append(f"    export FLATSAT_HOST={endpoint}")
        elif self.link and self.link.symlink:
            out.append(f"    export FLATSAT_PORT={self.link.symlink}")
        if port and self.link and self.link.symlink:
            out += ["  Or put the sensor in the middle, the way the bench runs:",
                    "    (restart with --no-listen so the sensor can have 5010)",
                    f"    ids/run.sh run --port {self.link.symlink}",
                    "    export FLATSAT_HOST=1"]
        print("\n".join(out) + "\n", flush=True)

    def run(self) -> int:
        port = self.link.open() if self.link else None
        endpoint = self.socket_link.open() if self.socket_link else None
        self.banner(port, endpoint)
        try:
            while True:
                try:
                    self._iterate()
                except BoardReset as exc:
                    self._reboot(exc)
        except KeyboardInterrupt:
            print("", flush=True)
            self.log("[INFO] stopped")
            return 0
        finally:
            for link in self._links:
                link.close()
            if self.link:
                self.link.remove_symlink()

    def _iterate(self) -> None:
        # 20 ms: a reply looks immediate and an idle board costs nothing. The
        # real board answers on a 1 Hz service tick, and the attack kit waits
        # for a window rather than a deadline, so answering sooner is fine.
        watch: list = []
        if self.link and self.link.master_fd >= 0:
            watch.append(self.link.master_fd)
        if self.socket_link:
            watch.extend(self.socket_link.selectable())
        if watch:
            try:
                select.select(watch, [], [], 0.02)
            except (OSError, ValueError):
                time.sleep(0.02)
        else:
            time.sleep(0.02)

        for link in self._links:
            for frame in link.read_frames(spp.deframe_tc):
                self.frames_in += 1
                event = self.handler.handle_frame(frame, SOURCE_USB)
                if event is not None:
                    self._emit_ids_event(event)

        self._service_timers()

    def _service_timers(self) -> None:
        now = self.board.millis()
        if self.timers["tm"].due(now):
            self.tm.sensor_frame()
        if self.timers["nav"].due(now):
            self.tm.nav_snapshot()
        # The beacon only runs once a telecommand has changed its rate.
        beacon = self.timers["beacon"]
        if self.board.beacon_interval_ms != BEACON_INTERVAL_MS:
            beacon.interval = self.board.beacon_interval_ms
            if beacon.due(now):
                self.tm.beacon()
        if self.timers["sync"].due(now):
            self.tm.ping_sync()
        if self.timers["idle"].due(now):
            self.tm.idle()

    def _reboot(self, exc: BoardReset) -> None:
        print("", flush=True)
        self.log(f"[WARN] reboot ({'commanded' if exc.commanded else 'fault'}): "
                 f"{exc.reason}")

        fault_resets = self.board.fault_resets
        command_resets = self.board.command_resets

        if self.link:
            self.link.close()
        if self.socket_link:
            self.socket_link.drop_clients()
        time.sleep(self.reset_seconds)

        # A fresh object, not cleared fields: what a reboot proves is that
        # nothing volatile survived.
        self._build()
        self.board.fault_resets = fault_resets + (0 if exc.commanded else 1)
        self.board.command_resets = command_resets + (1 if exc.commanded else 0)

        port = self.link.open() if self.link else "socket"
        self.log(f"[INFO] back up on {port}")
        self.log(f"[INFO] Radio: {RADIO_STATE_STR}")
        self.log(f"[INFO] reboots: {self.board.command_resets} commanded, "
                 f"{self.board.fault_resets} by fault")


def run_once(frames: list[bytes], *, state: Board | None = None) -> list[bytes]:
    """Feed frames to a board with no transport and collect what comes back."""
    out: list[bytes] = []
    board = state or Board()
    counters = spp.Counters()
    tm = Telemetry(board, counters, out.append)
    handler = CommandHandler(board, tm, lambda m: None)
    for f in frames:
        try:
            event = handler.handle_frame(f, SOURCE_USB)
        except BoardReset:
            out.append(b"")          # the board went away here
            continue
        if event is not None:
            rc, raw = spp.build_tm(counters, TM_IDS_EVENT, event)
            if rc == spp.ERROR_NONE:
                out.append(raw)
    return out
