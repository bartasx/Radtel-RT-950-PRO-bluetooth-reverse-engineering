#!/usr/bin/env python3
"""RT-950 Pro BLE programmer — reads, writes and decodes radio memory over Bluetooth."""

import argparse
import asyncio
import sys

from rt950 import __version__
from rt950.commands import (
    cmd_scan, cmd_read, cmd_write,
    cmd_channels, cmd_info, cmd_dump,
)

EPILOG = """
Examples:
  %(prog)s scan
  %(prog)s channels --mac 12345678-0000-1000-8000-AABBCCDDEEFF
  %(prog)s read     --mac F5E38B0D-... --out backup.bin
  %(prog)s write    --mac F5E38B0D-... --in  backup.bin --yes
  %(prog)s dump     backup.bin
  %(prog)s dump     backup.bin --section channels --csv export.csv

macOS: radios appear as UUIDs (e.g. F5E38B0D-37E7-...), not MAC addresses.
       Use the UUID printed by 'scan'.
"""


def _ble_args(p: argparse.ArgumentParser, *, mac_required: bool = True) -> None:
    if mac_required:
        p.add_argument("--mac", required=True,
                       metavar="UUID|MAC",
                       help="Radio UUID (macOS) or MAC address (Linux/Windows)")
    p.add_argument("--connect-timeout", dest="connect_timeout",
                   type=float, default=15.0, metavar="SEC")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Print raw BLE bytes")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rt950_programmer",
        description=f"RT-950 Pro BLE programmer  v{__version__}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EPILOG,
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="Scan BLE and list radios")

    p_ch = sub.add_parser("channels", help="Read and display channel list")
    _ble_args(p_ch)
    p_ch.add_argument("--csv", metavar="FILE.csv", help="Export to CSV")

    p_r = sub.add_parser("read", help="Read full memory to .bin file")
    _ble_args(p_r)
    p_r.add_argument("--out", metavar="FILE.bin",
                     help="Output file (default: rt950_<id>.bin)")

    p_w = sub.add_parser("write", help="Write .bin file to radio")
    _ble_args(p_w)
    p_w.add_argument("--in", dest="input", required=True, metavar="FILE.bin")
    p_w.add_argument("--yes", "-y", action="store_true", help="Skip confirmation")

    p_d = sub.add_parser("dump", help="Decode .bin file offline (no BLE)")
    p_d.add_argument("bin_file", metavar="FILE.bin")
    p_d.add_argument("--section", "-s",
                     choices=["all","channels","vfo","functions","dtmf","system","stats"],
                     default="all")
    p_d.add_argument("--raw", "-r", action="store_true",
                     help="Include hex dump of raw bytes")
    p_d.add_argument("--csv", metavar="FILE.csv",
                     help="Export channels to CSV")

    p_i = sub.add_parser("info", help="Print BLE services and characteristics")
    _ble_args(p_i)

    return parser


def main() -> None:
    args = build_parser().parse_args()

    if args.cmd == "dump":
        try:
            channels = cmd_dump(args)
            if getattr(args, "csv", None):
                from rt950.commands import _write_csv
                _write_csv(args.csv, channels)
        except Exception as e:
            print(f"\nError: {e}", file=sys.stderr)
            sys.exit(1)
        return

    dispatch = {
        "scan":     cmd_scan,
        "channels": cmd_channels,
        "read":     cmd_read,
        "write":    cmd_write,
        "info":     cmd_info,
    }

    try:
        asyncio.run(dispatch[args.cmd](args))
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except Exception as e:
        print(f"\nError: {e}", file=sys.stderr)
        if getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
