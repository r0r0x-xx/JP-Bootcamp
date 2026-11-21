# Where each behaviour came from

Every decision here is a port of a place in `firmware/Firmware`. When the
firmware changes, this is the list to walk.

| Simulator | Firmware | What |
|---|---|---|
| `crypto.py` | `secure_link.cpp` | AES-128-ECB, two-octet big-endian length, zero padding |
| `crypto.KEY` | `secure_link.cpp:24` | `PWNsatLabKey1234` |
| `spp.unpack` | `spp_unpack_packet` | Including the copy it does not bound |
| `spp.build_tm` | `spp_tm_build_packet` | One 14-bit counter shared by every TM APID |
| `spp.deframe_tc` | `usbCDC.cpp` | `0xAA 0x55 <len:2>` up, `0xAA` down |
| `state.Board` | `worker.cpp:110` | mission_ctx |
| `state.COURSE_GPS_*` | `sensors.cpp:387` | 35.7122, 139.7038, override active from boot |
| `state.GS_STATION_*` | `worker.cpp:168` | Sapporo, 35 km radius |
| `state.gs_distance_m` | `worker.cpp:359` | The equirectangular approximation, kept as it is |
| `state.FLASH_WINDOW_BLOB` | `worker.cpp:150` | 165 octets, key unlabelled at the end |
| `telemetry.py` | `worker.cpp:997..1487` | Every `telemetrySPPTransmit*` |
| `telemetry._send` | `worker.cpp:700` | Including the USB debug bypass at `:707` |
| `telemetry.crc8` | `worker.cpp:241` | Polynomial 0x07, zero seed |
| `commands.handle_frame` | `worker.cpp:1775` | The order of the checks |
| `commands._gate_allows` | `worker.cpp:439` | Two unconditional exemptions, one conditional |
| `commands._extract_toggle` | `worker.cpp:757` | Decrypt, else the raw octet |
| `commands._decode_in_place` | `worker.cpp:730` | True without decrypting when USB debug is on |
| `commands._dispatch` | `worker.cpp:1586` | Every APID |
| `commands.IdsEvent` | `ids_events.cpp` | 15 octets, version 1, cleartext |
| `board.Timer` | `worker.cpp:84` | 14 s TM, 22 s nav, 20 s sync, 30 s idle, 18 s beacon |
| `_image_data.py` | `worker.cpp:56` | The 255 octets APID 0x07 walks |

## What it does not reproduce

- **USB enumeration.** No `239a:cafe` device, so the kit's port discovery
  finds nothing. Set `FLATSAT_PORT` or `FLATSAT_HOST`. Labs 1.1 and 1.2
  lose their first half.
- **Flashing.** Nothing to flash, so `verify.sh`, the `.uf2` and the hash
  check are out.
- **The text console.** The board's second CDC interface carries the menus,
  including the SpaceCAN demo. This prints a log to stdout instead.
- **Sensor hardware.** The BME280 and LIS2DH12 are not fitted; values drift
  smoothly. They are reported present, as `sensorsConfigure()` does.
- **Timing under load.** The board answers about a second after a command;
  this answers in about 20 ms.
- **The crash itself.** The BROADCAST_MSG underflow is detected and turned
  into a reboot rather than a 4.29 GB memcpy. What the lab measures, the
  board going away and coming back with uptime at zero, is the same.

## Three things found while writing this

### 1. Attack 09 cannot complete, and it is not the board

`09_gate_exemption_chain_usb.py` sends step 3 encrypted. Step 2 has just
turned USB debug on, so `secureLinkDecodeInPlace` returns true without
decrypting (`worker.cpp:736`) and `groundStationCommandAllowed` reads
`data[0]` out of ciphertext. It needs that octet to be zero to recognise a
disable request, which happens about one time in 256.

Verified both ways:

```
1. SET_THRUSTER with the gate up : refused
2. DEBUG_CONFIG on (exempt)
3a. GS_MODE off, ENCRYPTED      : refused
4a. SET_THRUSTER again          : refused
3b. GS_MODE off, CLEARTEXT      : accepted
4b. SET_THRUSTER again          : ACCEPTED
```

The fix is one argument:

```python
fsat.send(TC_GS_MODE, b"\x00", seq=4, encrypt=False, listen=1.5)
```

This affects the real board the same way. Not applied here: the attack
scripts are not this simulator's to change.

### 2. Attack 07 reads its flags out of ciphertext

`secure_link_bit()` is handed `sample.payload`, the raw payload rather than
the decrypted one, so while the link is up `payload[2]` is a random octet.
The lab still reaches the right conclusion through the opaque-to-readable
comparison, while the line it presents as the definitive check is the one
that is not. `fsat.plaintext(sample)` is what it wants.

### 3. An identifier sweep moves the spacecraft

Attack 00 probes DEBUG_CONFIG at 0x10, which turns USB debug on. From there
every encrypted command is read as cleartext, and 0x14 GPS_OVERRIDE accepts
the 16 ciphertext octets as a position because they are long enough. This
is the board's behaviour; `reset_bench.py` exists for it.
