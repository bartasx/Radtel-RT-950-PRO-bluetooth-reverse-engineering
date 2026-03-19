"""High-level commands: scan, read, write, channels, dump, info."""

from __future__ import annotations

import asyncio
from pathlib import Path

from bleak import BleakClient, BleakScanner

from .decoder import (
    Channel,
    decode_channels,
    decode_vfo_entry,
    decode_functions,
    decode_dtmf,
    decode_modulation,
    decode_zone_names,
    decode_mod_ch_names,
    decode_aprs,
    hex_dump,
)
from .protocol import (
    RADIO_NAMES,
    READ_CMD,
    READ_SEGMENTS, WRITE_SEGMENTS, READ_TOTAL, WRITE_TOTAL,
    ALT_READ_CMD, ALT_WRITE_CMD,
)
from .transport import BLESerialTransport

_ENC = {0: "-", 1: "A", 2: "B", 3: "C"}

# Memory region offsets within the READ blob (45,056 B)
_CH1   = (0x00000, 0x02300)
_CH2   = (0x02300, 0x07B80)
_VFO   = (0x07B80, 0x07C00)
_FUNC  = (0x07C00, 0x07C80)
_DTMF  = (0x07C80, 0x0AF80)
_SYS   = (0x0AF80, 0x0B000)


# ----------------------------------------------------------------- Helpers

async def find_device(identifier: str, verbose: bool = False):
    try:
        dev = await BleakScanner.find_device_by_address(identifier, timeout=10.0)
        if dev:
            return dev
    except Exception as e:
        if verbose:
            print(f"  (direct lookup failed: {e!s}; falling back to discovery)", flush=True)

    print("  Scanning for device...", flush=True)
    devices = await BleakScanner.discover(timeout=12.0)
    ident = identifier.lower().replace("-", "").replace(":", "")
    candidates = []
    for d in devices:
        name = (d.name or "").lower()
        addr = d.address.lower().replace("-", "").replace(":", "")
        if ident in addr or ident in name:
            return d
        if any(r.lower() in name for r in RADIO_NAMES):
            candidates.append(d)

    if len(candidates) == 1:
        print(f"  Found radio: {candidates[0].address}  '{candidates[0].name}'")
        return candidates[0]
    if len(candidates) > 1:
        print("  Multiple radios found — specify exact UUID from 'scan':")
        for d in candidates:
            print(f"    {d.address}  '{d.name}'")
        raise RuntimeError("Ambiguous identifier")

    raise RuntimeError(
        f"Device '{identifier}' not found.\n"
        f"Run:  rt950_programmer.py scan"
    )


async def find_serial_char(client: BleakClient) -> str:
    for svc in client.services:
        for char in svc.characteristics:
            u = str(char.uuid).lower()
            if "ffe1" in u or "ffe2" in u:
                return str(char.uuid)
    raise RuntimeError("Serial characteristic (0xFFE1/0xFFE2) not found")


def _prepare_write_blob(read_blob: bytes) -> bytes:
    """Remap a 45,056-byte read blob to the 43,776-byte write layout."""
    if len(read_blob) != READ_TOTAL:
        raise ValueError(f"Expected {READ_TOTAL} B from 'read', got {len(read_blob)} B")

    def space(cmd: int) -> str:
        return "ALT" if cmd in (ALT_READ_CMD, ALT_WRITE_CMD) else "REG"

    index: dict[tuple[str, int], bytes] = {}
    pos = 0
    for cmd, start, length in READ_SEGMENTS:
        sp = space(cmd)
        for off in range(0, length, 0x80):
            index[(sp, start + off)] = read_blob[pos:pos + 0x80]
            pos += 0x80

    out = bytearray()
    for cmd, start, length in WRITE_SEGMENTS:
        sp = space(cmd)
        for off in range(0, length, 0x80):
            out.extend(index.get((sp, start + off), b"\xFF" * 0x80))

    if len(out) != WRITE_TOTAL:
        raise RuntimeError(f"Blob assembly error: {len(out)} B != expected {WRITE_TOTAL} B")
    return bytes(out)


