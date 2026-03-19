"""Memory decoder for RT-950 Pro radio dumps."""

from __future__ import annotations

from dataclasses import dataclass, field

# ------------------------------------------------------------------ DCS table

DCS_CODES: tuple[str, ...] = (
    "D023N","D025N","D026N","D031N","D032N","D036N","D043N","D047N",
    "D051N","D053N","D054N","D065N","D071N","D072N","D073N","D074N",
    "D114N","D115N","D116N","D122N","D125N","D131N","D132N","D134N",
    "D143N","D145N","D152N","D155N","D156N","D162N","D165N","D172N",
    "D174N","D205N","D212N","D223N","D225N","D226N","D243N","D244N",
    "D245N","D246N","D251N","D252N","D255N","D261N","D263N","D265N",
    "D266N","D271N","D274N","D306N","D311N","D315N","D325N","D331N",
    "D332N","D343N","D346N","D351N","D356N","D364N","D365N","D371N",
    "D411N","D412N","D413N","D423N","D431N","D432N","D445N","D446N",
    "D452N","D454N","D455N","D462N","D464N","D465N","D466N","D503N",
    "D506N","D516N","D523N","D526N","D532N","D546N","D565N","D606N",
    "D612N","D624N","D627N","D631N","D632N","D645N","D654N","D662N",
    "D664N","D703N","D712N","D723N","D731N","D732N","D734N","D743N","D754N",
)

_DTMF_CHARS = "0123456789ABCD*#"


# --------------------------------------------------------------- Primitives

def _dec_freq_bcd(raw: bytes) -> int | None:
    """4-byte BCD LE → Hz × 10. Used for channel TX/RX."""
    if all(b in (0x00, 0xFF) for b in raw):
        return None
    digits = []
    for b in raw:
        h, lo = (b >> 4) & 0xF, b & 0xF
        if h > 9 or lo > 9:
            return None
        digits.append(h * 10 + lo)
    v = 0
    for c in reversed(digits):
        v = v * 100 + c
    return v * 10


def _dec_freq_digits(raw: bytes) -> int | None:
    """8 decimal-digit bytes → Hz × 10. Used for VFO (different encoding than channels)."""
    if all(b == 0xFF for b in raw[:8]) or all(b == 0 for b in raw[:8]):
        return None
    if any(b > 9 for b in raw[:8]):
        return None
    try:
        return int("".join(str(b) for b in raw[:8])) * 10
    except (ValueError, IndexError):
        return None


def _dec_tone(raw: bytes) -> str:
    f, s = raw[0], raw[1]
    if f == 0 and s == 0:
        return "OFF"
    if s == 0:
        return DCS_CODES[f - 1] if 1 <= f <= len(DCS_CODES) else "OFF"
    v = (s << 8) | f
    return "OFF" if v == 0xFFFF else f"{v / 10.0:.1f}"


def _dec_name(raw: bytes) -> str:
    d = bytearray(b for b in raw if b not in (0xFF, 0x00))
    try:
        return d.decode("gb2312")
    except Exception:
        return d.decode("ascii", errors="replace")


def _dec_dtmf_id(dat: bytes, offset: int, maxlen: int) -> str:
    s = ""
    for i in range(maxlen):
        b = dat[offset + i]
        if b == 0xFF:
            break
        if b < len(_DTMF_CHARS):
            s += _DTMF_CHARS[b]
    return s or "—"


# --------------------------------------------------------------- Encode back

