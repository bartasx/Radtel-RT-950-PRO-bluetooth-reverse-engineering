# rt950-ble

Radtel RT-950 Pro BLE programmer. Reads, writes and decodes radio memory over the built-in Bluetooth module — no USB cable needed.

Reverse engineered from bt captures and CPS (Customer Programming Software) decompilation.

> **Platform note:** Tested on macOS only. Windows and Linux version will be released soon. I'm planning to release an application for Android and iOS too in the nearest future. Use at your own risk and please report results.

## Requirements

Python 3.11+

```
pip install -r requirements.txt
```

## CLI quick start

```
python rt950_programmer.py scan
```

Copy the UUID printed for your radio, then:

```
python rt950_programmer.py channels --mac <UUID>
python rt950_programmer.py read     --mac <UUID> --out backup.bin
python rt950_programmer.py write    --mac <UUID> --in  backup.bin --yes
```

**Always make a backup before writing.**

## All commands

| Command | Description |
|---------|-------------|
| `scan` | Scan BLE and list nearby radios |
| `channels` | Connect and display channel list |
| `read` | Read full radio memory to `.bin` file |
| `write` | Write `.bin` file back to radio |
| `dump` | Decode a `.bin` file offline (no BLE) |
| `info` | Print raw BLE services and characteristics |

### dump sections

```
python rt950_programmer.py dump backup.bin
python rt950_programmer.py dump backup.bin --section channels
python rt950_programmer.py dump backup.bin --section channels --csv export.csv
python rt950_programmer.py dump backup.bin --section all --raw
python rt950_programmer.py dump backup.bin --section stats
```

Available sections: `all` (default), `channels`, `vfo`, `functions`, `dtmf`, `system`, `stats`

Add `--raw` to any section to print a hex dump of the underlying bytes alongside decoded values.
Add `--csv FILE` to the `channels` section to export the channel list to a CSV file.

### Global options

| Flag | Description |
|------|-------------|
| `--mac UUID\|MAC` | Radio UUID (macOS) or MAC address (Linux/Windows) |
| `--verbose` / `-v` | Print raw BLE bytes |
| `--connect-timeout SEC` | BLE connection timeout (default: 15 s) |
| `--version` | Print version and exit |

**macOS:** Core Bluetooth does not expose MAC addresses. Radios appear as UUIDs like `12345678-0000-1000-8000-AABBCCDDEEFF`. Use the UUID printed by `scan`.


## Memory layout

The radio exposes 45,056 bytes over two command spaces (`REG` / `ALT`):

| Region       | Radio addr  | Size     | Contents                     |
|--------------|-------------|----------|------------------------------|
| Channels 1   | 0x0000      | 8,960 B  | Channels 0–279 (280 slots)   |
| Channels 2   | 0x2380      | 22,656 B | Channels 280–987 (708 slots) |
| VFO          | 0x8000      | 128 B    | 4 VFO entries                |
| Functions    | 0x9000      | 128 B    | Global settings              |
| DTMF/Mod     | 0xA000      | 13,056 B | DTMF, modulation, APRS       |
| System (ALT) | ALT:0x0000  | 128 B    | APRS/GPS config              |

Each channel occupies 32 bytes; each VFO entry occupies 32 bytes.

## Protocol

1. Write a 20-byte init token to characteristic `0xFF31`
2. Send `PROGRAMBT9000U` on `0xFFE1` → wait for `0x06` ACK
3. Send `F` → receive 16-byte blob (ignored)
4. Send `M` → receive 12-byte ASCII model name
5. Send `SEND` frame → negotiate 4-byte XOR session key
6. Read blocks: `[CMD:1][ADDR_HI:1][ADDR_LO:1][0x80:1]` → `[4B header echo][128B data]`
7. Write blocks: `[CMD:1][ADDR_HI:1][ADDR_LO:1][0x80:1][128B data]` → `0x06` ACK

The XOR cipher exempts bytes `0x00` and `0xFF`. The session key is derived from a 20-entry pool of 4-byte strings using a random index packed into the SEND frame.

## Channel format (32 bytes)

| Offset | Field |
|--------|-------|
| 0–3    | RX frequency, BCD LE (Hz × 10⁻¹) |
| 4–7    | TX frequency, BCD LE |
| 8–9    | RX tone (DCS index or CTCSS ×10) |
| 10–11  | TX tone |
| 12     | `[3:0]` SignallingGroup |
| 13     | `[3:0]` PttId |
| 14     | `[7:4]` Scrambler, `[3:0]` TxPower |
| 15     | `[7]` FHSS `[6]` BW `[5:4]` Enc `[3]` BCL `[2]` Scan `[1]` TxEn `[0]` RxMod |
| 16–19  | FHSS code (when `[19]=0xA0`) |
| 20–31  | Name, GB2312 encoded |

**Note:** VFO frequencies use a different encoding — 8 decimal digit bytes (one digit per byte), not BCD. See `decoder.py:_dec_freq_digits`.

## License

MIT
