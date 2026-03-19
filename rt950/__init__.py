"""RT-950 Pro BLE programming library."""

from .decoder import (
    Channel, VFOEntry,
    decode_channels, decode_vfo_entry, decode_functions,
    decode_dtmf, decode_aprs, hex_dump,
)
from .transport import BLESerialTransport

__version__ = "1.1.0"
__all__ = [
    "BLESerialTransport",
    "Channel",
    "VFOEntry",
    "decode_channels",
    "decode_vfo_entry",
    "decode_functions",
    "decode_dtmf",
    "decode_aprs",
    "hex_dump",
]