def _enc_freq_bcd(hz: int) -> bytes:
    """Hz → 4-byte BCD LE. Inverse of _dec_freq_bcd."""
    v = max(0, int(hz)) // 10
    result = []
    for _ in range(4):
        d = v % 100
        result.append(((d // 10) << 4) | (d % 10))
        v //= 100
    return bytes(result)


def _enc_tone(tone: str) -> bytes:
    """Tone string → 2 bytes. Inverse of _dec_tone."""
    s = str(tone or "").strip()
    if not s or s.upper() in ("OFF", "—"):
        return b"\x00\x00"
    if s.upper().startswith("D") and len(s) == 6:
        try:
            return bytes([DCS_CODES.index(s.upper()) + 1, 0x00])
        except ValueError:
            return b"\x00\x00"
    try:
        v = round(float(s) * 10)
        return bytes([v & 0xFF, (v >> 8) & 0xFF]) if 0 < v < 0xFFFF else b"\x00\x00"
    except (ValueError, TypeError):
        return b"\x00\x00"


def _enc_name(name: str) -> bytes:
    """Channel name → 12 bytes GB2312, zero-padded."""
    try:
        nb = str(name)[:12].encode("gb2312")
    except (UnicodeEncodeError, LookupError):
        nb = str(name)[:12].encode("ascii", errors="replace")
    return (nb + b"\x00" * 12)[:12]


_PWR_ENC = {"High": 0, "Med": 1, "Low": 2}


def encode_channel_from_dict(d: dict, original_raw: bytes) -> bytes:
    """Re-encode a channel dict back to 32 bytes.

    Starts from *original_raw* (the unchanged slot) and overwrites only the
    fields that are exposed for editing, preserving any undocumented bytes.
    """
    slot = bytearray(original_raw)

    rx_hz = round(float(d.get("rx_mhz") or 0) * 1_000_000)
    tx_str = str(d.get("tx_mhz") or "").strip()
    tx_hz  = round(float(tx_str) * 1_000_000) if tx_str else rx_hz

    slot[0:4]  = _enc_freq_bcd(rx_hz)
    slot[4:8]  = _enc_freq_bcd(tx_hz)
    slot[8:10] = _enc_tone(d.get("rx_tone", "OFF"))
    slot[10:12]= _enc_tone(d.get("tx_tone", "OFF"))

    slot[12] = (slot[12] & 0xF0) | (int(d.get("sig_group", 0) or 0) % 15)
    slot[13] = (slot[13] & 0xF0) | (int(d.get("ptt_id",    0) or 0) %  4)

    pwr = _PWR_ENC.get(str(d.get("power", "High")), 0)
    scr = int(d.get("scr", 0) or 0) & 0x0F
    slot[14] = (scr << 4) | pwr

    fhss   = bool(d.get("fhss",   False))
    bw_nfm = str(d.get("bandwidth", "FM")) == "NFM"
    enc    = int(d.get("enc",  0) or 0) & 0x03
    bcl    = bool(d.get("bcl",    False))
    scan   = bool(d.get("scan",   False))
    tx_en  = bool(d.get("tx_en",  True))
    am     = str(d.get("rx_mod", "FM")) == "AM"

    slot[15] = (
        (0x80 if fhss   else 0) |
        (0x40 if bw_nfm else 0) |
        (enc << 4)              |
        (0x08 if bcl    else 0) |
        (0x04 if scan   else 0) |
        (0x02 if tx_en  else 0) |
        (0x01 if am     else 0)
    )

    # Bytes 16-19: FHSS code — preserve as-is from original
    # (complex nibble packing; users rarely need to change FHSS codes)
    # slot[16:20] already contains original_raw[16:20] from the copy above

    slot[20:32] = _enc_name(d.get("name", ""))
    return bytes(slot)


# Channel regions within a full 45 056-byte read blob
_CH1_RANGE = (0x00000, 0x02300)   # 280 channels
_CH2_RANGE = (0x02300, 0x07B80)   # 708 channels


def patch_channels_in_blob(blob: bytes, updated: list[dict]) -> bytes:
    """Patch edited channel dicts back into a full read blob (45 056 B).

    Only channels present in *updated* are touched; all others are unchanged.
    Each dict must contain ``index`` and ``_raw_hex`` (the original 32-byte
    slot as a 64-char hex string).
    """
    buf      = bytearray(blob)
    ch1_len  = _CH1_RANGE[1] - _CH1_RANGE[0]

    for d in updated:
        idx     = int(d["index"])
        raw_hex = d.get("_raw_hex", "")
        if len(raw_hex) != 64:
            continue
        original  = bytes.fromhex(raw_hex)
        new_slot  = encode_channel_from_dict(d, original)
        concat_off = idx * 32
        if concat_off < ch1_len:
            abs_off = _CH1_RANGE[0] + concat_off
        else:
            abs_off = _CH2_RANGE[0] + (concat_off - ch1_len)
        buf[abs_off:abs_off + 32] = new_slot

    return bytes(buf)


# ──────────────────────────────────────────── VFO / Functions / DTMF / APRS

_VFO_RANGE  = (0x07B80, 0x07C00)
_FUNC_RANGE = (0x07C00, 0x07C80)
_DTMF_START = 0x07C80
_SYS_RANGE  = (0x0AF80, 0x0B000)

_STEP_ENC = {"5k":0,"6.25k":1,"8.33k":2,"10k":3,"12.5k":4,
             "25k":5,"50k":6,"100k":7,"200k":8,"500k":9}
_DIR_ENC  = {"simplex":0,"+":1,"-":2}


def encode_vfo_entry(d: dict, original_raw: bytes) -> bytes:
    """Re-encode a VFO entry dict to 32 bytes, patching *original_raw*."""
    slot = bytearray(original_raw)
    rx_hz = round(float(d.get("rx_mhz") or 0) * 1_000_000)
    for i, c in enumerate(f"{rx_hz // 10:08d}"[:8]):
        slot[i] = int(c)
    slot[8:10]  = _enc_tone(d.get("rx_tone", "OFF"))
    slot[10:12] = _enc_tone(d.get("tx_tone", "OFF"))
    slot[13] = (slot[13] & 0xF0) | (1 if d.get("busy_lock") else 0)
    dir_v = _DIR_ENC.get(str(d.get("offset_dir", "simplex")), 0)
    sig   = int(d.get("sig_group", 0) or 0) & 0x0F
    slot[14] = (dir_v << 4) | sig
    pwr = _PWR_ENC.get(str(d.get("power", "High")), 0)
    scr = int(d.get("scrambler", 0) or 0) & 0x0F
    slot[16] = (scr << 4) | pwr
    bw_nfm = str(d.get("bandwidth", "FM")) == "NFM"
    enc    = int(d.get("encrypt", 0) or 0) & 0x03
    am     = str(d.get("rx_mod", "FM")) == "AM"
    fhss   = bool(d.get("fhss", False))
    slot[17] = ((0x80 if fhss else 0) | (0x40 if bw_nfm else 0)
                | (enc << 4) | (0x01 if am else 0))
    slot[18] = (slot[18] & 0xF0) | (1 if str(d.get("freq_band", "VHF/UHF")) == "HF" else 0)
    slot[19] = (slot[19] & 0xF0) | _STEP_ENC.get(str(d.get("step", "5k")), 0)
    off_s = str(d.get("offset_str", "0000.0000")).replace(".", "").zfill(7)[:7]
    for i, c in enumerate(off_s):
        slot[20 + i] = int(c) if c.isdigit() else 0
    return bytes(slot)


def patch_vfo_in_blob(blob: bytes, vfo_list: list[dict]) -> bytes:
    buf = bytearray(blob)
    for d in vfo_list:
        idx = int(d.get("index", 0))
        if idx >= 4:
            continue
        off = _VFO_RANGE[0] + idx * 32
        buf[off:off + 32] = encode_vfo_entry(d, bytes(buf[off:off + 32]))
    return bytes(buf)


def patch_functions_in_blob(blob: bytes, funcs: dict) -> bytes:
    buf  = bytearray(blob)
    base = _FUNC_RANGE[0]
    _P1  = {"sql":0,"save_mode":1,"vox":2,"backlight":3,"tdr":4,"tot":5,"beep":6,"voice":7,
            "dtmf_mode":9,"scan_mode":10,"ptt_id":11,"send_id_delay":12,"disp_a":13,
            "disp_b":14,"disp_c":15,"auto_key_lock":16,"alarm_mode":17,"alarm_sound":18,
            "tail_noise_clr":20,"pass_rep_clr":21,"pass_rep_det":22,"sound_tx_end":23,
            "cur_work_mode":24,"fm_radio":25,"key_lock":27,"power_msg":28,"bt_write":29,"r_tone":30}
    _P2  = {"vox_delay":0,"menu_quit_timer":1,"weather_ch":5,"divide_ch":6,"subaudio_scan":7,
            "vox_switch":8,"key_side1":9,"key_side1_long":10,"key_side2":11,"key_side2_long":12,
            "zone_a":13,"zone_b":14,"zone_c":15,"abuv_transfer":25,"sound_transfer":26}
    _P2B = {"key0_long":27,"key1_long":28,"key2_long":29,"key3_long":30,"key4_long":31}
    _P3B = {"key5_long":0,"key6_long":1,"key7_long":2,"key8_long":3,"key9_long":4}
    _P3  = {"fm_rx_interr":5,"breathing_light":6,"noaa_alarm":7,"fm_backlight":8}

    for f, off in _P1.items():
        if f in funcs:
            buf[base + off] = (buf[base + off] & 0xF0) | (int(funcs[f]) & 0xF)
    if "language" in funcs:
        buf[base + 8] = (buf[base + 8] & 0xF0) | (0 if funcs["language"] == "EN" else 1)
    if any(k in funcs for k in ("work_mode_a", "work_mode_b", "work_mode_c")):
        a = 1 if funcs.get("work_mode_a", "CH") == "CH" else 0
        b = 1 if funcs.get("work_mode_b", "CH") == "CH" else 0
        c = 1 if funcs.get("work_mode_c", "CH") == "CH" else 0
        buf[base + 26] = (buf[base + 26] & 0xC0) | a | (b << 2) | (c << 4)
    for f, off in _P2.items():
        if f in funcs:
            buf[base + 32 + off] = (buf[base + 32 + off] & 0xF0) | (int(funcs[f]) & 0xF)
    for f, off in _P2B.items():
        if f in funcs:
            buf[base + 32 + off] = (buf[base + 32 + off] & 0xE0) | (int(funcs[f]) & 0x1F)
    for f, off in _P3B.items():
        if f in funcs:
            buf[base + 64 + off] = (buf[base + 64 + off] & 0xE0) | (int(funcs[f]) & 0x1F)
    for f, off in _P3.items():
        if f in funcs:
            buf[base + 64 + off] = (buf[base + 64 + off] & 0xF0) | (int(funcs[f]) & 0xF)
    return bytes(buf)


def patch_dtmf_in_blob(blob: bytes, dtmf: dict) -> bytes:
    buf  = bytearray(blob)
    base = _DTMF_START
    main = dtmf.get("main") or {}
    if "my_id" in main:
        s = str(main["my_id"])
        for i in range(5):
            buf[base + i] = (_DTMF_CHARS.index(s[i]) if i < len(s) and s[i] in _DTMF_CHARS
                             else 0xFF)
    if "ptt_id"    in main: buf[base+6] = (buf[base+6] & 0xF0) | (int(main["ptt_id"])    & 0xF)
    if "last_send" in main: buf[base+7] = (buf[base+7] & 0xF0) | (int(main["last_send"]) & 0xF)
    if "last_stop" in main: buf[base+8] = (buf[base+8] & 0xF0) | (int(main["last_stop"]) & 0xF)
    for i, g in enumerate((dtmf.get("groups") or [])[:16]):
        s = str(g) if g and g != "—" else ""
        for j in range(6):
            buf[base + 32 + i * 16 + j] = (
                _DTMF_CHARS.index(s[j]) if j < len(s) and s[j] in _DTMF_CHARS else 0xFF
            )
    return bytes(buf)


def patch_aprs_in_blob(blob: bytes, aprs: dict) -> bytes:
    buf = bytearray(blob)

    def patch_at(base: int):
        def nib(f: str, off: int) -> None:
            if f in aprs:
                buf[base + off] = (buf[base + off] & 0xF0) | (int(aprs[f]) & 0xF)

        def flag(f: str, off: int) -> None:
            if f in aprs:
                buf[base + off] = (buf[base + off] & 0xF0) | (1 if aprs[f] else 0)

        flag("aprs_on", 0); flag("gps_on", 1)
        if "callsign" in aprs:
            cs = str(aprs["callsign"])[:6].upper().encode("ascii", errors="replace")
            cs = cs + b"\xFF" * (6 - len(cs))
            buf[base + 17:base + 23] = cs[:6]
        nib("ssid", 23)
        if "routing" in aprs:
            _R = {"None":0,"WIDE1-1":1,"WIDE2-2":2,"TRACE3-3":3,"Custom":4}
            buf[base + 24] = (buf[base + 24] & 0xF0) | _R.get(str(aprs["routing"]), 0)
        flag("my_position", 25)
        if "symbol" in aprs:
            _S = {"/[person":0,">car":1,"/-house":2,"boat":3,"other":4}
            sv = next((v for k, v in _S.items() if k in str(aprs["symbol"])), 0)
            buf[base + 26] = (buf[base + 26] & 0xF0) | sv
        if "tz" in aprs:
            from .decoder import _TZ_NAMES
            ti = next((i for i, n in enumerate(_TZ_NAMES) if n == aprs["tz"]), 13)
            buf[base + 6] = (buf[base + 6] & 0xE0) | (ti & 0x1F)
        nib("ch", 28); nib("priority", 29); nib("tx_delay", 30)
        flag("mute", 31); flag("decode_tone", 32); flag("rx_popup", 33)
        nib("beacon_type", 34); nib("beacon_time", 36)
        if "beacon_msg" in aprs:
            msg = str(aprs["beacon_msg"])[:32].encode("ascii", errors="replace")
            msg = msg + b"\xFF" * (32 - len(msg))
            buf[base + 79:base + 111] = msg[:32]

    # Patch REG copy (0xAF80) and ALT copy (ALT:0x0000)
    patch_at(35840)  # REG 0xAF80
    patch_at(44928)  # ALT 0x0000
    return bytes(buf)


_ZONE_NAMES_OFFSET = 0x09C80  # _DTMF_START + 0x2000, 16 × 16 bytes


def patch_zone_names_in_blob(blob: bytes, names: list[str]) -> bytes:
    """Write 16 zone names into a full read blob (16 × 16 bytes at offset 0x09C80).

    Only the first 12 bytes of each 16-byte slot are used for the name
    (GB2312, max 6 Chinese / 12 ASCII chars); bytes 12-15 are preserved.
    """
    buf = bytearray(blob)
    base = _ZONE_NAMES_OFFSET
    for i, name in enumerate(names[:16]):
        slot = bytearray(buf[base + i * 16:base + i * 16 + 16])
        try:
            encoded = name.encode("gb2312")[:12]
        except Exception:
            encoded = name.encode("ascii", errors="replace")[:12]
        for j in range(12):
            slot[j] = encoded[j] if j < len(encoded) else 0xFF
        buf[base + i * 16:base + i * 16 + 16] = slot
    return bytes(buf)


# ------------------------------------------------------------------ Channel

@dataclass(slots=True)
class Channel:
    index:      int
    rx_hz:      int
    tx_hz:      int | None
    rx_tone:    str
    tx_tone:    str
    bandwidth:  str        # "FM" | "NFM"
    power:      str        # "High" | "Med" | "Low"
    rx_mod:     str        # "FM" | "AM"
    encrypt:    int        # 0-3
    scrambler:  int        # 0-8
    busy_lock:  bool
    scan:       bool
    tx_enabled: bool
    fhss:       bool
    fhss_code:  str
    sig_group:  int
    ptt_id:     int
    name:       str
    raw:        bytes = field(repr=False)

    @property
    def duplex(self) -> str:
        if self.tx_hz is None or self.tx_hz == self.rx_hz:
            return ""
        return "+" if self.tx_hz > self.rx_hz else "-"

    @property
    def offset_hz(self) -> int:
        if self.tx_hz is None or self.tx_hz == self.rx_hz:
            return 0
        return abs(self.tx_hz - self.rx_hz)


def decode_channels(blob: bytes) -> list[Channel]:
    """Decode all valid channels from a raw channel blob (32 B/slot)."""
    channels: list[Channel] = []
    for idx in range(len(blob) // 32):
        d = blob[idx * 32:(idx + 1) * 32]
        rx = _dec_freq_bcd(d[0:4])
        if rx is None:
            continue
        tx = _dec_freq_bcd(d[4:8])
        flags  = d[15]
        misc14 = d[14]

        fhss_code = ""
        if d[19] == 0xA0:
            HX = "0123456789ABCDEF"
            fhss_code = (
                HX[(d[18] & 0x70) >> 4] + HX[d[18] & 0x0F] +
                HX[(d[17] & 0xF0) >> 4] + HX[d[17] & 0x0F] +
                HX[(d[16] & 0xF0) >> 4] + HX[d[16] & 0x0F]
            )

        channels.append(Channel(
            index=idx,
            rx_hz=rx,
            tx_hz=tx,
            rx_tone=_dec_tone(d[8:10]),
            tx_tone=_dec_tone(d[10:12]),
            bandwidth="NFM" if (flags >> 6) & 1 else "FM",
            power={0: "High", 1: "Med", 2: "Low"}.get(misc14 & 0x0F, "?"),
            rx_mod="AM" if (flags & 0x01) else "FM",
            encrypt=(flags >> 4) & 0x03,
            scrambler=(misc14 >> 4) & 0x0F,
            busy_lock=bool(flags & 0x08),
            scan=bool(flags & 0x04),
            tx_enabled=bool(flags & 0x02),
            fhss=bool((flags >> 7) & 1),
            fhss_code=fhss_code,
            sig_group=(d[12] & 0x0F) % 15,
            ptt_id=(d[13] & 0x0F) % 4,
            name=_dec_name(d[20:32]),
            raw=bytes(d),
        ))
    return channels


# ---------------------------------------------------------------------- VFO

@dataclass(slots=True)
class VFOEntry:
    index:      int
    rx_hz:      int
    offset_str: str
    offset_dir: str
    sig_group:  int
    rx_tone:    str
    tx_tone:    str
    bandwidth:  str
    power:      str
    rx_mod:     str
    scrambler:  int
    encrypt:    int
    busy_lock:  bool
    fhss:       bool
    freq_band:  str
    step:       str


def decode_vfo_entry(index: int, d: bytes) -> VFOEntry | None:
    """Decode a 32-byte VFO block."""
    rx = _dec_freq_digits(d)
    if rx is None:
        return None

    flags = d[17]
    STEP = {0:"5k",1:"6.25k",2:"8.33k",3:"10k",4:"12.5k",5:"25k",6:"50k",7:"100k",8:"200k",9:"500k"}
    DIR  = {0:"simplex", 1:"+", 2:"-"}

    raw_off = d[20:27]
    s = "".join(str(b) for b in raw_off)
    offset_str = (s[:-4] + "." + s[-4:]) if len(s) > 4 else s

    return VFOEntry(
        index=index,
        rx_hz=rx,
        offset_str=offset_str,
        offset_dir=DIR.get((d[14] >> 4) & 0x03, "?"),
        sig_group=d[14] & 0x0F,
        rx_tone=_dec_tone(d[8:10]),
        tx_tone=_dec_tone(d[10:12]),
        bandwidth="NFM" if (flags >> 6) & 1 else "FM",
        power={0:"High", 1:"Med", 2:"Low"}.get(d[16] & 0x0F, "?"),
        rx_mod="AM" if (flags & 0x01) else "FM",
        scrambler=(d[16] >> 4) & 0x0F,
        encrypt=(flags >> 4) & 0x03,
        busy_lock=bool(d[13] & 0x0F),
        fhss=bool((flags >> 7) & 1),
        freq_band="HF" if (d[18] & 0x0F) == 1 else "VHF/UHF",
        step=STEP.get(d[19] & 0x0F, "?"),
    )


# ---------------------------------------------------------------- Functions

def decode_functions(data: bytes) -> dict:
    """Decode 128-byte function settings block (radio addr 0x9000)."""
    if len(data) < 96:
        return {}
    p1, p2, p3 = data[0:32], data[32:64], data[64:96]
    return {
        "sql":            p1[0]  & 0xF,
        "save_mode":      p1[1]  & 0xF,
        "vox":            p1[2]  & 0xF,
        "backlight":      p1[3]  & 0xF,
        "tdr":            p1[4]  & 0xF,
        "tot":            p1[5]  & 0xF,
        "beep":           p1[6]  & 0xF,
        "voice":          p1[7]  & 0xF,
        "language":       {0:"EN", 1:"CN"}.get(p1[8] & 0xF, "?"),
        "dtmf_mode":      p1[9]  & 0xF,
        "scan_mode":      p1[10] & 0xF,
        "ptt_id":         p1[11] & 0xF,
        "send_id_delay":  p1[12] & 0xF,
        "disp_a":         p1[13] & 0xF,
        "disp_b":         p1[14] & 0xF,
        "disp_c":         p1[15] & 0xF,
        "auto_key_lock":  p1[16] & 0xF,
        "alarm_mode":     p1[17] & 0xF,
        "alarm_sound":    p1[18] & 0xF,
        "tail_noise_clr": p1[20] & 0xF,
        "pass_rep_clr":   p1[21] & 0xF,
        "pass_rep_det":   p1[22] & 0xF,
        "sound_tx_end":   p1[23] & 0xF,
        "cur_work_mode":  p1[24] & 0xF,
        "fm_radio":       p1[25] & 0xF,
        "work_mode_a":    {0:"VFO", 1:"CH"}.get(p1[26] & 0x03, "?"),
        "work_mode_b":    {0:"VFO", 1:"CH"}.get((p1[26] >> 2) & 0x03, "?"),
        "work_mode_c":    {0:"VFO", 1:"CH"}.get((p1[26] >> 4) & 0x03, "?"),
        "key_lock":       p1[27] & 0xF,
        "power_msg":      p1[28] & 0xF,
        "bt_write":       p1[29] & 0xF,
        "r_tone":         p1[30] & 0xF,
        "vox_delay":      p2[0]  & 0xF,
        "menu_quit_timer":p2[1]  & 0xF,
        "weather_ch":     p2[5]  & 0xF,
        "divide_ch":      p2[6]  & 0xF,
        "subaudio_scan":  p2[7]  & 0xF,
        "vox_switch":     p2[8]  & 0xF,
        "key_side1":      p2[9]  & 0xF,
        "key_side1_long": p2[10] & 0xF,
        "key_side2":      p2[11] & 0xF,
        "key_side2_long": p2[12] & 0xF,
        "zone_a":         p2[13] & 0xF,
        "zone_b":         p2[14] & 0xF,
        "zone_c":         p2[15] & 0xF,
        "abuv_transfer":  p2[25] & 0xF,
        "sound_transfer": p2[26] & 0xF,
        "key0_long":      p2[27] & 0x1F,
        "key1_long":      p2[28] & 0x1F,
        "key2_long":      p2[29] & 0x1F,
        "key3_long":      p2[30] & 0x1F,
        "key4_long":      p2[31] & 0x1F,
        "key5_long":      p3[0]  & 0x1F,
        "key6_long":      p3[1]  & 0x1F,
        "key7_long":      p3[2]  & 0x1F,
        "key8_long":      p3[3]  & 0x1F,
        "key9_long":      p3[4]  & 0x1F,
        "fm_rx_interr":   p3[5]  & 0xF,
        "breathing_light":p3[6]  & 0xF,
        "noaa_alarm":     p3[7]  & 0xF,
        "fm_backlight":   p3[8]  & 0xF,
    }


# -------------------------------------------------------------------- DTMF

def decode_dtmf(blob: bytes) -> tuple[dict, list[str]]:
    """Decode DTMF settings from a 384-byte slice of the 0xA000 region."""
    main = {
        "my_id":     _dec_dtmf_id(blob, 0, 5),
        "ptt_id":    blob[6] & 0xF,
        "last_send": blob[7] & 0xF,
        "last_stop": blob[8] & 0xF,
    }
    groups = [_dec_dtmf_id(blob, 32 + i * 16, 6) for i in range(16)]
    return main, groups


# --------------------------------------------------------------- Modulation

def decode_modulation(dat: bytes) -> dict:
    """Decode 256-byte modulation block (radio addr 0xB000)."""
    def le16(o: int) -> int:
        return dat[o] | (dat[o + 1] << 8)

    fm  = [le16(i * 2) for i in range(16)]
    am  = [le16(34 + i * 2) for i in range(16)]
    ssb = []
    for i in range(16):
        base   = 69 + i * 5
        freq   = le16(base)
        bw     = dat[base + 2] % 6
        offset = le16(base + 3)
        if offset >= 0x8000:
            offset -= 0x10000
        ssb.append({"freq": freq, "bw": bw, "beat": offset})

    return {
        "fm": fm, "fm_cur": dat[32] % 16, "work_mode": dat[33] % 2,
        "am": am, "am_cur": dat[66] % 16, "mod_mode":  dat[67] % 5, "am_gain": dat[68] % 37,
        "ssb": ssb, "ssb_cur": dat[149] % 16, "ssb_step": dat[150] % 6,
        "am_step": dat[151] % 4, "ssb_gain": dat[152] % 37,
    }


# ------------------------------------------------------------- Zone names

def decode_zone_names(blob: bytes) -> list[str]:
    """Decode 16 zone names from a 256-byte block (radio addr 0xC000)."""
    names = []
    for i in range(16):
        raw = blob[i * 16:(i + 1) * 16]
        end = next((j for j, b in enumerate(raw[:12]) if b in (0x00, 0xFF)), 12)
        try:
            names.append(raw[:end].decode("gb2312") if end else "")
        except Exception:
            names.append(raw[:end].decode("ascii", errors="replace") if end else "")
    return names


def decode_mod_ch_names(blob: bytes) -> list[dict[str, str]]:
    """Decode 3×16 modulation channel names from a 768-byte block (0xD000)."""
    def _name(off: int) -> str:
        raw = blob[off:off + 16]
        end = next((j for j, b in enumerate(raw[:12]) if b in (0x00, 0xFF)), 12)
        try:
            return raw[:end].decode("gb2312") if end else ""
        except Exception:
            return raw[:end].decode("ascii", errors="replace") if end else ""

    return [
        {"fm": _name(i * 16), "am": _name(256 + i * 16), "ssb": _name(512 + i * 16)}
        for i in range(16)
    ]


# ----------------------------------------------------------------------- APRS

_TZ_NAMES = [
    "UTC-12","UTC-11","UTC-10","UTC-9","UTC-8","UTC-7","UTC-6","UTC-5",
    "UTC-4","UTC-3:30","UTC-3","UTC-2","UTC-1","UTC",
    "UTC+1","UTC+2","UTC+3","UTC+3:30","UTC+4","UTC+4:30","UTC+5",
    "UTC+5:30","UTC+5:45","UTC+6","UTC+7","UTC+8","UTC+9",
]


def decode_aprs(dat: bytes) -> dict | None:
    """Decode APRS/GPS config from the 128-byte ALT:0x0000 block."""
    if len(dat) < 42:
        return None
    ns = "N" if dat[7] == 78 else "S"
    ew = "W" if dat[11] == 87 else "E"
    alt = dat[15] | (dat[16] << 8)
    if alt >= 0x8000:
        alt -= 0x10000
    cs_raw = bytes(b for b in dat[17:23] if b != 0xFF)
    tz_idx = (dat[6] & 0x1F) % len(_TZ_NAMES)
    ROUTING = {0:"None", 1:"WIDE1-1", 2:"WIDE2-2", 3:"TRACE3-3", 4:"Custom", 5:"Custom"}
    SYMBOL  = {0:"/[person", 1:">car", 2:"/- house", 3:"boat", 4:"other"}
    return {
        "aprs_on":     bool(dat[0] & 0xF),
        "gps_on":      bool(dat[1] & 0xF),
        "lat":         f"{dat[9]}°{dat[8]}'{dat[10]}\" {ns}",
        "lon":         f"{dat[13]}°{dat[12]}'{dat[14]}\" {ew}",
        "altitude_m":  alt,
        "callsign":    cs_raw.decode("ascii", errors="replace").strip(),
        "ssid":        dat[23] & 0xF,
        "routing":     ROUTING.get(dat[24] & 0xF, "?"),
        "my_position": bool(dat[25] & 0xF),
        "symbol":      SYMBOL.get(dat[26] & 0xF, "?"),
        "tz":          _TZ_NAMES[tz_idx],
        "ch":          dat[28] & 0xF,
        "priority":    dat[29] & 0xF,
        "tx_delay":    dat[30] & 0xF,
        "mute":        bool(dat[31] & 0xF),
        "decode_tone": bool(dat[32] & 0xF),
        "rx_popup":    bool(dat[33] & 0xF),
        "beacon_type": dat[34] & 0xF,
        "beacon_time": dat[36] & 0xF,
        "beacon_msg":  dat[79:111].split(b"\xFF")[0].split(b"\x00")[0].decode("ascii", errors="replace").strip(),
    }


# ------------------------------------------------------------------ Utility

def hex_dump(data: bytes, base: int = 0, cols: int = 16) -> str:
    lines = []
    for i in range(0, len(data), cols):
        chunk = data[i:i + cols]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        asc_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"  {base + i:05x}:  {hex_part:<{cols * 3}}  {asc_part}")
    return "\n".join(lines)