def _connect_kwargs(args) -> dict:
    return {"timeout": getattr(args, "connect_timeout", 15.0)}


# ---------------------------------------------------------------- Commands

async def cmd_scan(args) -> None:  # noqa: ARG001
    print("Scanning BLE (12 s)...")
    print("macOS: radios appear as UUIDs, not MAC addresses\n")

    found: dict[str, tuple[str, int, bool]] = {}

    def cb(device, adv):
        name = device.name or ""
        svcs = " ".join(str(u).lower() for u in adv.service_uuids)
        is_radio = any(r.lower() in name.lower() for r in RADIO_NAMES) or "ffe0" in svcs
        rssi = getattr(adv, "rssi", None) or getattr(device, "rssi", None) or 0
        if device.address not in found:
            found[device.address] = (name, rssi, is_radio)
            tag = "  <<< RADIO" if is_radio else ""
            print(f"  {device.address:<42}  {rssi:>4} dBm  '{name}'{tag}")

    sc = BleakScanner(cb)
    await sc.start()
    await asyncio.sleep(12)
    await sc.stop()

    radios = [(a, n, r) for a, (n, r, ir) in found.items() if ir]
    if not radios:
        print("\nNo radio found. Check:")
        print("  1. Radio on, BT enabled (Menu → BT → ON)")
        print("  2. Bluetooth permission granted to Terminal")
        return

    print("\n" + "=" * 65)
    print("Found radio — copy UUID to --mac:\n")
    for addr, name, rssi in radios:
        print(f"  UUID : {addr}")
        print(f"  Name : '{name}'  RSSI: {rssi} dBm")
        print(f'  Channels: rt950_programmer.py channels --mac "{addr}"')
        print(f'  Backup:   rt950_programmer.py read    --mac "{addr}" --out backup.bin')
        print()


async def cmd_info(args) -> None:
    print(f"Connecting to {args.mac}...")
    device = await find_device(args.mac, verbose=getattr(args, "verbose", False))
    async with BleakClient(device, **_connect_kwargs(args)) as client:
        print("Connected\n")
        for svc in client.services:
            print(f"Service: {svc.uuid}  ({svc.description})")
            for char in svc.characteristics:
                props = ", ".join(char.properties)
                print(f"  Char: {char.uuid}  handle=0x{char.handle:04x}  [{props}]")
                for desc in char.descriptors:
                    print(f"    Desc: {desc.uuid}  handle=0x{desc.handle:04x}")


async def cmd_read(args) -> None:
    print(f"Connecting to {args.mac}...")
    device = await find_device(args.mac, verbose=getattr(args, "verbose", False))
    async with BleakClient(device, **_connect_kwargs(args)) as client:
        print("Connected")
        char_uuid = await find_serial_char(client)
        transport = BLESerialTransport(client, char_uuid, verbose=args.verbose)
        await transport.start_notify()
        await asyncio.sleep(1.5)
        await transport.handshake()
        blob = await transport.read_clone()

    out = args.out or f"rt950_{args.mac.replace(':', '').replace('-', '')[:12]}.bin"
    Path(out).write_bytes(blob)
    print(f"\nSaved {len(blob)} B → {out}")


