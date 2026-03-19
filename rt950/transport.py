"""BLE serial transport for RT-950 Pro."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from .protocol import (
    INIT_CHAR_UUID,
    HANDSHAKE, ACK,
    READ_SEGMENTS, WRITE_SEGMENTS, BLOCK_SIZE,
    build_xor_frame, apply_xor,
)


class BLESerialTransport:
    """Emulates a serial link over BLE GATT for RT-950 Pro.

    The radio exposes a single WRITE+NOTIFY characteristic (0xFFE1) that
    carries the same framing as the wired serial protocol. An init token
    must be written to 0xFF31 before the handshake.
    """

    MTU_FALLBACK = 20

    def __init__(self, client: BleakClient, char_uuid: str, *, verbose: bool = False):
        self.client = client
        self.char_uuid = char_uuid
        self.verbose = verbose
        self._buf = bytearray()
        self._key: bytes | None = None
        self.model: str | None = None
        self._rng = random.Random()
        self._event = asyncio.Event()

    # ------------------------------------------------------------------ I/O

    def _on_notify(self, _: BleakGATTCharacteristic, data: bytearray) -> None:
        if self.verbose:
            print(f"  ← {len(data):3d}B  {bytes(data).hex()}")
        self._buf.extend(data)
        self._event.set()

    @property
    def _payload_size(self) -> int:
        mtu = getattr(self.client, "mtu_size", None)
        return (mtu - 3) if (mtu and mtu > 3) else self.MTU_FALLBACK

    async def start_notify(self) -> None:
        await self.client.start_notify(self.char_uuid, self._on_notify)
        if self.verbose:
            print(f"  MTU={getattr(self.client, 'mtu_size', '?')}  payload={self._payload_size}B")

    async def _write(self, data: bytes) -> None:
        n = self._payload_size
        chunks = [data[i:i + n] for i in range(0, len(data), n)]
        for i, chunk in enumerate(chunks):
            if self.verbose:
                print(f"  → {len(chunk):3d}B  {chunk.hex()}")
            try:
                await self.client.write_gatt_char(self.char_uuid, chunk, response=False)
            except Exception:
                await self.client.write_gatt_char(self.char_uuid, chunk, response=True)
            if i < len(chunks) - 1:
                await asyncio.sleep(0.01)

    async def _read_exact(self, n: int, timeout: float = 5.0) -> bytes:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while len(self._buf) < n:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError(f"Timeout waiting for {n} bytes (have {len(self._buf)})")
            self._event.clear()
            try:
                await asyncio.wait_for(self._event.wait(), timeout=min(remaining, 1.0))
            except asyncio.TimeoutError:
                pass
        result = bytes(self._buf[:n])
        self._buf = self._buf[n:]
        return result

    # ------------------------------------------------------------ Handshake

    async def _send_init_token(self) -> None:
        """Write the 20-byte init token to 0xFF31; radio responds with '!!!!'."""
        token = b"????\x02" + bytes(self._rng.randint(0, 255) for _ in range(15))
        if self.verbose:
            print(f"  INIT  {token.hex()}")
        await self.client.write_gatt_char(INIT_CHAR_UUID, token, response=True)
        await asyncio.sleep(1.2)
        self._buf.clear()

    async def handshake(self) -> str:
        """Full handshake: init token → PROGRAMBT9000U → F → M → SEND.

        Returns the radio model string.
        """
        print("  Handshake...", end=" ", flush=True)

        await self._send_init_token()

        await self._write(HANDSHAKE)
        ack = await self._read_exact(1, timeout=5.0)
        retries = 0
        while ack != ACK and retries < 32:
            ack = await self._read_exact(1, timeout=2.0)
            retries += 1
        if ack != ACK:
            raise RuntimeError(f"No ACK after handshake (got: {ack.hex()})")

        await self._write(b"F")
        await self._read_exact(16, timeout=5.0)

        await self._write(b"M")
        first = await self._read_exact(1, timeout=5.0)
        model_raw = (await self._read_exact(12, timeout=5.0)) if first == ACK else (first + await self._read_exact(11, timeout=5.0))
        model = model_raw.decode("ascii", errors="replace").strip("\x00 \xff\x01-\x1f")
        self.model = model if model.startswith("RT-") else "RT-950 PRO"

        await asyncio.sleep(0.1)
        self._buf.clear()

        frame, key = build_xor_frame(self._rng)
        await self._write(frame)
        ack2 = await self._read_exact(1, timeout=5.0)
        if ack2 != ACK:
            raise RuntimeError(f"No ACK after SEND (got: {ack2.hex()})")

        self._key = key
        print(f"OK  (model={self.model!r}  key={key.decode()!r}  MTU={getattr(self.client, 'mtu_size', '?')}B)")
        return self.model

    # ---------------------------------------------------------------- Clone

    async def read_clone(
        self,
        segments: list[tuple[int, int, int]] | None = None,
        *,
        progress: bool = True,
        progress_cb: Callable[[int], None] | None = None,
    ) -> bytes:
        """Read radio memory. Returns raw bytes (45,056 B by default)."""
        if segments is None:
            segments = READ_SEGMENTS
        if self._key is None:
            await self.handshake()

        total = sum(s[2] for s in segments) // BLOCK_SIZE
        done = 0
        raw = bytearray()

        for cmd, start, length in segments:
            for off in range(0, length, BLOCK_SIZE):
                addr = start + off
                header = bytes([cmd, (addr >> 8) & 0xFF, addr & 0xFF, BLOCK_SIZE])
                await self._write(header)
                block = await self._read_exact(4 + BLOCK_SIZE, timeout=8.0)
                payload = bytearray(block[4:])
                raw.extend(apply_xor(payload, self._key))
                done += 1
                pct = done * 100 // total
                if progress_cb is not None:
                    progress_cb(pct)
                elif progress:
                    bar = "█" * (pct // 5) + "░" * (20 - pct // 5)
                    print(f"\r  Reading: [{bar}] {pct:3d}% ({done}/{total})", end="", flush=True)

        await self._write(b"E")
        if progress and progress_cb is None:
            print()
        return bytes(raw)

    async def write_clone(
        self,
        data: bytes,
        segments: list[tuple[int, int, int]] | None = None,
        *,
        progress: bool = True,
        progress_cb: Callable[[int], None] | None = None,
    ) -> None:
        """Write data to radio memory."""
        if segments is None:
            segments = WRITE_SEGMENTS
        if self._key is None:
            await self.handshake()

        expected = sum(s[2] for s in segments)
        if len(data) != expected:
            raise ValueError(f"Data size {len(data)} B != expected {expected} B")

        total = expected // BLOCK_SIZE
        done = 0
        offset = 0

        for cmd, start, length in segments:
            for off in range(0, length, BLOCK_SIZE):
                addr = start + off
                chunk = apply_xor(bytearray(data[offset:offset + BLOCK_SIZE]), self._key)
                header = bytes([cmd, (addr >> 8) & 0xFF, addr & 0xFF, BLOCK_SIZE])
                await self._write(header + chunk)
                ack = await self._read_exact(1, timeout=8.0)
                if ack != ACK:
                    raise RuntimeError(f"No ACK writing block 0x{addr:04x} (got: {ack.hex()})")
                offset += BLOCK_SIZE
                done += 1
                pct = done * 100 // total
                if progress_cb is not None:
                    progress_cb(pct)
                elif progress:
                    bar = "█" * (pct // 5) + "░" * (20 - pct // 5)
                    print(f"\r  Writing: [{bar}] {pct:3d}% ({done}/{total})", end="", flush=True)

        await self._write(b"E")
        if progress and progress_cb is None:
            print()

