"""Offline verification of the protocol stack.

Part 1 — capture replay: feed the device-side notifications of
debug/2025_08_16/capture1.json through the stack and compare our writes to
the captured ones.  Handshake frames must byte-match (the KEX request
carries a fresh keypair, so only its structure is asserted).

NOTE the captured post-handshake ciphertext can never be decrypted in a
replay: it belongs to the captured session's ephemeral keys, not ours.
That's what part 2 is for.

Part 2 — loopback: FakeDevice runs the genuine server side of the
handshake (own X25519 keypair, same PSK/HKDF/CTR primitives), so the full
encrypted path — AES-CTR in both directions, inner COBS, CommandId
dispatch — is exercised end-to-end.

Run:  pyenv/bin/python tests/replay_capture.py
"""

import asyncio
import json
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)

from geberitv2.protocol.cobs_framing import CobsFraming
from geberitv2.protocol.commands import CommandChannel
from geberitv2.protocol.frames import CommandId, decode_frame, encode_frame
from geberitv2.protocol.hdlc import (
    Hdlc,
    U_RSET,
    decode_uframe_type,
    encode_iframe,
    encode_uframe,
    iframe_ns,
    is_iframe,
    is_sframe,
)
from geberitv2.protocol.security import (
    DEFAULT_PSK,
    MSG_ENCRYPT_PARAMS_RES,
    MSG_ENCRYPTED,
    MSG_KEY_EXCHANGE_REQ,
    MSG_KEY_EXCHANGE_RES,
    MSG_VERSION_RES,
    AesCtr,
    Security,
    _aes_cmac,
    _hkdf_sha256,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("replay")

CAPTURE = Path(__file__).resolve().parents[2] / "debug/2025_08_16/capture1.json"
GATT_CHUNK = 20
SEC_CHUNK = 63


def load_capture(path):
    """-> list of (is_write, bytes) for handle 0x1e writes / 0x20 notifications."""
    pkts = json.load(open(path))
    seq = []
    for p in pkts:
        att = p["_source"]["layers"].get("btatt", {})
        op, handle, val = att.get("btatt.opcode"), att.get("btatt.handle"), att.get("btatt.value")
        if not val:
            continue
        data = bytes(int(x, 16) for x in val.split(":"))
        if op == "0x52" and handle == "0x001e":
            # capture logs each write twice; skip consecutive duplicates
            if not seq or seq[-1] != (True, data):
                seq.append((True, data))
        elif op == "0x1b" and handle == "0x0020":
            seq.append((False, data))
    return seq


def build_stack(gatt_send):
    outer = CobsFraming(gatt_send, max_chunk=GATT_CHUNK)
    hdlc = Hdlc(outer.send_frame)
    sec = Security(hdlc.send)
    inner = CobsFraming(sec.send, max_chunk=SEC_CHUNK)
    cmds = CommandChannel(inner)
    outer.on_frame = hdlc.feed
    hdlc.on_data = sec.feed
    sec.on_data = inner.feed
    return outer, hdlc, sec, inner, cmds


# --------------------------------------------------------------------------
# part 1: capture replay
# --------------------------------------------------------------------------


async def replay_capture():
    seq = load_capture(CAPTURE)
    written = []
    ua_count = 0

    async def gatt_send(data: bytes):
        written.append(data)
        await asyncio.sleep(0)

    outer, hdlc, sec, inner, cmds = build_stack(gatt_send)

    # the capture holds several connect cycles; stop feeding when the second
    # session's UA (0x63) frame arrives — it belongs to a new handshake
    orig_feed = hdlc.feed

    def on_outer_frame(payload):
        nonlocal ua_count
        if payload == b"\x63":
            ua_count += 1
        orig_feed(payload)

    outer.on_frame = on_outer_frame

    async def feed_all():
        # don't feed the first notification until our first write is out —
        # that's when the link is "up" and the UA can only be a response
        while not written:
            await asyncio.sleep(0.005)
        for n in (d for w, d in seq if not w):
            if ua_count >= 2:
                return
            outer.feed(n)
            await asyncio.sleep(0.02)

    feeder = asyncio.ensure_future(feed_all())
    await hdlc.reset(timeout=0.3)
    await sec.initialize()
    assert sec.encrypted, "handshake did not establish encryption"
    feeder.cancel()
    log.info("handshake done, protocol v%d, writes so far: %d",
             sec.protocol_version, len(written))

    captured_writes = [d for w, d in seq if w]
    n = min(len(captured_writes), len(written))
    log.info("write compare: %d captured vs %d generated",
             len(captured_writes), len(written))
    mismatches = []
    for i in range(n):
        if captured_writes[i] != written[i]:
            mismatches.append(i)
            log.info("  %d !! captured:  %s", i, captured_writes[i].hex())
            log.info("       generated: %s", written[i].hex())

    # the only tolerated mismatches are the KEX request chunks (fresh keypair)
    from cobs.cobs import decode as cobs_decode

    kex = cobs_decode(b"".join(written[i] for i in mismatches)[1:-1])
    assert kex[0] == 0x44 and kex[1] == MSG_KEY_EXCHANGE_REQ and kex[50] == 0x00
    log.info("KEX request ok: ctrl=0x%02x type=0x%02x keyset=%d (%d chunks)",
             kex[0], kex[1], kex[50], len(mismatches))
    log.info("part 1 PASS")


# --------------------------------------------------------------------------
# part 2: loopback through a fake device
# --------------------------------------------------------------------------


class FakeDevice:
    """Peripheral end of the link: parses COBS+HDLC, runs the server side of
    the security handshake and answers CommandId frames.  All crypto is the
    same primitive set the real firmware implements."""

    def __init__(self, notify):
        self.notify = notify  # callable(bytes) -> feed into client outer.feed
        self.salt = os.urandom(16)
        self.iv = os.urandom(16)
        self.priv = X25519PrivateKey.generate()
        self.pub = self.priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.enc = None  # device->client
        self.dec = None  # client->device
        self.ns = 0
        self.nr = 0

        async def emit(data: bytes):
            self.notify(data)

        self.srv_outer = CobsFraming(emit, max_chunk=GATT_CHUNK)
        self.srv_inner = CobsFraming(self._enc_send, max_chunk=SEC_CHUNK)
        self.srv_outer.on_frame = self._on_hdlc
        self.srv_inner.on_frame = self._on_cmd
        self.datapoints = {12: b"8645", 13: b"\x00"}

    # -- client -> device ----------------------------------------------------

    def feed_gatt(self, data: bytes):
        self.srv_outer.feed(data)

    def _on_hdlc(self, frame: bytes):
        b0 = frame[0]
        if not is_iframe(b0):
            if not is_sframe(b0) and decode_uframe_type(b0) == U_RSET:
                asyncio.ensure_future(
                    self.srv_outer.send_frame(encode_uframe(12)))  # UA
            return
        self.nr = (iframe_ns(b0) + 1) % 8
        self._on_sec(frame[1:])

    def _on_sec(self, payload: bytes):
        t = payload[0]
        if t == 0x00:
            self._reply_raw(bytes([MSG_VERSION_RES, 0, 5, 0, 0, 0, 1]))
        elif t == 0x10:
            self._reply_raw(
                bytes([MSG_ENCRYPT_PARAMS_RES]) + self.salt + self.iv + b"\x03\x03")
        elif t == MSG_KEY_EXCHANGE_REQ:
            client_pub, client_cmac = payload[1:33], payload[33:49]
            kmac = _hkdf_sha256(DEFAULT_PSK, self.salt, b"", 16)
            assert _aes_cmac(kmac, client_pub) == client_cmac, \
                "client key-exchange CMAC mismatch"
            shared = self.priv.exchange(X25519PublicKey.from_public_bytes(client_pub))
            okm = _hkdf_sha256(shared, self.salt, b"", 32)
            self.dec = AesCtr(self.iv, okm[16:32])  # client's tx half
            self.enc = AesCtr(self.iv, okm[:16])    # client's rx half
            self._reply_raw(
                bytes([MSG_KEY_EXCHANGE_RES]) + self.pub + _aes_cmac(kmac, self.pub))
        elif t == MSG_ENCRYPTED:
            self.srv_inner.feed(self.dec.update(payload[1:]))

    def _reply_raw(self, payload: bytes):
        asyncio.ensure_future(self.srv_outer.send_frame(
            encode_iframe(self.nr, self.ns, payload)))
        self.ns = (self.ns + 1) % 8

    # -- inner CommandId layer ------------------------------------------------

    # two fake data points:
    #   DP 12 (String, Protected)  = pairing secret
    #   DP 20 (Enum, Status)       = notifiable fan state
    INVENTORY = [
        (12, None, bytes([0, 8, 0,0,0,0, 4,0,0,0, 4])),   # v0 String 0..4 Protected
        (20, 2,    bytes([0, 10, 0,0,0,0, 4,0,0,0, 1])),  # v0 Enum 0..4 Status, 2 inst
    ]

    def _on_cmd(self, data: bytes):
        f = decode_frame(data)
        if f["id"] == CommandId.Unlock:
            asyncio.ensure_future(self.srv_inner.send_frame(
                encode_frame(CommandId.UnlockAck)))
        elif f["id"] == CommandId.Inventory:
            asyncio.ensure_future(self._send_inventory())
        elif f["id"] == CommandId.NotifyEnable:
            asyncio.ensure_future(self.srv_inner.send_frame(
                encode_frame(CommandId.NotifyAck, dpid=f["dpid"],
                             instance=f["instance"], payload=b"\x00")))
            if f["dpid"] == 20:
                asyncio.ensure_future(self._push_notify(f["dpid"], f["instance"]))
        elif f["id"] == CommandId.ReadCmd:
            value = self.datapoints.get(f["dpid"], b"")
            asyncio.ensure_future(self.srv_inner.send_frame(
                encode_frame(CommandId.ReadAns, dpid=f["dpid"],
                             instance=f["instance"], payload=value)))
        elif f["id"] == CommandId.WriteCmd:
            self.datapoints[f["dpid"]] = f["payload"]
            asyncio.ensure_future(self.srv_inner.send_frame(
                encode_frame(CommandId.WriteAck, dpid=f["dpid"],
                             instance=f["instance"])))

    async def _send_inventory(self):
        await self.srv_inner.send_frame(
            encode_frame(CommandId.InventoryCount,
                         payload=len(self.INVENTORY).to_bytes(2, "little")))
        for dpid, inst, payload in self.INVENTORY:
            await self.srv_inner.send_frame(
                encode_frame(CommandId.InventoryData, dpid=dpid,
                             instance=inst, payload=payload))

    async def _push_notify(self, dpid, inst):
        await asyncio.sleep(0.05)
        await self.srv_inner.send_frame(
            encode_frame(CommandId.NotifyData, dpid=dpid, instance=inst,
                         payload=b"\x02"))

    async def _enc_send(self, chunk: bytes):
        await self.srv_outer.send_frame(
            encode_iframe(self.nr, self.ns, bytes([MSG_ENCRYPTED]) + self.enc.update(chunk)))
        self.ns = (self.ns + 1) % 8


async def loopback():
    outer, hdlc, sec, inner, cmds = build_stack(None)
    device = FakeDevice(outer.feed)

    async def gatt_send(data: bytes):
        device.feed_gatt(data)
        await asyncio.sleep(0)

    outer._send = gatt_send

    await hdlc.reset(timeout=0.3)
    await sec.initialize()
    assert sec.encrypted
    log.info("loopback handshake ok (protocol v%d)", sec.protocol_version)

    f = await cmds.unlock(timeout=3.0)
    assert f["id"] == CommandId.UnlockAck
    log.info("unlock -> %s", f["id"].name)

    f = await cmds.read(12, timeout=3.0)
    assert f["id"] == CommandId.ReadAns and f["payload"] == b"8645"
    log.info("read dpid12 -> %r", f["payload"])

    f = await cmds.write(13, b"\x12\x34", timeout=3.0)
    assert f["id"] == CommandId.WriteAck
    f = await cmds.read(13, timeout=3.0)
    assert f["payload"] == b"\x12\x34"
    log.info("write/read dpid13 -> %r", f["payload"])

    defs = await cmds.inventory(timeout=3.0)
    assert len(defs) == 2
    d12 = cmds.defs[12]
    assert d12.name == "DP_PAIRING_SECRET" and d12.type_name == "String"
    assert "Control number" in d12.description
    d20 = cmds.defs[20]
    assert d20.instances == 2 and d20.notifiable and not d12.notifiable
    log.info("inventory: %s (%s, %s), %s (%s, %s, inst=%d)",
             d12.name, d12.type_name, d12.behavior_name,
             d20.name, d20.type_name, d20.behavior_name, d20.instances)

    pushed = []
    cmds.on_unsolicited = pushed.append
    f = await cmds.notify_enable(20, timeout=3.0)
    assert f["id"] == CommandId.NotifyAck
    await asyncio.sleep(0.3)
    assert len(pushed) == 1 and pushed[0]["id"] == CommandId.NotifyData
    assert cmds.describe_value(pushed[0]) == "2"
    log.info("notify_enable DP20 -> ack; pushed NotifyData %s",
             cmds.describe_value(pushed[0]))

    log.info("part 2 PASS")


async def main():
    if CAPTURE.exists():
        await replay_capture()
    else:
        log.warning("capture %s not found - skipping part 1", CAPTURE)
    await loopback()
    print("\nRESULT: PASS")


if __name__ == "__main__":
    asyncio.run(main())
