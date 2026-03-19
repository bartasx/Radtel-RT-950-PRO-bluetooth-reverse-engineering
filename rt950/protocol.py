"""Protocol constants and low-level primitives for RT-950 Pro BLE."""

from __future__ import annotations

import random
from typing import Final

# BLE GATT attributes
SERVICE_UUID: Final      = "0000ffe0-0000-1000-8000-00805f9b34fb"
SERIAL_CHAR_UUID: Final  = "0000ffe1-0000-1000-8000-00805f9b34fb"
SERIAL_CHAR_ALT: Final   = "0000ffe2-0000-1000-8000-00805f9b34fb"
INIT_CHAR_UUID: Final    = "0000ff31-0000-1000-8000-00805f9b34fb"

RADIO_NAMES: Final = frozenset({"walkie-talkie", "rt-950", "rt-950 pro", "radtel"})

# Serial protocol
HANDSHAKE: Final   = b"PROGRAMBT9000U"
ACK: Final         = b"\x06"
END: Final         = b"E"
READ_CMD: Final    = 0x52
WRITE_CMD: Final   = 0x57
ALT_READ_CMD: Final  = 0x54
ALT_WRITE_CMD: Final = 0x58
BLOCK_SIZE: Final  = 128

# Memory layout verified against btsnoop capture
# (cmd, start_addr, length)
READ_SEGMENTS: Final[list[tuple[int, int, int]]] = [
    (READ_CMD,     0x0000, 0x2300),
    (READ_CMD,     0x2380, 0x5880),
    (READ_CMD,     0x8000, 0x0080),
    (READ_CMD,     0x9000, 0x0080),
    (READ_CMD,     0xA000, 0x3300),
    (ALT_READ_CMD, 0x0000, 0x0080),
]

WRITE_SEGMENTS: Final[list[tuple[int, int, int]]] = [
    (WRITE_CMD,     0x0000, 0x2300),
    (WRITE_CMD,     0x2380, 0x5880),
    (WRITE_CMD,     0x8000, 0x0080),
    (WRITE_CMD,     0x9000, 0x0080),
    (WRITE_CMD,     0xA000, 0x3300),  # Continuous 0xA000 -> 0xD300
    (ALT_WRITE_CMD, 0x0000, 0x0080),
]

READ_TOTAL: Final  = sum(s[2] for s in READ_SEGMENTS)
WRITE_TOTAL: Final = sum(s[2] for s in WRITE_SEGMENTS)

# XOR session key pool (20 × 4 bytes)
_KEY_POOL: Final[list[bytes]] = [
    b"BHT ", b"CO 7", b"A ES", b" EIY", b"M PQ",
    b"XN Y", b"RVB ", b" HQP", b"W RC", b"MS N",
    b" SAT", b"K DH", b"ZO R", b"C SL", b"6RB ",
    b" JCG", b"PN V", b"J PK", b"EK L", b"I LZ",
]


def build_xor_frame(rng: random.Random | None = None) -> tuple[bytes, bytes]:
    """Build a SEND negotiation frame; return (frame_bytes, session_key)."""
    rng = rng or random.Random()
    frame = bytearray(25)
    frame[0:4] = b"SEND"
    frame[4] = (rng.randint(1, 2) << 4) | rng.randint(0, 4)
    for i in range(19):
        frame[5 + i] = rng.randint(0, 19)
    code = frame[4]
    idx = ((code - 0x20) * 2 + 1) if (code & 0x20) else ((code - 0x10) * 2)
    idx += 1
    key = bytes(_KEY_POOL[frame[4 + idx]])
    return bytes(frame), key


def apply_xor(payload: bytearray, key: bytes) -> bytearray:
    """Apply (or reverse) the XOR cipher in-place."""
    ki = 0
    for i, v in enumerate(payload):
        k = key[ki]
        ki = (ki + 1) % len(key)
        if k != 0x20 and v not in (0x00, 0xFF, k, k ^ 0xFF):
            payload[i] = v ^ k
    return payload

