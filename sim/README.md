# A FlatSat with no board

The bench is three pieces and a cable:

```
FlatSat --USB--> [ Space IDS ] --> PWNSAT-C3
```

This replaces the first one with a Python process. The other two do not
change, and neither do the attacks. `SOURCES.md` maps every behaviour to
the firmware line it came from.

## Start it

```sh
./run.sh
```

Two transports at once:

| | What it is | When |
|---|---|---|
| `127.0.0.1:5010` | the board's framing over TCP | no sensor, no device permissions, works on macOS |
| `/tmp/flatsat/tty` | a pseudo-terminal | what the Space IDS and C3 open |

```sh
export FLATSAT_HOST=1
python3 ../attacks/00_recon_apid_enum/00_recon_apid_enum_usb.py
```

With the sensor in the middle, which is the bench as the course runs it:

```sh
./run.sh --no-listen                               # terminal 1
../ids/run.sh run --port /tmp/flatsat/tty          # terminal 2
export FLATSAT_HOST=1                              # terminal 3
python3 ../attacks/02_command_injection/02_command_injection_usb.py
```

Two boards on one laptop:

```sh
./run.sh --symlink /tmp/fs1/tty --listen 127.0.0.1:5010
./run.sh --symlink /tmp/fs2/tty --listen 127.0.0.1:5020
```

## Setting a lab up

Defaults are the firmware's. These change the starting state, not the
difficulty:

```sh
./run.sh --gs-mode           # gate up. Lab 2.8 needs it
./run.sh --no-secure-link    # as lab 2.6 leaves it
./run.sh --usb-debug         # as an identifier sweep leaves it
./run.sh --position 43.0618,141.3545
```

`reset_bench.py` works against it unchanged:

```sh
FLATSAT_HOST=1 python3 ../attacks/lib/reset_bench.py
```

## What was measured

Ubuntu 24.04, Python 3.12.3, pyserial 3.5:

| | |
|---|---|
| protocol checks | 69 pass |
| attacks 00 to 08 | all run to completion |
| attack 09 | runs, reports no clean before/after. That is the script's own defect, reproduced faithfully. `SOURCES.md` has the cause and the fix |
| flash dump | 165 octets, and the lab 2.1 method finds the key in it |
| the pty | pyserial opens it at 921600, the sensor takes it exclusively |
| sensor in line | alerts fire while the attack runs |

```sh
./verify-linux.sh
python3 tests/test_protocol.py
```

On macOS the socket works and the pty does not: pyserial asks Darwin for
921600 with an ioctl a pty does not implement. The sensor and C3 therefore
need Linux, which is what the classroom VM is.

## What it is not

No USB device to enumerate, nothing to flash, no PCB, so labs 1.1 and 1.2
lose their first half. The text console with the SpaceCAN menus is not
implemented; this prints a log instead. It answers in about 20 ms where the
board takes about a second, so anything measuring latency measures the wrong
thing. The rest is in `SOURCES.md`.

## Why

Seven boards do not go round a room of seventy. It also turns day two's
loop, where a student fixes the firmware and proves the attack died, into
seconds with no cable. The cost is that the fix happens in Python rather
than in the C the board runs, so the blue-team half teaches the defect and
the reasoning rather than the toolchain.

## Layout

```
flatsat_sim/
  crypto.py      the secure link
  spp.py         the packet codec
  state.py       mission context, GPS, sensors, the flash window
  telemetry.py   every telemetry packet
  commands.py    the receive path, the gate, the IDS event channel
  link.py        the pty and the socket
  board.py       setup, loop, reboot
  cli.py         arguments
tests/test_protocol.py
SOURCES.md       firmware line for every behaviour, and what was found
verify-linux.sh  the whole bench, end to end
```
