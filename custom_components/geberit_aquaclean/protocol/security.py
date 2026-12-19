"""Geberit.ComLib.Bluetooth.Crypto Security layer.

Handshake (all messages inside I-frame payloads, first byte = type):
  -> 0x00                                VersionRequest
  <- 0x01 | fw | u16BE | hw | proto-1    VersionResponse
  -> 0x10                                EncryptParamsRequest
  <- 0x11 | salt(16) | ctr_iv(16) | keyset_bitmap u16LE
  -> 0x12 | client_pub(32) | CMAC(16) | keyset(1)
  <- 0x13 | server_pub(32) | CMAC(16)

Key derivation (verified against live captures):
  kmac = HKDF-SHA256(ikm=PSK,    salt=salt, info='', 16)
  cmac = AES-CMAC(kmac, pubkey)            # authenticates the ECDH exchange
  okm  = HKDF-SHA256(ikm=X25519, salt=salt, info='', 32)
  rx_key = okm[0:16]   tx_key = okm[16:32]
  CTR0 = ctr_iv (same 16B block for both directions)

Data frames: 0x20 | AES-128-CTR(CommandId-frame stream)
             0x21 | plaintext (protocol v1 only)

The CTR keystream is continuous per direction — it does NOT reset per
frame/message.
"""

import asyncio
import logging
from typing import Awaitable, Callable, Dict, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import cmac, hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

log = logging.getLogger(__name__)

# security layer message types
MSG_VERSION_REQ = 0x00
MSG_VERSION_RES = 0x01
MSG_ENCRYPT_PARAMS_REQ = 0x10
MSG_ENCRYPT_PARAMS_RES = 0x11
MSG_KEY_EXCHANGE_REQ = 0x12
MSG_KEY_EXCHANGE_RES = 0x13
MSG_ENCRYPTED = 0x20
MSG_PLAIN = 0x21

HANDSHAKE_TIMEOUT = 2.0

# hardcoded pre-shared key, keyset index 0 (Geberit.ComLib.Bluetooth.cs:25288)
DEFAULT_PSK = bytes.fromhex("d1218a89f60ac2942d442079745097be")
DEFAULT_KEYSET = 0

# keyset -> psk; additional entries can be injected (KeySetConfiguration)
KEYSETS: Dict[int, bytes] = {DEFAULT_KEYSET: DEFAULT_PSK}


def _hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def _aes_cmac(key: bytes, data: bytes) -> bytes:
    c = cmac.CMAC(algorithms.AES(key))
    c.update(data)
    return c.finalize()


