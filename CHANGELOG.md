# Changelog

## Unreleased

### Added

**`sim/`, a FlatSat with no board.** The firmware's observable behaviour in
Python, served on a pseudo-terminal and on a socket, so the attacks, the
Space IDS and PWNSAT-C3 connect to it unchanged. `sim/SOURCES.md` maps every
behaviour to the firmware line it came from, and lists what it does not
reproduce: USB enumeration, flashing, the PCB, the text console, and the
timing.

Verified on Ubuntu 24.04 with `python3-serial` and `python3-pycryptodome`:
69 protocol checks, attacks 00 to 08 running to completion, a 165-octet
flash dump with the link key in it, pyserial opening the pty at 921600, and
the sensor raising alerts with the attack running through it.
`sim/verify-linux.sh` runs all of that.

**`challenges/decode.py`.** Takes `03_frames_ccsds.bin` apart as CCSDS. With
no key it does what lab 1.7 asks: headers, counts and the cleartext event
channel. With `--key` it opens the rest, which is where lab 1.9 leaves a
student. Verified against the file: 28 packets, 661 of 661 octets.

### Found while writing it

- **Attack 09 cannot complete its chain**, on the simulator or on a board.
  It sends step 3 encrypted while step 2 has just turned USB debug on, so
  the board reads that frame as cleartext and the gate never sees the zero
  octet it needs. One argument fixes it; `sim/SOURCES.md` has the detail.
  Not applied.
- **Attack 07 reads its flags out of ciphertext.** `secure_link_bit()` is
  handed the raw payload rather than the decrypted one, so the flag it
  presents as the definitive check is a coin toss while the link is up. The
  lab still reaches the right conclusion by another route.
- **An identifier sweep moves the spacecraft.** Attack 00 probes
  `DEBUG_CONFIG`, which turns USB debug on; from there every encrypted
  command is read as cleartext, and `GPS_OVERRIDE` accepts 16 ciphertext
  octets as a position. `reset_bench.py` already exists for it, and this is
  the four-step cause behind a symptom that shows up in a later lab.
- **`SEND_TM` cannot be read as a measurement.** Eight readings packed as
  signed 16-bit times one hundred; the accelerometer, pressure and altitude
  fields overflow. `challenges/decode.py` prints raw beside scaled rather
  than dressing the wrapped value up as a reading.

## v1.0 — 9 November 2026

The bench for the two-day workshop, verified on both architectures the room
will bring.

### Verified

Run end to end on Ubuntu, on both `arm64` and `amd64`: install, flashing, the
radio-off banner, the sensor's test suite, labs 1.5 and 1.6 from capture to
frames, the three components in line, the ten attacks, PWNSAT-C3, and both
days of labs in full.

The course firmware is frozen as
`firmware/binaries/flatsat-course-noradio-v1.0.5.uf2`, SHA-256 `650c363a…`.
Neither radio transceiver can transmit: the driver is not in the binary, which
`firmware/verify.sh` checks by counting symbols rather than by assertion.

### What this release fixed

**Three labs looked broken and were not.** The board refuses in plain words
inside an `ERROR` frame, APID `0x09`, ASCII, and the scripts were discarding
it. Lab 2.2 was polling the wrong packet for its own result. Lab 2.4 cannot
run from the default state, because the gate checks range before identity.
Attacks `01`, `02` and `04` now print what the board said.

**PWNSAT-C3 was packaged from the wrong source copy.** `ids_link.py` and five
changes to `app.py` were missing. That is the transport that connects the
console to the sensor. Without it C3 fell back to `radio` and the three
components could not run at once.

**Every rule now has a capture that proves it.** There were fifteen rules and
eleven captures, so `unauthenticated-tc`, `runt-frame` and
`sequence-regression` could not be demonstrated without a board.
`ids/tests/test_replay_coverage.py` fails if that gap reopens.

**The LoRa receiver ships built**, six `.deb` packages, one per Ubuntu release
and architecture, because the module links against the GNU Radio runtime and
each release carries a different soname. Each one was installed into a clean
container of its own release and made to decode the capture to the twenty-eight
packets known to be in it. Students compile nothing.

### Known and open

- `install.sh` accepts a broken `.venv`, because it only checks whether the
  directory exists. If `source .venv/bin/activate` reports a missing file,
  delete the directory and run it again.
- `install.sh` warns when run as root and then continues, which puts *root* in
  `dialout` and builds the environment as root. Run it as the account that
  will use the board.
- Seven of the ten attacks still discard the board's `ERROR` text. Doing it in
  `lib/flatsat.py` would fix all ten at once.
- The board has stuck twice with no root cause, once answering nothing and once
  heartbeating but ignoring commands. A power cycle recovers it every time.

### Not in this repository

The final exercise. Its answer key is in it, its two images are 60 MB each and
over GitHub's file limit, and its source tree vendors the whole of cFS and
CryptoLib. It travels on the USB stick.