async def cmd_write(args) -> None:
    data = Path(args.input).read_bytes()
    if len(data) == READ_TOTAL:
        print(f"Converting read format ({READ_TOTAL} B) → write format ({WRITE_TOTAL} B)...")
        data = _prepare_write_blob(data)
    elif len(data) != WRITE_TOTAL:
        raise ValueError(f"Unexpected file size: {len(data)} B")

    if not getattr(args, "yes", False):
        print("WARNING: This will overwrite radio memory.")
        print(f"  File:  {args.input}")
        print(f"  Radio: {args.mac}")
        if input("Continue? [y/N]: ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return

    print(f"Connecting to {args.mac}...")
    device = await find_device(args.mac, verbose=getattr(args, "verbose", False))
    async with BleakClient(device, **_connect_kwargs(args)) as client:
        print("Connected")
        char_uuid = await find_serial_char(client)
        transport = BLESerialTransport(client, char_uuid, verbose=args.verbose)
        await transport.start_notify()
        await asyncio.sleep(0.5)
        await transport.handshake()
        await transport.write_clone(data)
    print(f"\nWrite complete ({len(data)} B)")


async def cmd_channels(args) -> None:
    print(f"Connecting to {args.mac}...")
    device = await find_device(args.mac, verbose=getattr(args, "verbose", False))
    async with BleakClient(device, **_connect_kwargs(args)) as client:
        print("Connected")
        char_uuid = await find_serial_char(client)
        transport = BLESerialTransport(client, char_uuid, verbose=args.verbose)
        await transport.start_notify()
        await asyncio.sleep(1.5)
        model = await transport.handshake()
        segs = [(READ_CMD, 0x0000, 0x2300), (READ_CMD, 0x2380, 0x5880)]
        blob = await transport.read_clone(segs)

    channels = decode_channels(blob)
    _print_channels(model or "RT-950 PRO", channels)

    if args.csv:
        _write_csv(args.csv, channels)


# -------------------------------------------------------------------- Dump

def cmd_dump(args) -> list[Channel]:
    path = Path(args.bin_file)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {args.bin_file}")
    blob = path.read_bytes()
    if len(blob) != READ_TOTAL:
        raise ValueError(f"File size {len(blob)} B != expected {READ_TOTAL} B")

    section  = getattr(args, "section", "all") or "all"
    show_raw = getattr(args, "raw", False)
    SEP  = "=" * 110
    SEP2 = "-" * 110

    ch_blob = blob[_CH1[0]:_CH1[1]] + blob[_CH2[0]:_CH2[1]]
    channels = decode_channels(ch_blob)

    print(f"\n{SEP}")
    print(f"  {path.name}  ({len(blob)} B)  —  {len(channels)} channels programmed / {len(ch_blob)//32} slots")
    print(SEP)

    if section in ("all", "channels"):
        _print_dump_channels(channels, show_raw, SEP2)

    if section in ("all", "vfo"):
        _print_dump_vfo(blob, show_raw, SEP2)

    if section in ("all", "functions"):
        _print_dump_functions(blob, show_raw, SEP2)

    if section in ("all", "dtmf"):
        _print_dump_dtmf(blob, show_raw, SEP2)
        _print_dump_modulation(blob, SEP2)
        _print_dump_zones(blob, SEP2)

    if section in ("all", "system"):
        _print_dump_aprs(blob, show_raw, SEP2)

    if section in ("all", "stats"):
        _print_dump_stats(channels, SEP2)

    print(f"\n{SEP}\n")
    return channels


# ---------------------------------------------------------- Display helpers

def _print_channels(model: str, channels: list[Channel]) -> None:
    W = 130
    print(f"\n{'='*W}")
    print(f"  {model}   |   {len(channels)} channels")
    print("=" * W)
    print(f"  {'#':>4}  {'RX MHz':>12}  {'TX MHz':>12}  {'Dup':>3}  "
          f"{'RxTone':>9}  {'TxTone':>9}  {'BW':>4}  {'Pwr':>5}  "
          f"{'Mod':>3}  {'Enc':>3}  {'Scr':>3}  {'Sig':>3}  {'PTT':>3}  "
          f"{'Scn':>3}  {'TX':>2}  {'FHSS':>3}  {'FHSSCode':>8}  Name")
    print("-" * W)
    for ch in channels:
        rx_mhz = f"{ch.rx_hz / 1e6:.5f}"
        tx_mhz = f"{ch.tx_hz / 1e6:.5f}" if ch.tx_hz else ""
        print(
            f"  {ch.index:>4}  {rx_mhz:>12}  {tx_mhz:>12}  {ch.duplex:>3}  "
            f"{ch.rx_tone:>9}  {ch.tx_tone:>9}  {ch.bandwidth:>4}  {ch.power:>5}  "
            f"{ch.rx_mod:>3}  {_ENC[ch.encrypt]:>3}  {ch.scrambler:>3}  {ch.sig_group:>3}  "
            f"{ch.ptt_id:>3}  {'+'if ch.scan else 'S':>3}  {'Y'if ch.tx_enabled else 'N':>2}  "
            f"{'Y'if ch.fhss else '-':>3}  {ch.fhss_code:>8}  {ch.name}"
        )
    print("=" * W + "\n")


def _print_dump_channels(channels: list[Channel], show_raw: bool, sep: str) -> None:
    print(f"\n  CHANNELS")
    print(sep)
    print(f"  {'#':>4}  {'Name':<12}  {'RX MHz':>12}  {'TX MHz':>12}  "
          f"{'Dup':>3}  {'Offset':>8}  {'TxTone':>9}  {'RxTone':>9}  "
          f"{'BW':>4}  {'Pwr':>5}  {'Mod':>3}  {'Scn':>4}  {'TX':>2}  "
          f"{'Scr':>3}  {'Enc':>3}  {'BCL':>3}  {'FHSS':>6}")
    print(sep)
    for ch in channels:
        rx_mhz = f"{ch.rx_hz / 1e6:.5f}"
        tx_mhz = f"{ch.tx_hz / 1e6:.5f}" if ch.tx_hz else ""
        off    = f"{ch.offset_hz / 1e6:.4f}" if ch.offset_hz else ""
        print(
            f"  {ch.index:>4}  {ch.name:<12}  {rx_mhz:>12}  {tx_mhz:>12}  "
            f"{ch.duplex:>3}  {off:>8}  {ch.tx_tone:>9}  {ch.rx_tone:>9}  "
            f"{ch.bandwidth:>4}  {ch.power:>5}  {ch.rx_mod:>3}  "
            f"{'+'if ch.scan else 'S':>4}  {'Y'if ch.tx_enabled else 'N':>2}  "
            f"{ch.scrambler:>3}  {ch.encrypt:>3}  {'Y'if ch.busy_lock else 'N':>3}  "
            f"{ch.fhss_code:>6}"
        )
    if show_raw:
        print("\n  Raw (32 B/channel):")
        for ch in channels:
            print(f"    [{ch.index:4d}] {ch.raw.hex()}")


def _print_dump_vfo(blob: bytes, show_raw: bool, sep: str) -> None:
    vfo_data = blob[_VFO[0]:_VFO[1]]
    entries = [decode_vfo_entry(i, vfo_data[i*32:(i+1)*32]) for i in range(4)]
    entries = [e for e in entries if e is not None]
    print(f"\n  VFO  (radio 0x8000)")
    print(sep)
    for e in entries:
        print(f"  VFO[{e.index}]  RX={e.rx_hz/1e6:.5f} MHz  Offset={e.offset_str} ({e.offset_dir})  "
              f"Band={e.freq_band}  Step={e.step}")
        print(f"         BW={e.bandwidth}  Pwr={e.power}  Mod={e.rx_mod}  "
              f"RxTone={e.rx_tone}  TxTone={e.tx_tone}  "
              f"Scr={e.scrambler}  Enc={e.encrypt}  BCL={e.busy_lock}  "
              f"Sig={e.sig_group}  FHSS={e.fhss}")
    if not entries:
        print("  (no VFO data)")
    if show_raw:
        print(f"\n  Hex (128 B @ 0x8000):")
        print(hex_dump(vfo_data, 0x8000))


def _print_dump_functions(blob: bytes, show_raw: bool, sep: str) -> None:
    f = decode_functions(blob[_FUNC[0]:_FUNC[1]])
    print(f"\n  FUNCTION SETTINGS  (radio 0x9000)")
    print(sep)
    if not f:
        print("  (no data)")
        return
    def _row(a, av, b, bv, c, cv):
        print(f"  {a:<16}: {av!s:<6}  {b:<16}: {bv!s:<6}  {c:<16}: {cv!s}")
    _row("SQL",          f["sql"],          "SaveMode",      f["save_mode"],    "Language",      f["language"])
    _row("VOX",          f["vox"],          "VOX Delay",     f["vox_delay"],    "VOX Switch",    f["vox_switch"])
    _row("Backlight",    f["backlight"],    "AutoKeyLock",   f["auto_key_lock"],"KeyLock",       f["key_lock"])
    _row("TDR",          f["tdr"],          "TOT",           f["tot"],          "WorkMode A",    f["work_mode_a"])
    _row("WorkMode B",   f["work_mode_b"],  "WorkMode C",    f["work_mode_c"],  "Zone A/B/C",    f"{f['zone_a']}/{f['zone_b']}/{f['zone_c']}")
    _row("Beep",         f["beep"],         "Voice",         f["voice"],        "R-Tone",        f["r_tone"])
    _row("DTMF Mode",    f["dtmf_mode"],    "PTT ID",        f["ptt_id"],       "SendID Delay",  f["send_id_delay"])
    _row("Scan Mode",    f["scan_mode"],    "SubaudioScan",  f["subaudio_scan"],"Weather CH",    f["weather_ch"])
    _row("Disp A",       f["disp_a"],       "Disp B",        f["disp_b"],       "Disp C",        f["disp_c"])
    _row("Alarm Mode",   f["alarm_mode"],   "Alarm Sound",   f["alarm_sound"],  "NOAA Alarm",    f["noaa_alarm"])
    _row("TailNoiseClear",f["tail_noise_clr"],"PassRepClear",f["pass_rep_clr"], "PassRepDetect", f["pass_rep_det"])
    _row("SoundTxEnd",   f["sound_tx_end"], "SoundTransfer", f["sound_transfer"],"ABUV Transfer", f["abuv_transfer"])
    _row("FM Radio",     f["fm_radio"],     "FM Backlight",  f["fm_backlight"], "FM Rx Interr",  f["fm_rx_interr"])
    _row("BreathingLight",f["breathing_light"],"PowerMsg",   f["power_msg"],    "BT Write",      f["bt_write"])
    _row("MenuQuitTimer",f["menu_quit_timer"],"Divide CH",   f["divide_ch"],    "",              "")
    print(f"\n  Side keys: Side1={f['key_side1']}  Side1L={f['key_side1_long']}  "
          f"Side2={f['key_side2']}  Side2L={f['key_side2_long']}")
    kl = [f["key{}_long".format(i)] for i in range(10)]
    print(f"  Keys 0-4 long: {kl[0]} {kl[1]} {kl[2]} {kl[3]} {kl[4]}  "
          f"5-9 long: {kl[5]} {kl[6]} {kl[7]} {kl[8]} {kl[9]}")
    if show_raw:
        print(f"\n  Hex (128 B @ 0x9000):")
        print(hex_dump(blob[_FUNC[0]:_FUNC[1]], 0x9000))


def _print_dump_dtmf(blob: bytes, show_raw: bool, sep: str) -> None:
    dtmf_raw = blob[_DTMF[0]:_DTMF[0] + 384]
    main, groups = decode_dtmf(dtmf_raw)
    print(f"\n  DTMF  (radio 0xA000)")
    print(sep)
    print(f"  My ID: {main['my_id']}   PTT-ID: {main['ptt_id']}   "
          f"LastSend: {main['last_send']}   LastStop: {main['last_stop']}")
    print(f"\n  Code groups (16 × max 6 digits):")
    for i in range(0, 16, 4):
        row = "  ".join(f"[{i+j:2d}]: {groups[i+j]:6s}" for j in range(4) if i+j < 16)
        print(f"    {row}")
    if show_raw:
        print(hex_dump(dtmf_raw, 0xA000))


def _print_dump_modulation(blob: bytes, sep: str) -> None:
    mod_off = _DTMF[0] + 0x1000
    m = decode_modulation(blob[mod_off:mod_off + 256])
    MOD = {0:"FM", 1:"FM Wide", 2:"AM", 3:"SSB USB", 4:"SSB LSB"}
    SSB_BW = {0:"2.4k", 1:"2.7k", 2:"3.0k", 3:"3.3k", 4:"3.6k", 5:"4.0k"}
    print(f"\n  MODULATION  (radio 0xB000)")
    print(sep)
    print(f"  Mode: {MOD.get(m['mod_mode'],'?')}  WorkMode: {m['work_mode']}  "
          f"AM Gain: {m['am_gain']}  SSB Gain: {m['ssb_gain']}")
    print(f"\n  FM (×10 kHz → MHz)  active=[{m['fm_cur']}]")
    for i in range(0, 16, 4):
        row = "  ".join(
            (f"[{i+j:2d}]: {m['fm'][i+j]/100:7.2f} MHz" if m["fm"][i+j] else f"[{i+j:2d}]: —")
            for j in range(4) if i+j < 16
        )
        print(f"    {row}")
    print(f"\n  AM (kHz)  step={m['am_step']}  active=[{m['am_cur']}]")
    for i in range(0, 16, 4):
        row = "  ".join(
            (f"[{i+j:2d}]: {m['am'][i+j]:5d} kHz" if m["am"][i+j] else f"[{i+j:2d}]: —")
            for j in range(4) if i+j < 16
        )
        print(f"    {row}")
    print(f"\n  SSB (kHz)  step={m['ssb_step']}  active=[{m['ssb_cur']}]")
    for i, ch in enumerate(m["ssb"]):
        if ch["freq"]:
            print(f"    [{i:2d}]: {ch['freq']:5d} kHz  BW={SSB_BW.get(ch['bw'], str(ch['bw']))}  Beat={ch['beat']:+d} Hz")


def _print_dump_zones(blob: bytes, sep: str) -> None:
    zone_off = _DTMF[0] + 0x2000
    zones = decode_zone_names(blob[zone_off:zone_off + 256])
    name_off = _DTMF[0] + 0x3000
    mod_names = decode_mod_ch_names(blob[name_off:name_off + 768])
    active_zones = [(i, n) for i, n in enumerate(zones) if n]
    print(f"\n  ZONE NAMES  (radio 0xC000)")
    print(sep)
    if active_zones:
        for i, n in active_zones:
            print(f"  Zone {i:2d}: '{n}'")
    else:
        print("  (all zones default / empty)")
    active_mod = [(i, d) for i, d in enumerate(mod_names) if d["fm"] or d["am"] or d["ssb"]]
    if active_mod:
        print(f"\n  Modulation channel names  (0xD000):")
        for i, d in active_mod:
            parts = [f"{k.upper()}='{v}'" for k, v in d.items() if v]
            print(f"    [{i:2d}]: {', '.join(parts)}")


def _print_dump_aprs(blob: bytes, show_raw: bool, sep: str) -> None:
    sys_data = blob[_SYS[0]:_SYS[1]]
    aprs = decode_aprs(sys_data)
    print(f"\n  APRS / GPS  (ALT 0x0000)")
    print(sep)
    if aprs:
        print(f"  APRS: {'ON' if aprs['aprs_on'] else 'OFF'}   "
              f"GPS: {'ON' if aprs['gps_on'] else 'OFF'}   "
              f"Callsign: {aprs['callsign'] or '(none)'}   "
              f"SSID: {aprs['ssid']}")
        print(f"  Position: {aprs['lat']}  {aprs['lon']}  Alt: {aprs['altitude_m']} m")
        print(f"  Timezone: {aprs['tz']}   Symbol: {aprs['symbol']}   "
              f"Routing: {aprs['routing']}   My Position: {aprs['my_position']}")
        print(f"  Channel: {aprs['ch']}   Priority: {aprs['priority']}   "
              f"TxDelay: {aprs['tx_delay']}   Mute: {aprs['mute']}")
        print(f"  BeaconType: {aprs['beacon_type']}   BeaconTime: {aprs['beacon_time']}   "
              f"DecodeTone: {aprs['decode_tone']}   RxPopup: {aprs['rx_popup']}")
    else:
        print("  (no APRS data)")
    if show_raw:
        print(hex_dump(sys_data))


def _print_dump_stats(channels: list[Channel], sep: str) -> None:
    print(f"\n  STATISTICS")
    print(sep)
    bands: dict[str, int] = {}
    for ch in channels:
        rx = ch.rx_hz / 1e6
        if   rx <  50:  b = "HF     <50 MHz"
        elif rx < 148:  b = "VHF  50-148 MHz"
        elif rx < 174:  b = "VHF 148-174 MHz"
        elif rx < 400:  b = "UHF 174-400 MHz"
        elif rx < 470:  b = "UHF 400-470 MHz"
        elif rx < 520:  b = "UHF 470-520 MHz"
        else:           b = "UHF    >520 MHz"
        bands[b] = bands.get(b, 0) + 1
    print("  Channels by band:")
    for band, count in sorted(bands.items()):
        print(f"    {band:<22}: {count:4d}")
    modes: dict[str, int] = {}
    for ch in channels:
        k = f"{ch.bandwidth}/{ch.rx_mod}"
        modes[k] = modes.get(k, 0) + 1
    print("\n  Modulation breakdown:")
    for mode, count in sorted(modes.items()):
        print(f"    {mode:<8}: {count:4d}")
    print(f"\n  TX tone set:  {sum(1 for c in channels if c.tx_tone != 'OFF'):4d}")
    print(f"  RX tone set:  {sum(1 for c in channels if c.rx_tone != 'OFF'):4d}")
    print(f"  Scrambler:    {sum(1 for c in channels if c.scrambler > 0):4d}")
    print(f"  Encrypted:    {sum(1 for c in channels if c.encrypt > 0):4d}")
    print(f"  Busy lockout: {sum(1 for c in channels if c.busy_lock):4d}")
    print(f"  FHSS:         {sum(1 for c in channels if c.fhss):4d}")
    print(f"  TX disabled:  {sum(1 for c in channels if not c.tx_enabled):4d}")


def _write_csv(path: str, channels: list[Channel]) -> None:
    import csv
    fields = ["index","name","rx_mhz","tx_mhz","duplex","offset_mhz",
              "tx_tone","rx_tone","bandwidth","power","rx_mod",
              "scan","tx_enabled","scrambler","encrypt","busy_lock",
              "fhss","fhss_code","sig_group","ptt_id"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for ch in channels:
            w.writerow({
                "index": ch.index, "name": ch.name,
                "rx_mhz": f"{ch.rx_hz/1e6:.5f}",
                "tx_mhz": f"{ch.tx_hz/1e6:.5f}" if ch.tx_hz else "",
                "duplex": ch.duplex,
                "offset_mhz": f"{ch.offset_hz/1e6:.4f}" if ch.offset_hz else "",
                "tx_tone": ch.tx_tone, "rx_tone": ch.rx_tone,
                "bandwidth": ch.bandwidth, "power": ch.power, "rx_mod": ch.rx_mod,
                "scan": ch.scan, "tx_enabled": ch.tx_enabled,
                "scrambler": ch.scrambler, "encrypt": ch.encrypt,
                "busy_lock": ch.busy_lock, "fhss": ch.fhss,
                "fhss_code": ch.fhss_code, "sig_group": ch.sig_group, "ptt_id": ch.ptt_id,
            })
    print(f"CSV saved: {path}  ({len(channels)} channels)")