class AesCtr:
    """AES-128-CTR as used by the Geberit Security layer: AES-ECB over a
    16-byte counter block; the last 4 bytes increment big-endian per block.
    The keystream is continuous across calls (stream cipher semantics)."""

    def __init__(self, counter_block: bytes, key: bytes):
        assert len(counter_block) == 16 and len(key) == 16
        self._ctr = bytearray(counter_block)
        self._enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        self._ks = b""
        self._pos = 16  # forces key-stream generation on first update()

    def _generate(self):
        self._ks = self._enc.update(bytes(self._ctr))
        self._pos = 0
        n = int.from_bytes(self._ctr[12:], "big")
        self._ctr[12:] = (n + 1).to_bytes(4, "big")

    def update(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        for i, b in enumerate(data):
            if self._pos >= 16:
                self._generate()
            out[i] = b ^ self._ks[self._pos]
            self._pos += 1
        return bytes(out)


class SecurityError(Exception):
    pass


class Security:
    """Sits on top of Hdlc; exposes send()/on_data for the inner COBS layer."""

    def __init__(self, send: Callable[[bytes], Awaitable[None]]):
        self._send = send
        self.on_data: Optional[Callable[[bytes], None]] = None
        self._waiters: Dict[int, asyncio.Future] = {}
        self._early: Dict[int, bytes] = {}  # responses that arrived before _expect
        self._enc: Optional[AesCtr] = None
        self._dec: Optional[AesCtr] = None
        self.encrypted = False
        self.protocol_version = 0

    # -- handshake ----------------------------------------------------------

    def _expect(self, msg_type: int) -> asyncio.Future:
        fut = asyncio.get_running_loop().create_future()
        if msg_type in self._early:
            fut.set_result(self._early.pop(msg_type))
        else:
            self._waiters[msg_type] = fut
        return fut

    async def initialize(self):
        """Version query + ECDH key exchange (Security.InitializeDataExchange)."""
        # 1) protocol version
        fut = self._expect(MSG_VERSION_RES)
        await self._send(bytes([MSG_VERSION_REQ]))
        res = await asyncio.wait_for(fut, HANDSHAKE_TIMEOUT)
        self.protocol_version = res[6] + 1
        log.info(
            "VersionResponse: fw=%d.%d.%d hw=%d protocol=v%d",
            res[1], res[2], int.from_bytes(res[3:5], "big"), res[5], self.protocol_version,
        )
        if self.protocol_version <= 1:
            self.encrypted = False
            log.warning("Encryption disabled (protocol v%d)", self.protocol_version)
            return

        # 2) encryption parameters
        fut = self._expect(MSG_ENCRYPT_PARAMS_RES)
        await self._send(bytes([MSG_ENCRYPT_PARAMS_REQ]))
        res = await asyncio.wait_for(fut, HANDSHAKE_TIMEOUT)
        if len(res) < 33:
            raise SecurityError("EncryptParamsResponse too short")
        salt = res[1:17]
        ctr_iv = res[17:33]
        keyset_bitmap = int.from_bytes(res[33:35], "little") if len(res) >= 35 else (1 << DEFAULT_KEYSET)

        keyset = next((k for k in KEYSETS if keyset_bitmap & (1 << k)), DEFAULT_KEYSET)
        psk = KEYSETS[keyset]
        log.debug("salt=%s iv=%s keyset_bitmap=%04x -> keyset %d",
                  salt.hex(), ctr_iv.hex(), keyset_bitmap, keyset)

        # 3) key exchange
        kmac = _hkdf_sha256(psk, salt, b"", 16)
        priv = X25519PrivateKey.generate()
        pub = priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        body = bytes([MSG_KEY_EXCHANGE_REQ]) + pub + _aes_cmac(kmac, pub) + bytes([keyset])
        fut = self._expect(MSG_KEY_EXCHANGE_RES)
        await self._send(body)
        res = await asyncio.wait_for(fut, HANDSHAKE_TIMEOUT)
        server_pub, server_cmac = res[1:33], res[33:49]
        if _aes_cmac(kmac, server_pub) != server_cmac:
            raise SecurityError("Message authentication failed!")

        # 4) derive session ciphers
        shared = priv.exchange(X25519PublicKey.from_public_bytes(server_pub))
        okm = _hkdf_sha256(shared, salt, b"", 32)
        self._dec = AesCtr(ctr_iv, okm[:16])   # device -> client
        self._enc = AesCtr(ctr_iv, okm[16:32])  # client -> device
        self.encrypted = True
        log.info("Encrypted session established (keyset %d)", keyset)

    # -- data path -----------------------------------------------------------

    async def send(self, data: bytes):
        if self.encrypted:
            await self._send(bytes([MSG_ENCRYPTED]) + self._enc.update(data))
        else:
            await self._send(bytes([MSG_PLAIN]) + data)

    def feed(self, payload: bytes):
        t = payload[0]
        fut = self._waiters.pop(t, None)
        if fut is not None:
            if not fut.done():
                fut.set_result(payload)
            return
        if t in (MSG_VERSION_RES, MSG_ENCRYPT_PARAMS_RES, MSG_KEY_EXCHANGE_RES):
            self._early[t] = payload
            return
        if t == MSG_ENCRYPTED:
            if self._dec is None:
                log.warning("Encrypted data before handshake, dropped")
                return
            if self.on_data:
                self.on_data(self._dec.update(payload[1:]))
        elif t == MSG_PLAIN:
            if self.encrypted:
                log.warning("Unencrypted data on encrypted connection, dropped")
                return
            if self.on_data:
                self.on_data(payload[1:])
        else:
            log.debug("Unknown security message type 0x%02x dropped", t)
