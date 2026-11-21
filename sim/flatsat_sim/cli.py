"""Command line for the simulated FlatSat."""
from __future__ import annotations

import argparse
import sys

from .board import RESET_SECONDS, FlatSatSim
from .state import Board

DEFAULT_SYMLINK = "/tmp/flatsat/tty"


def _position(text: str) -> tuple[int, int]:
    try:
        lat, lon = (float(p) for p in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("expected lat,lon, e.g. 35.7122,139.7038")
    return int(round(lat * 1e7)), int(round(lon * 1e7))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="flatsat-sim",
        description="A FlatSat with no board.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  flatsat-sim                          one board, socket and pty
  flatsat-sim --gs-mode                gate up, which lab 2.8 needs
  flatsat-sim --symlink /tmp/fs2/tty --listen 127.0.0.1:5020
""")
    ap.add_argument("--symlink", default=DEFAULT_SYMLINK,
                    help=f"stable path for the port (default {DEFAULT_SYMLINK})")
    ap.add_argument("--no-symlink", action="store_true",
                    help="use the raw /dev/pts path")
    ap.add_argument("--listen", default="127.0.0.1:5010", metavar="HOST:PORT",
                    help="also serve on a socket (default 127.0.0.1:5010, "
                         "which is what FLATSAT_HOST=1 means)")
    ap.add_argument("--no-listen", action="store_true",
                    help="no socket. Use this when the Space IDS is in the "
                         "middle, because the sensor wants 5010")
    ap.add_argument("--no-serial", action="store_true", help="socket only")
    ap.add_argument("--quiet", action="store_true", help="no console log")
    ap.add_argument("--reset-seconds", type=float, default=RESET_SECONDS,
                    help=f"port downtime after a reboot (default {RESET_SECONDS})")

    g = ap.add_argument_group("starting state",
                             "Defaults are the firmware's. These set a lab "
                             "up, not make one easier.")
    g.add_argument("--gs-mode", action="store_true",
                   help="boot with the gate up. Lab 2.8 needs it")
    g.add_argument("--no-secure-link", action="store_true",
                   help="boot with the secure link off, as lab 2.6 leaves it")
    g.add_argument("--usb-debug", action="store_true",
                   help="boot with USB debug on, as a sweep leaves it")
    g.add_argument("--position", type=_position, metavar="LAT,LON",
                   help="boot somewhere other than the course default")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    board = Board()
    if args.gs_mode:
        # Set directly: the command itself would refuse, because the course
        # position is outside the station's radius. That is lab 2.3.
        board.gs_mode_enabled = True
    if args.no_secure_link:
        board.secure_link_enabled = False
    if args.usb_debug:
        board.usb_debug_enabled = True
    if args.position:
        lat, lon = args.position
        board.gps_set_override(lat, lon, board.gps_override.altitude_cm,
                               board.gps_override.satellites)

    listen = None
    if not args.no_listen:
        host, _, port = args.listen.rpartition(":")
        listen = (host or "127.0.0.1", int(port))

    if args.no_serial and listen is None:
        print("nothing to serve: --no-serial with --no-listen leaves no way in.",
              file=sys.stderr)
        return 2

    sim = FlatSatSim(symlink=None if args.no_symlink else args.symlink,
                     quiet=args.quiet, reset_seconds=args.reset_seconds,
                     state=board, serial_link=not args.no_serial, listen=listen)
    try:
        return sim.run()
    except OSError as exc:
        print(f"could not start: {exc}", file=sys.stderr)
        if listen:
            print(f"  if the Space IDS already has {listen[0]}:{listen[1]}, "
                  "start this with --no-listen", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
